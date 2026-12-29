-- ============================================================
--  The support agent's own tables (see agent/README.md)
--
--  The agent is a separate service with a separate login, sevak_agent. It keeps its chats here and has no
--  rights at all on the sevak schema: everything it knows or changes about bookings goes through the API,
--  with the customer's own login token. A mistake in the agent, or a trick played on its AI model, can't
--  reach a booking any other way.
-- ============================================================

-- Roles belong to the whole server, not one database, so create it only once. Like sevak_app, it can't log
-- in until db/callback/afterMigrate.sql gives it the configured password.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sevak_agent') THEN
        CREATE ROLE sevak_agent NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

CREATE SCHEMA agent;

-- The foreign key to users also means the nightly demo reset, which empties users and everything that
-- refers to them, empties the chats too. Old chats must not outlive it: booking numbers are used again.
CREATE TABLE agent.conversations (
    conversation_id   UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id           INT         NOT NULL REFERENCES sevak.users (user_id) ON DELETE CASCADE,
    model             TEXT        NOT NULL,
    prompt_version    TEXT        NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    handed_over_at    TIMESTAMPTZ,
    handover_reason   TEXT,
    CONSTRAINT chk_handover CHECK ((handed_over_at IS NULL) = (handover_reason IS NULL))
);
CREATE INDEX idx_conversations_user ON agent.conversations (user_id, created_at);

-- Every message exactly as the model saw it. JSON, not JSONB: the text must come back byte for byte, or the
-- AI service can't reuse the start of the conversation it has cached.
CREATE TABLE agent.messages (
    conversation_id UUID        NOT NULL REFERENCES agent.conversations ON DELETE CASCADE,
    position        INT         NOT NULL CHECK (position >= 0),
    role            TEXT        NOT NULL CHECK (role IN ('system', 'user', 'assistant', 'tool')),
    content         JSON        NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, position)
);

-- What the agent wants to do, waiting for the customer to press Confirm. The customer isn't repeated here:
-- the conversation has it.
CREATE TABLE agent.proposed_actions (
    action_id       UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID        NOT NULL,
    position        INT         NOT NULL, -- the message it is shown under
    kind            TEXT        NOT NULL CHECK (kind IN ('cancel', 'reschedule', 'book', 'complain')),
    subject         TEXT        NOT NULL, -- what it is about, such as "booking 12"
    arguments       JSON        NOT NULL, -- the exact API request
    card            JSON        NOT NULL, -- what the customer was shown
    state           TEXT        NOT NULL DEFAULT 'proposed'
        CHECK (state IN ('proposed', 'dismissed', 'expired', 'executing', 'done', 'failed', 'unknown')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL,
    executing_since TIMESTAMPTZ,
    result          JSON,
    FOREIGN KEY (conversation_id, position) REFERENCES agent.messages ON DELETE CASCADE,
    CONSTRAINT chk_action_started CHECK (executing_since IS NOT NULL OR state IN ('proposed', 'dismissed', 'expired'))
);
CREATE INDEX idx_actions_conversation ON agent.proposed_actions (conversation_id, position);
-- At most one open card about the same thing: a new one takes the place of the old one.
CREATE UNIQUE INDEX ux_one_open_card ON agent.proposed_actions (conversation_id, subject) WHERE state = 'proposed';

-- One row for each call to the model or to a tool, for debugging and measuring.
CREATE TABLE agent.steps (
    step_id         BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id UUID        NOT NULL REFERENCES agent.conversations ON DELETE CASCADE,
    kind            TEXT        NOT NULL CHECK (kind IN ('model', 'tool')),
    name            TEXT        NOT NULL,
    arguments       JSON,
    outcome         TEXT        NOT NULL,
    duration_ms     INT         NOT NULL CHECK (duration_ms >= 0),
    input_tokens    INT,
    cached_tokens   INT,
    output_tokens   INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_steps_conversation ON agent.steps (conversation_id, step_id);

-- Calls to the AI service each day, counted before each call so the free quota can't be overrun. The demo
-- reset leaves this alone: the quota doesn't start again when the demo data does.
CREATE TABLE agent.daily_usage (
    day      DATE NOT NULL,
    model    TEXT NOT NULL,
    requests INT  NOT NULL DEFAULT 0 CHECK (requests >= 0),
    tokens   INT  NOT NULL DEFAULT 0 CHECK (tokens >= 0),
    PRIMARY KEY (day, model)
);

-- ── What the agent may do ───────────────────────────────────
-- History can be added to but not rewritten. A proposal's arguments and card can't change after it is
-- saved, so what the customer saw is what runs.
GRANT USAGE ON SCHEMA agent TO sevak_agent;
GRANT SELECT, INSERT ON agent.conversations, agent.messages, agent.proposed_actions, agent.steps TO sevak_agent;
GRANT UPDATE (handed_over_at, handover_reason) ON agent.conversations TO sevak_agent;
GRANT UPDATE (state, executing_since, result) ON agent.proposed_actions TO sevak_agent;
GRANT SELECT, INSERT, UPDATE ON agent.daily_usage TO sevak_agent;

-- ── Whose chats a request can see ───────────────────────────
-- The same method as V14: each transaction says who it is for, and with nobody set nothing is visible.
CREATE FUNCTION agent.current_user_id() RETURNS INT
LANGUAGE sql STABLE PARALLEL SAFE AS $$
    SELECT NULLIF(current_setting('agent.user_id', true), '')::INT
$$;

ALTER TABLE agent.conversations    ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent.messages         ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent.proposed_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent.steps            ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent.conversations    FORCE ROW LEVEL SECURITY;
ALTER TABLE agent.messages         FORCE ROW LEVEL SECURITY;
ALTER TABLE agent.proposed_actions FORCE ROW LEVEL SECURITY;
ALTER TABLE agent.steps            FORCE ROW LEVEL SECURITY;

CREATE POLICY own_conversations ON agent.conversations
    USING (user_id = (SELECT agent.current_user_id()));
CREATE POLICY own_messages ON agent.messages
    USING (EXISTS (SELECT 1 FROM agent.conversations c WHERE c.conversation_id = messages.conversation_id));
CREATE POLICY own_actions ON agent.proposed_actions
    USING (EXISTS (SELECT 1 FROM agent.conversations c WHERE c.conversation_id = proposed_actions.conversation_id));
CREATE POLICY own_steps ON agent.steps
    USING (EXISTS (SELECT 1 FROM agent.conversations c WHERE c.conversation_id = steps.conversation_id));

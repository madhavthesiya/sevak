"""The agent's own tables (V16__agent_schema.sql). Every transaction says which customer it is for, and
row-level security hides everyone else's chats from it."""

import json
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from sevak_agent.loop import Step
from sevak_agent.tools import Proposal

PROPOSAL_MINUTES = 5
# Longer than the slowest confirmation can take, so nobody else picks it up while it is still running.
STALE_SECONDS = 30
# After this, a request that got no answer is not sent again: the customer has moved on.
SETTLE_MINUTES = 15


class AlreadyAnswering(Exception):
    """Two messages were sent to one chat at the same time; the first one wins."""


@dataclass(frozen=True)
class Action:
    action_id: UUID
    conversation_id: UUID
    position: int
    kind: str
    arguments: dict
    card: dict
    state: str
    expires_at: datetime
    executing_since: datetime | None
    message: str | None
    given_up: bool  # No answer, and too late to find out by sending it again


# A proposal nobody pressed in time is expired, whether or not anyone has written that down yet.
ACTION_COLUMNS = (
    "action_id, conversation_id, position, kind, arguments, card, expires_at, executing_since,"
    " result->>'message' AS message,"
    " CASE WHEN state = 'proposed' AND expires_at <= now() THEN 'expired' ELSE state END AS state,"
    f" state = 'unknown' AND expires_at <= now() - interval '{SETTLE_MINUTES} minutes' AS given_up"
)


@dataclass(frozen=True)
class Conversation:
    conversation_id: UUID
    handed_over_at: datetime | None
    messages: list[dict]
    actions: list[Action]

    @property
    def customer_messages(self) -> int:
        return sum(1 for message in self.messages if message["role"] == "user")


class Store:
    def __init__(self, database_url: str):
        # Serverless instances sleep and wake: open connections only when needed, and test each before use.
        # No prepared statements, so a transaction-mode pooler works too.
        self._pool = ConnectionPool(
            database_url,
            min_size=0,
            max_size=5,
            max_idle=60,
            timeout=10,
            open=False,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row, "prepare_threshold": None, "connect_timeout": 10},
        )

    def _connection(self) -> AbstractContextManager[psycopg.Connection]:
        self._pool.open()  # Does nothing if it is open. Not done at import, which must stay free of side effects.
        return self._pool.connection()

    def close(self) -> None:
        self._pool.close()

    @contextmanager
    def for_customer(self, user_id: int) -> Iterator[psycopg.Connection]:
        """One transaction, limited to this customer's chats."""
        with self._connection() as connection:
            connection.execute("SELECT set_config('agent.user_id', %s, true)", (str(user_id),))
            yield connection

    def is_up(self) -> bool:
        try:
            with self._connection() as connection:
                connection.execute("SELECT 1")
            return True
        except psycopg.Error:
            return False

    # ── Conversations ───────────────────────────────────────

    def start(self, user_id: int, model: str, prompt_version: str, context: str) -> UUID:
        with self.for_customer(user_id) as db:
            row = db.execute(
                "INSERT INTO agent.conversations (user_id, model, prompt_version) VALUES (%s, %s, %s)"
                " RETURNING conversation_id",
                (user_id, model, prompt_version),
            ).fetchone()
            _append(db, row["conversation_id"], 0, [{"role": "system", "content": context}])
            return row["conversation_id"]

    def load(self, user_id: int, conversation_id: UUID) -> Conversation | None:
        with self.for_customer(user_id) as db:
            row = db.execute(
                "SELECT conversation_id, handed_over_at FROM agent.conversations WHERE conversation_id = %s",
                (conversation_id,),
            ).fetchone()
            if row is None:
                return None
            messages = db.execute(
                "SELECT content FROM agent.messages WHERE conversation_id = %s ORDER BY position",
                (conversation_id,),
            ).fetchall()
            actions = db.execute(
                f"SELECT {ACTION_COLUMNS} FROM agent.proposed_actions WHERE conversation_id = %s"
                " ORDER BY position, created_at, action_id",
                (conversation_id,),
            ).fetchall()
            return Conversation(
                messages=[m["content"] for m in messages], actions=[Action(**a) for a in actions], **row
            )

    def save_turn(
        self,
        user_id: int,
        conversation: Conversation,
        messages: list[dict],
        proposals: list[Proposal],
        handover_reason: str | None = None,
    ) -> None:
        """All of one turn, or nothing: half a turn would leave tool calls without their results."""
        chat = conversation.conversation_id
        with self.for_customer(user_id) as db:
            newer = _lock(db, chat, len(conversation.messages))
            # A card confirmed meanwhile only added a note. Another message got there first.
            if any(role != "system" for role in newer):
                raise AlreadyAnswering
            position = len(conversation.messages) + len(newer)
            _append(db, chat, position, messages)
            for proposal in proposals:
                db.execute(
                    "UPDATE agent.proposed_actions SET state = 'dismissed'"
                    " WHERE conversation_id = %s AND subject = %s AND state = 'proposed'",
                    (chat, proposal.subject),
                )
                db.execute(
                    "INSERT INTO agent.proposed_actions"
                    " (conversation_id, position, kind, subject, arguments, card, expires_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s, now() + make_interval(mins => %s))",
                    (
                        chat,
                        position + len(messages) - 1,
                        proposal.kind,
                        proposal.subject,
                        json.dumps(proposal.arguments, ensure_ascii=False),
                        json.dumps(proposal.card, ensure_ascii=False),
                        PROPOSAL_MINUTES,
                    ),
                )
            if handover_reason:
                db.execute(
                    "UPDATE agent.conversations SET handed_over_at = now(), handover_reason = %s"
                    " WHERE conversation_id = %s",
                    (handover_reason, chat),
                )

    # ── Proposed actions ────────────────────────────────────
    # Each change of state is one UPDATE that also checks the old state, so of many at once only one wins.

    def claim(self, user_id: int, action_id: UUID) -> Action | None:
        return self._claim(user_id, "action_id = %s AND state = 'proposed' AND expires_at > now()", (action_id,))

    def claim_unsettled(self, user_id: int, conversation_id: UUID) -> Action | None:
        """One that got no answer, or whose confirmation stopped half-way."""
        return self._claim(
            user_id,
            "action_id = (SELECT action_id FROM agent.proposed_actions WHERE conversation_id = %s"
            " AND state IN ('unknown', 'executing') AND expires_at > now() - make_interval(mins => %s)"
            " AND executing_since < now() - make_interval(secs => CASE state WHEN 'unknown' THEN 2 ELSE %s END)"
            " ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)",
            (conversation_id, SETTLE_MINUTES, STALE_SECONDS),
        )

    def _claim(self, user_id: int, condition: str, values: tuple) -> Action | None:
        with self.for_customer(user_id) as db:
            row = db.execute(
                "UPDATE agent.proposed_actions SET state = 'executing', executing_since = clock_timestamp()"
                f" WHERE {condition} RETURNING {ACTION_COLUMNS}",
                values,
            ).fetchone()
            return row and Action(**row)

    def finish(self, user_id: int, action: Action, state: str, message: str) -> None:
        with self.for_customer(user_id) as db:
            newer = _lock(db, action.conversation_id, 0)
            # Only for the claim that ran it: a slow one mustn't overwrite what a later one found out.
            finished = db.execute(
                "UPDATE agent.proposed_actions SET state = %s, result = %s"
                " WHERE action_id = %s AND state = 'executing' AND executing_since = %s",
                (state, json.dumps({"message": message}), action.action_id, action.executing_since),
            ).rowcount
            if finished and state != "unknown":
                event = f"SEVAK event: the customer pressed {action.card['button']}. {message}"
                _append(db, action.conversation_id, len(newer), [{"role": "system", "content": event}])

    def dismiss(self, user_id: int, action_id: UUID) -> UUID | None:
        """Returns the conversation, or None if this customer has no such proposal."""
        chat = self.conversation_of(user_id, action_id)
        if chat is None:
            return None
        with self.for_customer(user_id) as db:
            newer = _lock(db, chat, 0)  # The chat before the card, as in save_turn, so the two can't deadlock.
            row = db.execute(
                "UPDATE agent.proposed_actions SET state = 'dismissed'"
                " WHERE action_id = %s AND state = 'proposed' RETURNING card",
                (action_id,),
            ).fetchone()
            if row:
                event = f"SEVAK event: the customer closed the card {row['card']['title']!r}. Nothing was changed."
                _append(db, chat, len(newer), [{"role": "system", "content": event}])
        return chat

    def conversation_of(self, user_id: int, action_id: UUID) -> UUID | None:
        with self.for_customer(user_id) as db:
            row = db.execute(
                "SELECT conversation_id FROM agent.proposed_actions WHERE action_id = %s", (action_id,)
            ).fetchone()
            return row and row["conversation_id"]

    # ── Limits and the log ──────────────────────────────────

    def messages_in_the_last_hour(self, user_id: int) -> int:
        with self.for_customer(user_id) as db:
            return db.execute(
                "SELECT COUNT(*) AS n FROM agent.messages"
                " WHERE role = 'user' AND created_at > now() - interval '1 hour'"
            ).fetchone()["n"]

    def take_request(self, model: str, per_day: int) -> bool:
        """Counts one call to the AI service, or returns False if today's are used up. One atomic statement,
        so many chats at once can't go over."""
        with self._connection() as db:
            row = db.execute(
                "INSERT INTO agent.daily_usage AS u (day, model, requests)"
                " SELECT (now() AT TIME ZONE 'UTC')::date, %(model)s, 1 WHERE %(limit)s > 0"
                " ON CONFLICT (day, model) DO UPDATE SET requests = u.requests + 1"
                " WHERE u.requests < %(limit)s RETURNING requests",
                {"model": model, "limit": per_day},
            ).fetchone()
            return row is not None

    def log_steps(self, user_id: int, conversation_id: UUID, model: str, steps: list[Step]) -> None:
        with self.for_customer(user_id) as db:
            for step in steps:
                usage = step.usage
                db.execute(
                    "INSERT INTO agent.steps (conversation_id, kind, name, arguments, outcome, duration_ms,"
                    " input_tokens, cached_tokens, output_tokens) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        conversation_id,
                        step.kind,
                        step.name,
                        _json_or_none(step.arguments),
                        step.outcome,
                        step.duration_ms,
                        usage and usage.input,
                        usage and usage.cached,
                        usage and usage.output,
                    ),
                )
            tokens = sum(s.usage.input + s.usage.output for s in steps if s.usage)
            db.execute(
                "UPDATE agent.daily_usage SET tokens = tokens + %s"
                " WHERE day = (now() AT TIME ZONE 'UTC')::date AND model = %s",
                (tokens, model),
            )

    def last_input_tokens(self, user_id: int, conversation_id: UUID) -> int:
        with self.for_customer(user_id) as db:
            row = db.execute(
                "SELECT input_tokens FROM agent.steps WHERE conversation_id = %s AND kind = 'model'"
                " ORDER BY step_id DESC LIMIT 1",
                (conversation_id,),
            ).fetchone()
            return (row and row["input_tokens"]) or 0


def _lock(db: psycopg.Connection, conversation_id: UUID, position: int) -> list[str]:
    """Holds the chat until the transaction ends, so messages can't get the same number.
    Returns the roles of the messages from this position on."""
    db.execute("SELECT 1 FROM agent.conversations WHERE conversation_id = %s FOR UPDATE", (conversation_id,))
    rows = db.execute(
        "SELECT role FROM agent.messages WHERE conversation_id = %s AND position >= %s ORDER BY position",
        (conversation_id, position),
    ).fetchall()
    return [row["role"] for row in rows]


def _append(db: psycopg.Connection, conversation_id: UUID, position: int, messages: list[dict]) -> None:
    for offset, message in enumerate(messages):
        db.execute(
            "INSERT INTO agent.messages (conversation_id, position, role, content) VALUES (%s, %s, %s, %s)",
            (conversation_id, position + offset, message["role"], json.dumps(message, ensure_ascii=False)),
        )


def _json_or_none(text: str | None) -> str | None:
    """A model can write arguments that aren't JSON; the log keeps those as a JSON string."""
    if not text:
        return None
    try:
        json.loads(text)
        return text
    except ValueError:
        return json.dumps(text)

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


class AlreadyAnswering(Exception):
    """Two messages were sent to one chat at the same time; the first one wins."""


@dataclass(frozen=True)
class Conversation:
    conversation_id: UUID
    handed_over_at: datetime | None
    messages: list[dict]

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
            return Conversation(messages=[m["content"] for m in messages], **row)

    def save_turn(
        self,
        user_id: int,
        conversation: Conversation,
        messages: list[dict],
        handover_reason: str | None = None,
    ) -> None:
        """All of one turn, or nothing: half a turn would leave tool calls without their results."""
        try:
            with self.for_customer(user_id) as db:
                _append(db, conversation.conversation_id, len(conversation.messages), messages)
                if handover_reason:
                    db.execute(
                        "UPDATE agent.conversations SET handed_over_at = now(), handover_reason = %s"
                        " WHERE conversation_id = %s",
                        (handover_reason, conversation.conversation_id),
                    )
        except psycopg.errors.UniqueViolation as error:
            raise AlreadyAnswering from error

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

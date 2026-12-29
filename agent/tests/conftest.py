"""Tests run against the real SEVAK API and a real PostgreSQL; only the AI model is scripted.

Start both first (see README.md). SEVAK_API_URL and the two database addresses can be changed in the environment.
"""

import json
import os
from collections.abc import Callable, Iterator

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from evals import world
from sevak_agent.app import create_app
from sevak_agent.config import Settings
from sevak_agent.model import Reply, Usage

API = os.environ.get("SEVAK_API_URL", "http://localhost:8080")
DATABASE = os.environ.get(
    "SEVAK_AGENT_DATABASE_URL", "postgresql://sevak_agent:sevak-agent-dev-only@127.0.0.1:55432/sevak_db"
)


def say(text: str, finish: str = "stop") -> Reply:
    return Reply({"role": "assistant", "content": text}, Usage(100, 50, 10), finish)


def use(*calls: tuple[str, dict]) -> Reply:
    """A reply that calls tools: use(("get_booking", {"booking_id": 1}))."""
    return Reply(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": f"call_{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                for n, (name, args) in enumerate(calls)
            ],
        },
        Usage(100, 50, 10),
        "tool_calls",
    )


class ScriptedModel:
    """Says what the test wrote, in order, and remembers what it was sent. A step can also be a function
    of the messages, or an exception to raise. After the last step it repeats it."""

    name = "scripted"

    def __init__(self, *steps: Reply | Exception | Callable[[list[dict]], Reply]):
        self.steps = list(steps)
        self.seen: list[list[dict]] = []

    def complete(self, messages: list[dict], tools: list[dict], deadline: float) -> Reply:
        self.seen.append(json.loads(json.dumps(messages)))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        return step if isinstance(step, Reply) else step(messages)

    def last_tool_result(self) -> dict | list:
        return json.loads([m for m in self.seen[-1] if m["role"] == "tool"][-1]["content"])


def login(email: str) -> dict:
    body = {"email": email, "password": world.PASSWORD}
    token = httpx.post(f"{API}/api/v1/auth/login", json=body).raise_for_status().json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def aarav() -> dict:
    return login(world.EMAIL)


@pytest.fixture(scope="session")
def priya() -> dict:
    return login("priya.patel@gmail.com")


@pytest.fixture
def db() -> Iterator[psycopg.Connection]:
    with world.connect() as connection:
        connection.autocommit = True
        world.reset(connection)
        connection.execute("DELETE FROM agent.conversations")
        connection.execute("DELETE FROM agent.daily_usage")
        yield connection
        world.reset(connection)


@pytest.fixture
def agent(db: psycopg.Connection) -> Iterator[Callable[..., TestClient]]:
    """agent(model, **settings) starts the service with that model."""
    open_clients = []

    def start(
        model: ScriptedModel, transport: httpx.BaseTransport | None = None, **settings: object
    ) -> TestClient:
        defaults = {"daily_requests": 1000, "messages_per_hour": 1000}
        chosen = Settings(API, DATABASE, "scripted", **(defaults | settings))
        client = TestClient(create_app(chosen, model, transport), raise_server_exceptions=False)
        client.__enter__()
        open_clients.append(client)
        return client

    yield start
    for client in open_clients:
        client.__exit__(None, None, None)

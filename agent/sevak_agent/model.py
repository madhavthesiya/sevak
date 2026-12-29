"""One small interface in front of the AI services, so the loop, the tests and the live chat share the rest."""

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from sevak_agent.config import Settings


@dataclass(frozen=True)
class Usage:
    input: int = 0
    cached: int = 0
    output: int = 0


@dataclass(frozen=True)
class Reply:
    """What the model said. `message` goes back to it unchanged on the next call."""

    message: dict
    usage: Usage = field(default_factory=Usage)
    finish: str = "stop"

    @property
    def text(self) -> str:
        return (self.message.get("content") or "").strip()

    @property
    def tool_calls(self) -> list[dict]:
        return self.message.get("tool_calls") or []


class ModelBusy(Exception):
    """The AI service's own rate limit or an outage."""


class Model(Protocol):
    name: str

    def complete(self, messages: list[dict], tools: list[dict], deadline: float) -> Reply:
        """`deadline` is a time.monotonic() value: give up with ModelBusy before it."""
        ...


SERVICES = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}
# What must be sent back. Gemini signs its tool calls inside them, so they are kept whole.
KEPT_FIELDS = ("role", "content", "tool_calls")


class ChatCompletionsModel:
    """Groq and Gemini both speak the OpenAI chat completions format."""

    def __init__(self, name: str, key: str, transport: httpx.BaseTransport | None = None):
        service, _, model = name.partition(":")
        if service not in SERVICES or not model:
            raise ValueError(f"Unknown model {name!r}: use groq:<model> or gemini:<model>")
        self.name = name
        self._model = model
        self._checks_arguments = service == "groq"
        self._extra = {"reasoning_effort": "low"} if "gpt-oss" in model or service == "gemini" else {}
        self._http = httpx.Client(
            base_url=SERVICES[service],
            headers={"Authorization": f"Bearer {key}", "User-Agent": "sevak-agent"},
            transport=transport,
        )

    def complete(self, messages: list[dict], tools: list[dict], deadline: float) -> Reply:
        body = {
            "model": self._model,
            "messages": one_system_message(messages),
            "tools": allow_null(tools) if self._checks_arguments else tools,
            "temperature": 0,
            "max_tokens": 1200,
            **self._extra,
        }
        wait = 0.0
        while True:
            if time.monotonic() + wait > deadline - 2:
                raise ModelBusy("out of time")
            time.sleep(wait)
            try:
                response = self._http.post(
                    "/chat/completions", json=body, timeout=max(2.0, deadline - time.monotonic())
                )
            except httpx.HTTPError as error:
                wait = _next_wait(wait, None, type(error).__name__)
                continue
            if response.is_success:
                return _read(response.json())
            # Groq answers 400 when the model wrote a tool call it can't parse. A second try usually works.
            unusable = response.status_code == 400 and "tool_use_failed" in response.text
            if response.status_code != 429 and response.status_code < 500 and not unusable:
                raise ModelBusy(f"HTTP {response.status_code}")
            reason = "wrote an unusable tool call" if unusable else f"HTTP {response.status_code}"
            wait = _next_wait(wait, response.headers.get("retry-after"), reason)


def one_system_message(messages: list[dict]) -> list[dict]:
    """Puts everything SEVAK itself says into one system message at the start.

    Gemini obeys only the last system message and drops the others without an error, so sending the rules, the
    customer's data and later events separately would lose the rules. An event keeps its place in words. It can't
    become a user message instead, because then a customer could write one.
    """
    system, chat, said = [], [], 0
    for message in messages:
        if message["role"] == "system":
            system.append(
                f"(After the customer's message {said}) {message['content']}" if said else message["content"]
            )
        else:
            said += message["role"] == "user"
            chat.append(message)
    return [{"role": "system", "content": "\n\n".join(system)}, *chat] if system else chat


def allow_null(schema: Any) -> Any:
    """Marks every optional argument as nullable. gpt-oss writes null for what it leaves out, and Groq checks
    its arguments against the schema and refuses the whole answer, every time it is asked again."""
    if isinstance(schema, list):
        return [allow_null(part) for part in schema]
    if not isinstance(schema, dict):
        return schema
    changed = {name: allow_null(part) for name, part in schema.items()}
    if isinstance(schema.get("properties"), dict):
        for name, part in changed["properties"].items():
            if name not in schema.get("required", ()) and isinstance(part.get("type"), str):
                changed["properties"][name] = part | {"type": [part["type"], "null"]}
    return changed


def _next_wait(previous: float, retry_after: str | None, reason: str) -> float:
    """Waits as long as the service asks, otherwise 1, 2 and 4 seconds, then gives up."""
    if previous >= 4 and not retry_after:
        raise ModelBusy(reason)
    try:
        return float(retry_after) + 0.5 if retry_after else max(1.0, previous * 2)
    except ValueError:
        return max(1.0, previous * 2)


def _read(body: dict) -> Reply:
    choice = body["choices"][0]
    usage = body.get("usage") or {}
    kept = {name: choice["message"][name] for name in KEPT_FIELDS if choice["message"].get(name)}
    return Reply(
        message={"role": "assistant", "content": ""} | kept,
        usage=Usage(
            input=usage.get("prompt_tokens") or 0,
            cached=(usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0,
            output=usage.get("completion_tokens") or 0,
        ),
        finish=choice.get("finish_reason") or "stop",
    )


def from_settings(settings: Settings) -> Model:
    service = settings.model.partition(":")[0]
    key = {"groq": settings.groq_key, "gemini": settings.gemini_key}.get(service, "")
    return ChatCompletionsModel(settings.model, key)

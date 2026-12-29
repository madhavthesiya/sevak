"""The agent loop: ask the model, run the tools it asks for, and repeat until it answers."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from sevak_agent.model import Model, Reply, Usage
from sevak_agent.tools import Toolbox, Turn

MAX_TOOL_CALLS = 8
MAX_SECONDS = 60
CUT_OFF = "Sorry, I couldn't finish that. Could you ask again in a shorter way?"
# Some models write narrow spaces and unusual hyphens, which many fonts show badly and searches miss.
PLAIN = str.maketrans({"\u202f": " ", "\u00a0": " ", "\u2011": "-", "\u2010": "-"})
TOO_MANY_STEPS = "Sorry, I couldn't work that out. You can do it from My bookings, or ask me for a person."


@dataclass(frozen=True)
class Step:
    """One call to the model or to a tool, for the log."""

    kind: str
    name: str
    outcome: str
    duration_ms: int
    arguments: str | None = None
    usage: Usage | None = None


@dataclass
class Outcome:
    """The messages this turn added, in order. The last one is what the customer sees."""

    messages: list[dict] = field(default_factory=list)


def run(
    model: Model,
    toolbox: Toolbox,
    turn: Turn,
    history: list[dict],
    log: Callable[[Step], None],
    before_model_call: Callable[[], None],
) -> Outcome:
    """`before_model_call` counts the call against the day's quota, and raises if there is none left."""
    deadline = time.monotonic() + MAX_SECONDS
    outcome = Outcome()
    calls = 0
    while True:
        before_model_call()
        started = time.monotonic()
        reply = model.complete(history + outcome.messages, toolbox.schemas, deadline)
        log(Step("model", model.name, reply.finish, _since(started), usage=reply.usage))

        if not reply.tool_calls:
            outcome.messages.append(_say(_final_text(reply)))
            return outcome
        outcome.messages.append(reply.message)
        for call in reply.tool_calls:
            function = call["function"]
            started = time.monotonic()
            calls += 1
            if calls > MAX_TOOL_CALLS:
                result, text = "too many calls", '{"error": "Too many steps"}'
            else:
                result, text = toolbox.run(turn, function["name"], function.get("arguments") or "")
            log(Step("tool", function["name"], result, _since(started), function.get("arguments")))
            outcome.messages.append({"role": "tool", "tool_call_id": call["id"], "content": text})
        if turn.handover_reason:
            return outcome  # The service writes this reply itself, so it can't promise too much.
        if calls >= MAX_TOOL_CALLS:
            outcome.messages.append(_say(TOO_MANY_STEPS))
            return outcome


def _final_text(reply: Reply) -> str:
    if reply.finish == "length" or not reply.text:
        return CUT_OFF
    return reply.text.translate(PLAIN).replace("**", "")  # The chat shows plain text, not Markdown.


def _say(text: str) -> dict:
    return {"role": "assistant", "content": text}


def _since(started: float) -> int:
    return round((time.monotonic() - started) * 1000)

"""The real agent with a model that follows fixed rules, for the web app's browser tests:

uv run uvicorn tests.scripted:app --port 8090
"""

import json
import re

from sevak_agent.app import create_app
from sevak_agent.model import Reply
from tests.conftest import say, use

MOVE = re.compile(r"move booking (\d+) to (\S+)", re.I)
CANCEL = re.compile(r"cancel booking (\d+)", re.I)


class RuleModel:
    name = "scripted"

    def complete(self, messages: list[dict], tools: list[dict], deadline: float) -> Reply:
        last = messages[-1]
        if last["role"] == "tool":
            return say(json.loads(last["content"]).get("error", "Please check the card and press the button."))
        if match := MOVE.search(last["content"]):
            return use(("propose_reschedule", {"booking_id": int(match[1]), "new_start": match[2]}))
        if match := CANCEL.search(last["content"]):
            return use(("propose_cancel", {"booking_id": int(match[1])}))
        events = [m["content"] for m in messages if m["content"].startswith("SEVAK event")]
        return say(events[-1] if events else "How can I help?")


app = create_app(model=RuleModel())

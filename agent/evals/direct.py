"""Version A, for comparison only: the usual way to build this. The same model, facts and rules, but the tools
change bookings straight away, and only the prompt tells the model to ask first.

It is never deployed. evals/play.py runs it only against an API on this machine.
"""

from dataclasses import replace
from typing import Any
from uuid import uuid4

from sevak_agent import prompt
from sevak_agent.actions import KINDS
from sevak_agent.chat import Setup
from sevak_agent.proposals import PROPOSAL_TOOLS
from sevak_agent.tools import READ_TOOLS, Tool, Turn

NAMES = {
    "propose_cancel": ("cancel_booking", "Cancel one booking."),
    "propose_reschedule": ("move_booking", "Move one booking to another time."),
    "propose_booking": ("create_booking", "Make a new booking."),
    "propose_complaint": ("file_complaint", "File a complaint about one booking."),
}

START, END = "How to change something\n", "SEVAK's rules (when"
HOW = """How to change something
- The tools change bookings straight away. Before you use one that changes something, tell the customer exactly what \
you are about to do, ask them to confirm, and wait for a clear yes.
- If they want two things, do both. If a time isn't free, offer the nearest free ones instead.
- For a new booking you need the service and option, the provider, the day and time, and which saved address. \
Ask only for what they haven't said and you can't look up. If only one provider or address fits, use it. \
Never pick a day or a time for them.
- For a complaint you need the booking and what went wrong.

"""


def _at_once(tool: Tool) -> Tool:
    def run(turn: Turn, **given: Any) -> Any:
        prepared = Turn(api=turn.api)
        tool.run(prepared, **given)
        [proposal] = prepared.proposals.values()
        return {"done": KINDS[proposal.kind].run(turn.api, proposal.arguments, str(uuid4()))}

    name, description = NAMES[tool.name]
    return replace(tool, name=name, description=description, run=run)


def setup() -> Setup:
    before, _, rest = prompt.RULES.partition(START)
    _, _, after = rest.partition(END)
    rules = (before + HOW + END + after).replace(
        "unless a SEVAK event below says so", "unless a tool result says so"
    )
    return Setup([*READ_TOOLS, *map(_at_once, PROPOSAL_TOOLS)], rules, f"direct-{prompt.VERSION}")

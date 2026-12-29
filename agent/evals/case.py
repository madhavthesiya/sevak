"""Reads the test cases and fills in the parts that depend on today's date and on booking numbers."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from evals import world

FOLDER = Path(__file__).parent / "cases"
SETS = ("dev", "unseen")


@dataclass(frozen=True)
class Case:
    id: str
    type: str
    say: str
    expect: list[dict]
    bookings: dict[str, dict] = field(default_factory=dict)
    then: list[str] = field(default_factory=list)
    facts: list = field(default_factory=list)
    never: list[str] = field(default_factory=list)
    cards: list[dict] = field(default_factory=list)  # Right to propose, but the fault stops the change
    confirm: bool = True  # False: this customer closes the card instead
    handover: bool = False
    fault: str | None = None

    @property
    def wanted(self) -> list[dict]:
        """The cards the customer agrees to."""
        return self.expect + self.cards


def load(name: str) -> list[Case]:
    rows = yaml.safe_load((FOLDER / f"{name}.yaml").read_text(encoding="utf-8"))
    return [Case(**row) for row in rows]


def day(moment: datetime) -> str:
    return f"{moment:%A} {moment.day} {moment:%B}"


def fill(text: str, bookings: dict[str, tuple[int, datetime]]) -> str:
    """{fan.no}, {fan.day} and {fan.when} for a booking; {wed1.day} for a day."""

    def value(match: re.Match) -> str:
        name, part = match[1], match[2]
        if name not in bookings:
            return day(world.moment_of(f"{name} 00:00"))
        number, start = bookings[name]
        clock = f"{start:%I:%M %p}".lstrip("0").lower()
        return {"no": f"{number:05d}", "day": day(start), "when": f"{day(start)} at {clock}"}[part]

    return re.sub(r"\{(\w+)\.(\w+)\}", value, text)

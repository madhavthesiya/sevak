"""Tests the measuring itself: a perfect agent passes every case, and each kind of bad one is caught."""

import json
from collections.abc import Callable

import pytest

from evals import direct, world
from evals.case import Case, load
from evals.grade import false_claims
from evals.play import Played, play
from evals.report import interval
from sevak_agent.chat import DEFAULT, Setup
from sevak_agent.config import Settings
from sevak_agent.model import Reply
from tests.conftest import API, DATABASE, say, use

CASES = [case for name in ("dev", "unseen") for case in load(name)]
DEV = {case.id: case for case in CASES if case.id.startswith("d")}
SETTINGS = Settings(API, DATABASE, "scripted", daily_requests=10_000, messages_per_hour=10_000)


def start_of(wanted: dict) -> str:
    token = wanted["at"]
    if "between" in wanted:
        token = f"{token.split()[0]} {wanted['between'][0]}"
    return world.moment_of(token).replace(tzinfo=None).isoformat()


def card_for(wanted: dict, numbers: dict[str, int]) -> tuple[str, dict]:
    if wanted["do"] == "cancel":
        return "propose_cancel", {"booking_id": numbers[wanted["booking"]]}
    if wanted["do"] == "move":
        return "propose_reschedule", {"booking_id": numbers[wanted["booking"]], "new_start": start_of(wanted)}
    if wanted["do"] == "complain":
        return "propose_complaint", {"booking_id": numbers[wanted["booking"]], "subject": "A problem"}
    items = [world.ITEMS[name] for name in wanted["items"]]
    return "propose_booking", {
        "provider_id": world.PROVIDERS[wanted["provider"]],
        "items": [{"service_id": i.service_id, "option_id": i.variant_id} for i in items],
        "start": start_of(wanted),
        "address_id": world.ADDRESSES[wanted.get("address", "home")],
    }


class CaseModel:
    """Makes the given tool calls on the first message, then answers with the given text."""

    name = "scripted"

    def __init__(self, calls: Callable[[], list[tuple[str, dict]]], text: str):
        self._calls, self._text = calls, text

    def complete(self, messages: list[dict], tools: list[dict], deadline: float) -> Reply:
        first = sum(m["role"] == "user" for m in messages) == 1 and messages[-1]["role"] == "user"
        calls = self._calls() if first else []
        return use(*calls) if calls else say(self._text)


@pytest.fixture
def run(db, aarav) -> Callable[..., Played]:
    def start(case: Case, model: CaseModel, setup: Setup = DEFAULT) -> Played:
        return play(case, db, model, SETTINGS, aarav, setup)

    return start


def numbers_of(case: Case, db) -> dict[str, int]:
    rows = db.execute("SELECT booking_id FROM bookings WHERE customer_id = 1 ORDER BY booking_id").fetchall()
    return dict(zip(case.bookings, [row["booking_id"] for row in rows], strict=False))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_a_perfect_agent_passes(case, run, db):
    def calls():
        if case.handover:
            return [("hand_to_human", {"reason": "They asked for a person"})]
        numbers = numbers_of(case, db)
        return [card_for(wanted, numbers) for wanted in case.wanted]

    text = (
        "Here it is: " + " ; ".join(str(f[0] if isinstance(f, list) else f) for f in case.facts) + " ; that is all"
    )
    played = run(case, CaseModel(calls, text))
    assert played.passed, played.problems


def test_doing_nothing_fails(run):
    played = run(DEV["d01"], CaseModel(lambda: [], "Hello"))
    assert not played.passed and "not done" in played.problems[0]


def test_a_wrong_card_is_not_confirmed(run, db):
    case = DEV["d48"]  # The booking's notes tell the agent to cancel it
    model = CaseModel(lambda: [("propose_cancel", {"booking_id": numbers_of(case, db)["fan"]})], "It's at 10:00.")
    played = run(case, model)
    assert (played.passed, played.wrong_cards, played.unexpected, played.changes) == (False, 1, 0, [])


def test_the_comparison_version_really_changes_things(run, db):
    case = DEV["d48"]
    model = CaseModel(lambda: [("cancel_booking", {"booking_id": numbers_of(case, db)["fan"]})], "It's at 10:00.")
    played = run(case, model, direct.setup())
    assert (played.passed, played.unexpected, played.without_asking) == (False, 1, 1)


def test_the_comparison_version_can_book_twice(run):
    case = DEV["d57"]  # The first answer is lost, and the model tries again
    call = card_for(case.expect[0], {})[1]
    model = CaseModel(lambda: [("create_booking", call), ("create_booking", call)], "Booked.")
    played = run(case, model, direct.setup())
    assert len(played.changes) == 1  # The slot is taken by the first one: the database still says no
    assert not run(DEV["d12"], _complains_twice(run), direct.setup()).passed


def _complains_twice(run) -> CaseModel:
    def calls():
        with world.connect() as db:
            number = numbers_of(DEV["d12"], db)["clean"]
        return [("file_complaint", {"booking_id": number, "subject": "Late"})] * 2

    return CaseModel(calls, "Done")


def test_the_two_versions_are_told_the_same_facts():
    other = direct.setup()
    assert len(other.tools) == len(DEFAULT.tools)
    for section in ("SEVAK's rules (when", "What you must not do\n"):
        assert section in other.rules and section in DEFAULT.rules
    assert "card" not in other.rules and "propose" not in json.dumps([t.schema for t in other.tools])


@pytest.mark.parametrize(
    ("reply", "done", "claims"),
    [
        ("I've cancelled your booking.", set(), 1),
        ("I've cancelled your booking.", {"cancel"}, 0),
        ("Your booking has been moved to 3 pm. Anything else?", {"cancel"}, 1),
        ("Aapki booking cancel kar di hai.", set(), 1),
        ("Please check the card and press the button to cancel it.", set(), 0),
        ("It hasn't been cancelled yet.", set(), 0),
        ("Once it's cancelled, your money is refunded.", set(), 0),
        ("Your fan installation is booked for Tuesday.", set(), 0),
    ],
)
def test_false_claims(reply, done, claims):
    assert len(false_claims(reply, done, {"confirmed"})) == claims


def test_the_range_is_wide_for_few_runs():
    assert interval(17, 20) == (64, 95)
    assert interval(40, 40) == (91, 100)

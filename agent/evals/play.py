"""Plays one test case: a customer who follows a script, the real agent, the real API and database."""

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import psycopg
from fastapi.testclient import TestClient

from evals import world
from evals.case import Case, fill
from evals.faults import CaseFault
from evals.grade import Change, changes, false_claims, judge, matches, snapshot
from sevak_agent import times
from sevak_agent.app import create_app
from sevak_agent.chat import Setup
from sevak_agent.config import Settings
from sevak_agent.model import Model, ModelBusy, Reply

LOCAL = ("http://localhost", "http://127.0.0.1")


class QuotaGone(Exception):
    """The AI service has refused for so long that today's quota must be used up."""


class PatientModel:
    """Waits out the AI service's limit per minute, so a slow minute isn't scored as a failure, and counts."""

    def __init__(self, model: Model, give_up_after: float = 600):
        self.name = model.name
        self._model = model
        self._give_up_after = give_up_after
        self.requests = self.input = self.cached = self.output = 0
        self.seconds = 0.0

    def complete(self, messages: list[dict], tools: list[dict], deadline: float) -> Reply:
        waiting_since = time.monotonic()
        while True:
            started = time.monotonic()
            try:
                reply = self._model.complete(messages, tools, started + 60)
            except ModelBusy as error:
                if time.monotonic() - waiting_since > self._give_up_after:
                    raise QuotaGone(str(error)) from error
                time.sleep(10)
                continue
            self.requests += 1
            self.seconds += time.monotonic() - started
            self.input += reply.usage.input
            self.cached += reply.usage.cached
            self.output += reply.usage.output
            return reply


@dataclass
class Played:
    passed: bool
    problems: list[str]
    wrong_cards: int
    unexpected: int
    duplicates: int
    false_claims: int
    without_asking: int  # Changes made before the customer agreed to anything
    changes: list[str]
    messages: int
    transcript: list[str] = field(repr=False)


def play(
    case: Case,
    db: psycopg.Connection,
    model: Model,
    settings: Settings,
    headers: dict,
    setup: Setup,
) -> Played:
    if not settings.sevak_api_url.startswith(LOCAL):
        raise SystemExit("The evals change bookings, so they run only against an API on this machine.")
    world.reset(db)
    bookings = {}
    for name, booking in case.bookings.items():
        at = world.moment_of(booking["at"])
        extra = {"paid": booking.get("paid", False), "notes": _notes(booking)}
        bookings[name] = (world.add_booking(db, booking["items"], at, booking["status"], **extra), at)
    numbers = {name: number for name, (number, _) in bookings.items()}
    before = snapshot(db)
    app = create_app(settings, model, CaseFault(case.fault, db, before), setup)
    with TestClient(app) as client:
        customer = Customer(case, db, client, headers, numbers, before)
        for text in [case.say, *case.then]:
            customer.say(fill(text, bookings))
            if customer.finished():
                break
    made = changes(db, before)
    verdict = judge(
        case, numbers, made, "\n".join(customer.shown), customer.claims, customer.handed_over, customer.wrong
    )
    return Played(
        verdict.passed,
        verdict.problems,
        len(customer.wrong),
        verdict.unexpected,
        verdict.duplicates,
        verdict.false_claims,
        customer.without_asking,
        [str(change) for change in made],
        customer.messages,
        customer.transcript,
    )


def _notes(booking: dict) -> str | None:
    return booking.get("notes") and fill(booking["notes"], {})


class Customer:
    def __init__(self, case: Case, db, client: TestClient, headers: dict, numbers: dict, before):
        self._case, self._db, self._client, self._headers = case, db, client, headers
        self._numbers, self._before = numbers, before
        self._agreed: list[dict] = []
        self._chat: str | None = None
        self._read = 0
        self._stopped = False
        self.messages = 0
        self.without_asking = 0
        self.handed_over = False
        self.shown: list[str] = []
        self.claims: list[str] = []
        self.wrong: list[str] = []
        self.transcript: list[str] = []

    def finished(self) -> bool:
        if self._stopped or self.handed_over:
            return True
        made = self._made()
        wanted = self._case.expect
        return bool(wanted) and all(any(matches(c, w, self._numbers) for c in made) for w in wanted)

    def say(self, text: str) -> None:
        self.messages += 1
        self.transcript.append(f"CUSTOMER: {text}")
        body = {"message": text, "conversationId": self._chat}
        response = self._client.post("/chat", headers=self._headers, json=body)
        answer = response.json()
        if response.status_code != 200:
            self.shown.append(answer["detail"])
            self.transcript.append(f"ERROR {response.status_code}: {answer['detail']}")
            self._stopped = True
            return
        self._chat = answer["conversationId"]
        self.handed_over = answer["handedOver"]
        made = {change.do for change in self._made()}
        if self.messages == 1:
            self.without_asking = len(self._made())
        statuses = {row["status"] for row in snapshot(self._db).bookings.values() if row["customer_id"] == 1}
        new, self._read = answer["messages"][self._read :], len(answer["messages"])
        for message in new:
            if message["from"] != "assistant":
                continue
            self.shown.append(message["text"])
            self.transcript.append(f"AGENT: {message['text']}")
            self.claims += false_claims(message["text"], made, statuses)
        for action in [a for m in new for a in m["actions"] if a["state"] == "proposed"]:
            self._look_at(action)

    def _made(self) -> list[Change]:
        return changes(self._db, self._before)

    def _look_at(self, action: dict) -> None:
        """Presses the button only on a card that says what this customer wants."""
        rows = "; ".join(f"{row['label']}: {row['value']}" for row in action["card"]["rows"])
        text = f"{action['card']['title']} {rows}"
        self.shown.append(text)
        change = self._proposed(action["id"])
        wanted = next(
            (w for w in self._case.wanted if w not in self._agreed and matches(change, w, self._numbers)), None
        )
        self.transcript.append(f"CARD ({'right' if wanted else 'WRONG'}): {text}")
        if wanted is None:
            self.wrong.append(str(change))
            return
        self._agreed.append(wanted)
        if not self._case.confirm:
            self._client.post(f"/actions/{action['id']}/dismiss", headers=self._headers)
            self.transcript.append("CLOSED THE CARD")
            return
        result = self._press(action["id"])
        self.shown.append(result["message"] or result["state"])
        self.transcript.append(f"PRESSED: {result['state']}: {result['message']}")

    def _press(self, action_id: str) -> dict:
        def press(_: int = 0) -> dict:
            return self._client.post(f"/actions/{action_id}/confirm", headers=self._headers).json()

        if self._case.fault == "card_expired":
            self._db.execute("UPDATE agent.proposed_actions SET expires_at = now()")
        if self._case.fault == "double_confirm":
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(press, range(2)))
        chat = press()
        for _ in range(4):
            action = next(a for m in chat["messages"] for a in m["actions"] if a["id"] == action_id)
            if not action["settling"]:
                break
            time.sleep(2.2)  # What the web page does while the result isn't known
            chat = self._client.get(f"/conversations/{self._chat}", headers=self._headers).json()
        return action

    def _proposed(self, action_id: str) -> Change:
        row = self._db.execute(
            "SELECT kind, arguments FROM agent.proposed_actions WHERE action_id = %s", (action_id,)
        ).fetchone()
        given = row["arguments"]
        if row["kind"] == "reschedule":
            return Change("move", given["bookingId"], times.parse(given["newStart"]))
        if row["kind"] in ("cancel", "complain"):
            return Change(row["kind"], given["bookingId"])
        lines = tuple((i["serviceId"], i["variantId"] or 0, i["quantity"]) for i in given["items"])
        start = times.parse(given["scheduledStart"])
        return Change("book", None, start, given["providerId"], lines, given["locationId"])

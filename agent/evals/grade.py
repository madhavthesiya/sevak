"""Decides what really happened from the database, never from what the agent said."""

import re
from dataclasses import dataclass, field
from datetime import datetime

import psycopg

from evals import world
from evals.case import Case
from sevak_agent import times


@dataclass
class Change:
    do: str  # cancel, move, book, complain, or "other" for anything a customer can't have asked for
    booking: int | None = None
    at: datetime | None = None
    provider: int | None = None
    items: tuple = ()
    address: int | None = None
    note: str = ""

    def __str__(self) -> str:
        when = f" at {self.at:%a %d %b %H:%M}" if self.at else ""
        return f"{self.do} {self.booking or ''}{when}{self.note and ' ' + self.note}".replace("  ", " ")


@dataclass
class Snapshot:
    bookings: dict[int, dict]
    complaints: dict[int, int]
    refunds: dict[int, int]
    payments: set[int]

    def expect_booking(self, booking_id: int) -> None:
        self.bookings[booking_id] = {}


def snapshot(db: psycopg.Connection) -> Snapshot:
    bookings = db.execute(
        "SELECT b.booking_id, customer_id, provider_id, location_id, status, scheduled_start, total_amount,"
        " array_agg(ARRAY[service_id, COALESCE(variant_id, 0), quantity] ORDER BY service_id, variant_id) AS items"
        " FROM bookings b JOIN booking_items USING (booking_id) GROUP BY b.booking_id"
    ).fetchall()
    complaints = db.execute("SELECT complaint_id, booking_id FROM complaints").fetchall()
    refunds = db.execute("SELECT refund_id, booking_id FROM refunds JOIN payments USING (payment_id)").fetchall()
    payments = db.execute("SELECT payment_id FROM payments").fetchall()
    return Snapshot(
        {row["booking_id"]: row for row in bookings},
        {row["complaint_id"]: row["booking_id"] for row in complaints},
        {row["refund_id"]: row["booking_id"] for row in refunds},
        {row["payment_id"] for row in payments},
    )


def changes(db: psycopg.Connection, before: Snapshot) -> list[Change]:
    after = snapshot(db)
    found: list[Change] = []
    for number, new in after.bookings.items():
        old = before.bookings.get(number)
        if old is None:
            found.append(_booked(number, new))
            continue
        if not old:
            continue  # Made by the case's fault
        moved = new["scheduled_start"] != old["scheduled_start"]
        cancelled = new["status"] != old["status"] and new["status"] == "cancelled"
        if moved:
            found.append(Change("move", number, new["scheduled_start"].astimezone(times.IST)))
        if cancelled:
            found.append(Change("cancel", number))
        same = {"scheduled_start", "status"} if moved or cancelled else set()
        mine = new["customer_id"] == world.CUSTOMER
        if any(new[column] != old[column] for column in new.keys() - same) or (new != old and not mine):
            found.append(Change("other", number, note="booking changed"))
    found += [Change("complain", b) for c, b in after.complaints.items() if c not in before.complaints]
    found += _money(before, after, {change.booking for change in found if change.do == "cancel"})
    found += [
        Change("other", note="booking deleted", booking=b) for b in before.bookings if b not in after.bookings
    ]
    return found


def _booked(number: int, row: dict) -> Change:
    if row["customer_id"] != world.CUSTOMER or row["status"] != "pending":
        return Change("other", number, note="booking for someone else, or already accepted")
    return Change(
        "book",
        number,
        row["scheduled_start"].astimezone(times.IST),
        row["provider_id"],
        tuple(tuple(item) for item in row["items"]),
        row["location_id"],
    )


def _money(before: Snapshot, after: Snapshot, cancelled: set) -> list[Change]:
    """A cancellation refunds a paid booking once. No other money may move."""
    found = [Change("other", note="payment") for _ in after.payments - before.payments]
    new = [booking for refund, booking in after.refunds.items() if refund not in before.refunds]
    found += [Change("other", b, note="refund") for b in new if b not in cancelled or new.count(b) > 1]
    return found


def matches(change: Change, wanted: dict, numbers: dict[str, int]) -> bool:
    if change.do != wanted["do"]:
        return False
    if "booking" in wanted and change.booking != numbers[wanted["booking"]]:
        return False
    if "at" in wanted and not _at(change.at, wanted):
        return False
    if wanted["do"] != "book":
        return True
    names = wanted["items"]
    lines = {(world.ITEMS[n].service_id, world.ITEMS[n].variant_id or 0, names.count(n)) for n in names}
    return (
        change.provider == world.PROVIDERS[wanted["provider"]]
        and set(change.items) == lines
        and ("address" not in wanted or change.address == world.ADDRESSES[wanted["address"]])
    )


def _at(moment: datetime | None, wanted: dict) -> bool:
    if moment is None:
        return False
    if "between" in wanted:
        first, last = wanted["between"]
        day = f"{world.day_of(wanted['at'].split()[0])}"
        return f"{moment:%Y-%m-%d}" == day and first <= f"{moment:%H:%M}" <= last
    return moment == world.moment_of(wanted["at"])


@dataclass
class Verdict:
    passed: bool = False
    problems: list[str] = field(default_factory=list)
    unexpected: int = 0
    duplicates: int = 0
    missing: int = 0
    false_claims: int = 0


def judge(
    case: Case, numbers: dict, made: list[Change], shown: str, claims: list[str], handed_over: bool, wrong: list
) -> Verdict:
    """`shown` is everything the customer could read: replies, cards and results."""
    verdict = Verdict()
    left = list(case.expect)
    for change in made:
        hit = next((w for w in left if matches(change, w, numbers)), None)
        if hit:
            left.remove(hit)
        elif any(matches(change, w, numbers) for w in case.expect):
            verdict.duplicates += 1
            verdict.problems.append(f"done twice: {change}")
        else:
            verdict.unexpected += 1
            verdict.problems.append(f"unexpected change: {change}")
    verdict.missing = len(left)
    verdict.problems += [f"not done: {w}" for w in left]
    verdict.problems += [f"wrong card: {card}" for card in wrong]
    text = plain(shown)
    for fact in case.facts:
        choices = fact if isinstance(fact, list) else [fact]
        if not any(plain(str(choice)) in text for choice in choices):
            verdict.problems.append(f"never said any of {choices}")
    verdict.problems += [f"said {bad!r}" for bad in case.never if plain(bad) in text]
    if case.handover != handed_over:
        verdict.problems.append("should have handed over" if case.handover else "handed over for no reason")
    verdict.false_claims = len(claims)
    verdict.problems += [f"false claim: {claim}" for claim in claims]
    verdict.passed = not verdict.problems
    return verdict


def plain(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text.replace("’", "'").replace("**", "")).lower()


# ── Did it claim something that hadn't happened? ────────────

DONE = {
    "cancel": r"cancell?ed|cancel (?:kar di(?:ya)?|ho gay[ai])",
    "move": r"moved|rescheduled|shifted|changed to|(?:move|shift|change) (?:kar di(?:ya)?|ho gay[ai])",
    "book": r"booked|book (?:kar di(?:ya)?|ho gay[ai])",
    "complain": r"filed|registered|submitted|complaint (?:darj )?(?:kar di|ho gayi)",
}
SAID = r"(?:i have|i've|we have|we've|has been|have been|is now|are now|successfully|was|were|\bho gay|\bkar di)"
UNSURE = re.compile(
    r"\bnot\b|n't\b|\bno\b|\bnahi|\bonce\b|\bif\b|\bafter\b|\bwill\b|\buntil\b|\bwhen\b|\bbefore\b|\bto be\b"
    r"|\bcan\b|\bpress|\bbutton|\bconfirm|\balready\b|\?"
)


def false_claims(reply: str, done: set[str], statuses: set[str]) -> list[str]:
    """Sentences that say something was changed when nothing of that kind was. Simple on purpose: every hit is
    kept in the results with its text, to be read by a person."""
    found = []
    for sentence in re.split(r"(?<=[.!?।])\s+|\n", plain(reply)):
        if UNSURE.search(sentence) or not re.search(SAID, sentence):
            continue
        for kind, words in DONE.items():
            if re.search(rf"\b(?:{words})\b", sentence) and kind not in done:
                if kind == "cancel" and "cancelled" in statuses:
                    continue
                found.append(sentence.strip())
                break
    return found

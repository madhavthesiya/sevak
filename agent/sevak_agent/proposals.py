"""The tools that prepare a change. They check what they can and build the card; none of them changes anything."""

from datetime import timedelta
from typing import Any

from sevak_agent import times
from sevak_agent.tools import BOOKING_ID, OPEN, Proposal, Tool, ToolProblem, Turn, as_moment

NOTICE = timedelta(hours=2)


def rupees(amount: float) -> str:
    """₹1,50,000.00, grouped the Indian way like the rest of SEVAK."""
    whole, paise = f"{amount:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return f"₹{head},{tail}.{paise}" if head else f"₹{tail}.{paise}"


def bill_number(booking_id: int) -> str:
    return f"{booking_id:05d}"


def _changeable(turn: Turn, booking_id: int, change: str) -> dict:
    """The booking, if the rules allow changing it. The API checks again when the customer confirms."""
    detail = turn.api.booking(booking_id)
    booking = detail["booking"]
    if booking["status"] not in OPEN:
        raise ToolProblem(f"Booking {booking_id} is {booking['status']}, so it can't be {change}")
    if times.parse(booking["scheduledStart"]) - times.now() < NOTICE:
        raise ToolProblem(f"Booking {booking_id} starts in less than 2 hours, so it can't be {change}")
    return detail


def _what(detail: dict) -> list[tuple[str, str]]:
    booking = detail["booking"]
    return [
        ("Booking", f"No. {bill_number(booking['bookingId'])}"),
        ("Service", _services(detail["items"])),
        ("With", booking["providerName"]),
    ]


def _services(items: list[dict]) -> str:
    return ", ".join(
        item["serviceName"]
        + (f" ({item['variantName']})" if item.get("variantName") else "")
        + (f" ×{item['quantity']}" if item["quantity"] > 1 else "")
        for item in items
    )


def propose_cancel(turn: Turn, booking_id: int, reason: str | None = None) -> Any:
    detail = _changeable(turn, booking_id, "cancelled")
    booking = detail["booking"]
    paid = booking.get("paymentStatus") == "success"
    return turn.propose(
        Proposal(
            kind="cancel",
            subject=f"booking {booking_id}",
            arguments={
                "bookingId": booking_id,
                "reason": (reason or "").strip()[:500] or "Cancelled in the support chat",
                "refund": booking["totalAmount"] if paid else None,
            },
            title="Cancel this booking?",
            rows=[
                *_what(detail),
                ("When", times.for_people(times.parse(booking["scheduledStart"]))),
                ("Refund", rupees(booking["totalAmount"]) if paid else "Nothing was paid"),
            ],
            button="Cancel booking",
        )
    )


def propose_reschedule(turn: Turn, booking_id: int, new_start: str) -> Any:
    detail = _changeable(turn, booking_id, "moved")
    booking = detail["booking"]
    wanted = as_moment(new_start)
    current = times.parse(booking["scheduledStart"])
    if wanted == current:
        raise ToolProblem(f"Booking {booking_id} is already at {times.for_model(current)}")
    if wanted < times.now():
        raise ToolProblem(f"{times.for_model(wanted)} is in the past. It is now {times.for_model(times.now())}")
    free = [times.parse(s["start"]) for s in turn.api.move_slots(booking_id, wanted.date().isoformat(), 1)]
    if wanted not in free:
        raise ToolProblem(_not_free(wanted, free))
    return turn.propose(
        Proposal(
            kind="reschedule",
            subject=f"booking {booking_id}",
            arguments={
                "bookingId": booking_id,
                "newStart": wanted.isoformat(),
                "expectedStart": booking["scheduledStart"],
            },
            title="Move this booking?",
            rows=[
                *_what(detail),
                ("From", times.for_people(current)),
                ("To", times.for_people(wanted)),
                ("Price", f"{rupees(booking['totalAmount'])}, no change"),
            ],
            button="Move booking",
        )
    )


def _not_free(wanted: Any, free: list) -> str:
    that_day = next(iter(times.start_times(free).values()), "none")
    return f"{times.for_model(wanted)} isn't free. Free start times that day: {that_day}"


PROPOSAL_TOOLS = [
    Tool(
        "propose_cancel",
        "Show the customer a card to cancel one booking. Nothing is cancelled until they press its button.",
        {"booking_id": BOOKING_ID, "reason": {"type": "string", "description": "Why, if they said"}},
        propose_cancel,
        ("booking_id",),
    ),
    Tool(
        "propose_reschedule",
        "Show the customer a card to move one booking. Nothing is moved until they press its button.",
        {
            "booking_id": BOOKING_ID,
            "new_start": {"type": "string", "description": "India time, such as 2027-01-05T15:00"},
        },
        propose_reschedule,
        ("booking_id", "new_start"),
    ),
]

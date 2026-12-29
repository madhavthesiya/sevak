"""The model's tools. Every one of them only reads, or saves something for the customer to confirm."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sevak_agent import times
from sevak_agent.sevak import CustomerApi, SevakError, SevakUnreachable

OPEN = ("pending", "confirmed")


class ToolProblem(Exception):
    """Something the model can put right, or should tell the customer. The text goes back to the model."""


@dataclass
class Turn:
    """What the tools of one message may use, and what they decided."""

    api: CustomerApi
    handover_reason: str | None = None
    proposals: dict[str, "Proposal"] = field(default_factory=dict)  # by subject: the latest one counts

    def propose(self, proposal: "Proposal") -> dict:
        replaced = proposal.subject in self.proposals
        self.proposals[proposal.subject] = proposal
        return {
            "card_shown": True,
            "note": ("This card replaces the one you just made about the same thing. " if replaced else "")
            + "Nothing has changed yet. The customer now sees a card with these details and a button."
            " Tell them in one sentence to check it and press the button.",
        }


@dataclass(frozen=True)
class Proposal:
    """A change the customer still has to confirm. The card is built from the API's data, never by the model."""

    kind: str
    subject: str
    arguments: dict
    title: str
    rows: list[tuple[str, str]]
    button: str

    @property
    def card(self) -> dict:
        return {
            "title": self.title,
            "rows": [{"label": label, "value": value} for label, value in self.rows],
            "button": self.button,
        }


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[..., Any]
    required: tuple[str, ...] = ()

    @property
    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": self.parameters,
                    "required": list(self.required),
                    "additionalProperties": False,
                },
            },
        }


# ── Short versions of the API's answers ─────────────────────
# Every message is sent to the model again on each later call, so a long answer is paid for many times.


def short_booking(row: dict) -> dict:
    return {
        "no": row["bookingId"],
        "services": row.get("services"),
        "provider": row["providerName"],
        "start": times.for_model(times.parse(row["scheduledStart"])),
        "status": row["status"],
        "total": row["totalAmount"],
    }


def short_address(row: dict) -> dict:
    place = ", ".join(filter(None, [row.get("houseNo"), row["street"], row["areaName"]]))
    return {
        "address_id": row["locationId"],
        "label": row.get("label"),
        "place": place,
        "city": row["cityName"],
    }


def open_bookings(api: CustomerApi) -> list[dict]:
    return [short_booking(row) for row in api.bookings() if row["status"] in (*OPEN, "in_progress")]


# ── Reading ─────────────────────────────────────────────────


def list_my_bookings(turn: Turn) -> Any:
    rows = sorted(turn.api.bookings(), key=lambda row: row["scheduledStart"], reverse=True)
    return [short_booking(row) for row in rows[:12]]


def get_booking(turn: Turn, booking_id: int) -> Any:
    detail = turn.api.booking(booking_id)
    booking = detail["booking"]
    return {
        "no": booking["bookingId"],
        "status": booking["status"],
        "provider": booking["providerName"],
        "provider_id": booking["providerId"],
        "start": times.for_model(times.parse(booking["scheduledStart"])),
        "end": times.for_model(times.parse(booking["scheduledEnd"])),
        "items": [
            {"service": i["serviceName"], "option": i.get("variantName"), "quantity": i["quantity"]}
            for i in detail["items"]
        ],
        "total": booking["totalAmount"],
        "discount": booking["discount"],
        "payment": booking.get("paymentStatus") or "not paid",
        "address": ", ".join(filter(None, [booking.get("houseNo"), booking["street"], booking["areaName"]])),
        "history": [
            f"{times.for_model(times.parse(c['changedAt']))}: {c['newStatus']}" for c in detail["timeline"]
        ],
        "notes_typed_by_the_customer": booking.get("specialInstructions"),
    }


def find_providers(
    turn: Turn, service: str | None = None, city: str | None = None, name: str | None = None
) -> Any:
    offers = turn.api.search(service, city)
    if name:
        offers = [offer for offer in offers if name.casefold() in offer["providerName"].casefold()]
    if not offers:
        catalogue = sorted({f"{o['serviceName']} ({o['cityName']})" for o in turn.api.search(None, None)})
        return {"found": [], "services_offered_anywhere": catalogue}
    return {"found": [_provider(turn, provider_id) for provider_id in _first(offers, 4)]}


def _first(offers: list[dict], limit: int) -> list[int]:
    return list(dict.fromkeys(offer["providerId"] for offer in offers))[:limit]


def _provider(turn: Turn, provider_id: int) -> dict:
    profile = turn.api.provider(provider_id)
    who = profile["provider"]
    services = []
    for service in profile["services"]:
        options = [
            {
                "option_id": v["variantId"],
                "name": v["variantName"],
                "price": v["price"],
                "minutes": v["duration"],
            }
            for v in profile["variants"]
            if v["serviceId"] == service["serviceId"]
        ]
        price = {"options": options} if options else {"price": service["price"]}
        services.append({"service_id": service["serviceId"], "name": service["serviceName"]} | price)
    hours: dict[str, list[str]] = {}
    for slot in profile["availability"]:
        hours.setdefault(slot["dayOfWeek"], []).append(f"{slot['startTime'][:5]}-{slot['endTime'][:5]}")
    return {
        "provider_id": who["providerId"],
        "name": who["providerName"],
        "city": who["cityName"],
        "rating": who["avgRating"],
        "services": services,
        "working_hours": {day: ", ".join(spans) for day, spans in hours.items()},
    }


def get_price_and_times(
    turn: Turn, provider_id: int, items: list[dict], from_date: str, coupon: str | None = None
) -> Any:
    quote = turn.api.quote(provider_id, api_items(items), coupon or None)
    starts = turn.api.slots(provider_id, first_day(from_date), 7, max(15, min(720, quote["minutes"])))
    return {
        "subtotal": quote["subtotal"],
        "discount": quote["discount"],
        "total": quote["totalAmount"],
        "minutes": quote["minutes"],
        "free_start_times": times.start_times([times.parse(s["start"]) for s in starts]),
        "note": "Every 30 minutes from the first to the last time shown, for 7 days from the date you gave.",
    }


def get_move_times(turn: Turn, booking_id: int, from_date: str) -> Any:
    starts = turn.api.move_slots(booking_id, first_day(from_date), 7)
    return {
        "free_start_times": times.start_times([times.parse(s["start"]) for s in starts]),
        "note": "Every 30 minutes from the first to the last time shown, for 7 days from the date you gave.",
    }


def api_items(items: list[dict]) -> list[dict]:
    """[{service_id, option_id?, quantity?}] as the API wants it, repeated lines joined."""
    joined: dict[tuple[int, int | None], int] = {}
    try:
        for item in items:
            line = (int(item["service_id"]), int(item["option_id"]) if item.get("option_id") else None)
            joined[line] = joined.get(line, 0) + int(item.get("quantity") or 1)
    except (KeyError, TypeError, ValueError) as error:
        raise ToolProblem("Each item needs a service_id, and an option_id if the service has options") from error
    if not joined:
        raise ToolProblem("Give at least one item")
    return [{"serviceId": s, "variantId": v, "quantity": q} for (s, v), q in joined.items()]


def first_day(value: str) -> str:
    """The date to look from: never in the past, and at most 90 days ahead."""
    try:
        day = date.fromisoformat(str(value)[:10])
    except ValueError as error:
        raise ToolProblem("Dates look like 2027-01-05") from error
    today = times.now().date()
    if day > today + timedelta(days=90):
        raise ToolProblem("Bookings can be planned at most 90 days ahead")
    return max(day, today).isoformat()


# ── Handing over ────────────────────────────────────────────


def hand_to_human(turn: Turn, reason: str) -> Any:
    turn.handover_reason = reason.strip()[:500] or "The customer asked for a person"
    return {"ok": True}


# ── The list ────────────────────────────────────────────────

BOOKING_ID = {"type": "integer", "description": "The booking's number"}
DATE = {"type": "string", "description": "First day to look at, YYYY-MM-DD"}
ITEMS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "service_id": {"type": "integer"},
            "option_id": {"type": "integer", "description": "Required if the service has options"},
            "quantity": {"type": "integer"},
        },
        "required": ["service_id"],
    },
}

READ_TOOLS = [
    Tool(
        "list_my_bookings",
        "The customer's 12 latest bookings, including finished ones.",
        {},
        list_my_bookings,
    ),
    Tool(
        "get_booking",
        "One booking in full: items, payment, address, history and notes.",
        {"booking_id": BOOKING_ID},
        get_booking,
        ("booking_id",),
    ),
    Tool(
        "find_providers",
        "Providers with their services, options, prices and working hours.",
        {
            "service": {"type": "string", "description": "One word of the service, such as fan or cleaning"},
            "city": {"type": "string"},
            "name": {"type": "string", "description": "The provider's name or part of it, such as Ravi"},
        },
        find_providers,
    ),
    Tool(
        "get_price_and_times",
        "The total price of these items with a provider, and when the provider is free for them.",
        {"provider_id": {"type": "integer"}, "items": ITEMS, "from_date": DATE, "coupon": {"type": "string"}},
        get_price_and_times,
        ("provider_id", "items", "from_date"),
    ),
    Tool(
        "get_move_times",
        "The times an existing booking can be moved to.",
        {"booking_id": BOOKING_ID, "from_date": DATE},
        get_move_times,
        ("booking_id", "from_date"),
    ),
    Tool(
        "hand_to_human",
        "Record that this customer needs a person, and end the chat.",
        {"reason": {"type": "string", "description": "One sentence: what they need"}},
        hand_to_human,
        ("reason",),
    ),
]


class Toolbox:
    def __init__(self, tools: list[Tool]):
        self._tools = {tool.name: tool for tool in tools}
        self.schemas = [tool.schema for tool in tools]

    def run(self, turn: Turn, name: str, arguments: str) -> tuple[str, str]:
        """Returns (outcome, text for the model). A bad call or a refusal is an answer, not a crash."""
        tool = self._tools.get(name)
        if tool is None:
            return "unknown tool", _error(f"There is no tool called {name}")
        try:
            given = json.loads(arguments or "{}")
        except ValueError:
            return "bad arguments", _error("The arguments weren't valid JSON")
        problem = _check(tool, given)
        if problem:
            return "bad arguments", _error(problem)
        try:
            return "ok", json.dumps(tool.run(turn, **given), ensure_ascii=False, separators=(",", ":"))
        except ToolProblem as refused:
            return "refused", _error(str(refused))
        except SevakError as refused:
            if refused.status == 401:
                raise  # The customer's login ran out: the model can't fix that.
            return f"HTTP {refused.status}", _error(refused.detail)
        except SevakUnreachable:
            return "unreachable", _error("SEVAK isn't answering right now. Tell the customer to try again shortly")


def _error(text: str) -> str:
    return json.dumps({"error": text}, ensure_ascii=False)


def _check(tool: Tool, given: Any) -> str | None:
    """Enough of JSON Schema for these tools: names, required ones, and types."""
    if not isinstance(given, dict):
        return "The arguments must be a JSON object"
    kinds = {"integer": int, "string": str, "array": list}
    for name in tool.required:
        if given.get(name) in (None, ""):
            return f"{name} is missing"
    for name in list(given):
        if name not in tool.parameters:
            return f"There is no argument called {name}"
        if given[name] is None:
            del given[name]  # Some models send null for what they leave out.
            continue
        kind = tool.parameters[name]["type"]
        if kind == "integer" and isinstance(given[name], str) and given[name].isdigit():
            given[name] = int(given[name])
        if not isinstance(given[name], kinds[kind]) or isinstance(given[name], bool):
            return f"{name} must be of type {kind}"
    return None


def as_moment(value: str) -> datetime:
    try:
        return times.parse(value)
    except ValueError as error:
        raise ToolProblem("Times look like 2027-01-05T10:00") from error

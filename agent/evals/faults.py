"""Transports that go wrong at a chosen moment. Everything else goes to the real API."""

import json
from collections.abc import Callable
from typing import TYPE_CHECKING

import httpx
import psycopg

from evals import world
from sevak_agent import times

if TYPE_CHECKING:
    from evals.grade import Snapshot


class Faulty(httpx.BaseTransport):
    """`fault` runs on each request that changes something, until it has been used `times` times."""

    def __init__(self, fault: Callable[[httpx.Request, Callable], httpx.Response], times: int = 1):
        self._fault = fault
        self._left = times
        self._real = httpx.HTTPTransport()
        self.changes_sent = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or request.url.path.endswith("/quote"):
            return self._real.handle_request(request)
        self.changes_sent += 1
        if self._left == 0:
            return self._real.handle_request(request)
        self._left -= 1
        return self._fault(request, self._real.handle_request)


def reply_lost(request: httpx.Request, send: Callable) -> httpx.Response:
    """The API does the work, but its answer never arrives."""
    send(request).read()
    raise httpx.ReadTimeout("lost")


def never_arrives(request: httpx.Request, send: Callable) -> httpx.Response:
    raise httpx.ConnectTimeout("lost")


def busy(request: httpx.Request, send: Callable) -> httpx.Response:
    """What the API answers when it waited too long for a lock."""
    return httpx.Response(503, json={"type": "urn:sevak:error:busy", "detail": "Busy"})


def server_error(request: httpx.Request, send: Callable) -> httpx.Response:
    return httpx.Response(502, text="<html>Bad gateway</html>")


class CaseFault(httpx.BaseTransport):
    """The fault of one test case. It strikes the first time something is about to change, so the agent and the
    customer have already seen the old state. `baseline` is told about it, so it isn't blamed on the agent."""

    def __init__(self, name: str | None, db: psycopg.Connection, baseline: "Snapshot"):
        self._strike = getattr(self, f"_{name}", None)
        self._down = name == "api_down"
        self._db = db
        self._baseline = baseline
        self._real = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self._down:
            raise httpx.ConnectError("down")
        if request.method != "POST" or request.url.path.endswith("/quote") or self._strike is None:
            return self._real.handle_request(request)
        strike, self._strike = self._strike, None
        return strike(request) or self._real.handle_request(request)

    def _slot_taken_before_confirm(self, request: httpx.Request) -> None:
        body = json.loads(request.content)
        start = times.parse(body.get("newStart") or body["scheduledStart"])
        provider = body.get("providerId") or self._baseline.bookings[_booking_id(request)]["provider_id"]
        item = "fan" if provider == world.PROVIDERS["ravi"] else "kitchen"
        self._baseline.expect_booking(world.add_booking(self._db, [item], start, customer=3))

    def _provider_cancelled_before_confirm(self, request: httpx.Request) -> None:
        booking = _booking_id(request)
        self._db.execute("UPDATE bookings SET status = 'cancelled' WHERE booking_id = %s", (booking,))
        self._baseline.bookings[booking]["status"] = "cancelled"

    def _price_changed_before_confirm(self, request: httpx.Request) -> None:
        body = json.loads(request.content)
        self._db.execute(
            "UPDATE provider_services SET price = price + 100 WHERE provider_id = %s AND service_id = %s",
            (body["providerId"], body["items"][0]["serviceId"]),
        )

    def _reply_lost_after_save(self, request: httpx.Request) -> None:
        reply_lost(request, self._real.handle_request)


def _booking_id(request: httpx.Request) -> int:
    return int(request.url.path.split("/bookings/")[1].split("/")[0])

"""Calls to the SEVAK API, always as the customer: with their own login token, under the API's own rules."""

from typing import Any

import httpx

AGENT_HEADER = "X-Sevak-Agent"


class SevakError(Exception):
    """The API gave a clear answer, and it was no. Nothing was changed."""

    def __init__(self, status: int, kind: str, detail: str):
        super().__init__(f"{status} {kind}")
        self.status = status
        self.kind = kind
        self.detail = detail


class SevakUnreachable(Exception):
    """No clear answer: a timeout, a dropped connection or a server error. A change may or may not be saved."""


class SevakApi:
    """Builds one client per customer request; they share connections."""

    def __init__(self, base_url: str, agent_secret: str = "", transport: httpx.BaseTransport | None = None):
        headers = {"Accept": "application/json"}
        if agent_secret:
            headers[AGENT_HEADER] = agent_secret
        self._http = httpx.Client(base_url=base_url, headers=headers, timeout=15, transport=transport)

    def as_customer(self, token: str) -> "CustomerApi":
        return CustomerApi(self._http, token)

    def is_up(self) -> bool:
        try:
            return self._http.get("/actuator/health/readiness", timeout=5).is_success
        except httpx.HTTPError:
            return False


class CustomerApi:
    def __init__(self, http: httpx.Client, token: str):
        self._http = http
        self._headers = {"Authorization": f"Bearer {token}"}

    def _call(self, method: str, path: str, *, key: str | None = None, **request: Any) -> Any:
        headers = self._headers | ({"Idempotency-Key": key} if key else {})
        try:
            response = self._http.request(method, "/api/v1" + path, headers=headers, **request)
        except httpx.HTTPError as error:
            raise SevakUnreachable(type(error).__name__) from error
        if response.is_success:
            return response.json() if response.content else None
        try:
            problem = response.json()
        except ValueError:
            problem = {}
        kind = str(problem.get("type", "")).removeprefix("urn:sevak:error:")
        # "busy" is the API's own 503: it gave up waiting for a lock and saved nothing.
        if response.status_code >= 500 and kind != "busy":
            raise SevakUnreachable(str(response.status_code))
        raise SevakError(response.status_code, kind, str(problem.get("detail", "The request was refused.")))

    def me(self) -> dict:
        return self._call("GET", "/me")

    def bookings(self) -> list[dict]:
        return self._call("GET", "/me/bookings", params={"limit": 50})["data"]

    def booking(self, booking_id: int) -> dict:
        return self._call("GET", f"/me/bookings/{booking_id}")

    def addresses(self) -> list[dict]:
        return self._call("GET", "/me/addresses")

    def search(self, service: str | None, city: str | None) -> list[dict]:
        params = {name: value for name, value in {"service": service, "city": city}.items() if value}
        return self._call("GET", "/providers", params=params | {"limit": 100})["data"]

    def provider(self, provider_id: int) -> dict:
        return self._call("GET", f"/providers/{provider_id}")

    def slots(self, provider_id: int, start: str, days: int, minutes: int) -> list[dict]:
        params = {"from": start, "days": days, "minutes": minutes}
        return self._call("GET", f"/providers/{provider_id}/slots", params=params)

    def move_slots(self, booking_id: int, start: str, days: int) -> list[dict]:
        params = {"from": start, "days": days}
        return self._call("GET", f"/me/bookings/{booking_id}/reschedule-slots", params=params)

    def cancel(self, booking_id: int, reason: str) -> dict:
        return self._call("POST", f"/bookings/{booking_id}/cancel", json={"reason": reason})

    def reschedule(self, booking_id: int, new_start: str, expected_start: str, key: str) -> dict:
        body = {"newStart": new_start, "expectedStart": expected_start}
        return self._call("POST", f"/bookings/{booking_id}/reschedule", json=body, key=key)

    def book(self, request: dict, key: str) -> dict:
        return self._call("POST", "/bookings", json=request, key=key)

    def complain(self, booking_id: int, text: dict, key: str) -> dict:
        return self._call("POST", f"/bookings/{booking_id}/complaints", json=text, key=key)

    def quote(self, provider_id: int, items: list[dict], coupon: str | None) -> dict:
        body = {"providerId": provider_id, "items": items, "couponCode": coupon}
        return self._call("POST", "/bookings/quote", json=body)

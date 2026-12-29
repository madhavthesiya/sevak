"""Transports that go wrong at a chosen moment. Everything else goes to the real API."""

from collections.abc import Callable

import httpx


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

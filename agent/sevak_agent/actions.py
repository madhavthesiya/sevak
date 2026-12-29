"""Running a confirmed proposal exactly once.

The customer's click sends only the proposal's ID; what runs is the saved row. Its states:

    proposed ── confirm ──> executing ──> done or failed    (the API answered)
        │                       │
        ├── dismiss             └──────> unknown            (it didn't, so the change may or may not be saved)
        └── 5 minutes: expired              │
                                            └── settled by sending the same request again with the same key,
                                                which the API runs at most once

"executing" is saved before the API is called. If this service stops half-way, the row says so, and the next
read settles it the same way.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sevak_agent import times
from sevak_agent.proposals import bill_number, rupees
from sevak_agent.sevak import CustomerApi, SevakError, SevakUnreachable
from sevak_agent.store import Action, Store

log = logging.getLogger("sevak_agent")

BUSY_TRIES = 3
GIVEN_UP = "SEVAK didn't answer. Please look at My bookings to see whether this went through."


@dataclass(frozen=True)
class Kind:
    # Sends the request and returns what to tell the customer. The key makes a repeat harmless.
    run: Callable[[CustomerApi, dict, str], str]
    # For a request without a key: finds out from the API whether it was already done.
    already_done: Callable[[CustomerApi, dict], str | None] = lambda api, arguments: None


def _cancel(api: CustomerApi, arguments: dict, key: str) -> str:
    api.cancel(arguments["bookingId"], arguments["reason"])
    return _cancelled(arguments)


def _was_cancelled(api: CustomerApi, arguments: dict) -> str | None:
    status = api.booking(arguments["bookingId"])["booking"]["status"]
    return _cancelled(arguments) if status == "cancelled" else None


def _cancelled(arguments: dict) -> str:
    done = f"Booking {bill_number(arguments['bookingId'])} is cancelled."
    return f"{done} {rupees(arguments['refund'])} will be refunded." if arguments["refund"] else done


def _reschedule(api: CustomerApi, arguments: dict, key: str) -> str:
    moved = api.reschedule(arguments["bookingId"], arguments["newStart"], arguments["expectedStart"], key)
    when = times.for_people(times.parse(moved["scheduledStart"]))
    return f"Booking {bill_number(arguments['bookingId'])} is now on {when}."


def _book(api: CustomerApi, arguments: dict, key: str) -> str:
    booking = api.book(arguments, key)
    when = times.for_people(times.parse(booking["scheduledStart"]))
    return (
        f"Booking {bill_number(booking['bookingId'])} for {when} is with the provider."
        " It is confirmed once they accept, within a day."
    )


def _complain(api: CustomerApi, arguments: dict, key: str) -> str:
    text = {"subject": arguments["subject"], "description": arguments["description"]}
    filed = api.complain(arguments["bookingId"], text, key)
    return f"Complaint {filed['complaintId']} about booking {bill_number(arguments['bookingId'])} is filed."


KINDS = {
    "cancel": Kind(_cancel, _was_cancelled),
    "reschedule": Kind(_reschedule),
    "book": Kind(_book),
    "complain": Kind(_complain),
}


class Actions:
    def __init__(self, store: Store):
        self._store = store

    def confirm(self, api: CustomerApi, user_id: int, action_id: UUID) -> UUID | None:
        """Runs the proposal if it is still open. A second click changes nothing and gets the current state.
        Returns the conversation, or None if this customer has no such proposal."""
        action = self._store.claim(user_id, action_id)
        if action:
            self._execute(api, user_id, action, first=True)
            return action.conversation_id
        return self._store.conversation_of(user_id, action_id)

    def dismiss(self, user_id: int, action_id: UUID) -> UUID | None:
        return self._store.dismiss(user_id, action_id)

    def settle(self, api: CustomerApi, user_id: int, conversation_id: UUID) -> None:
        """Finds out how unfinished actions ended, and finishes the ones that never started."""
        while action := self._store.claim_unsettled(user_id, conversation_id):
            self._execute(api, user_id, action, first=False)

    def _execute(self, api: CustomerApi, user_id: int, action: Action, *, first: bool) -> None:
        kind = KINDS[action.kind]
        try:
            done = None if first else kind.already_done(api, action.arguments)
            state, message = "done", done or self._run(kind, api, action)
        except SevakError as refused:
            state, message = "failed", f"{refused.detail.rstrip('.')}. Nothing was changed."
        except SevakUnreachable as error:
            log.warning("No clear answer for action %s: %s", action.action_id, error)
            state, message = "unknown", "SEVAK didn't answer in time. Checking whether it went through."
        self._store.finish(user_id, action, state, message)

    @staticmethod
    def _run(kind: Kind, api: CustomerApi, action: Action) -> str:
        for attempt in range(1, BUSY_TRIES + 1):
            try:
                return kind.run(api, action.arguments, str(action.action_id))
            except SevakError as refused:
                # The API waited too long for a lock and saved nothing.
                if refused.kind != "busy" or attempt == BUSY_TRIES:
                    raise
                time.sleep(1)
        raise AssertionError("unreachable")


def view(action: Action) -> dict[str, Any]:
    """What the customer's screen needs. "settling" means: ask again shortly."""
    return {
        "id": str(action.action_id),
        "kind": action.kind,
        "state": action.state,
        "card": action.card,
        "expiresAt": action.expires_at.isoformat(),
        "settling": action.state in ("executing", "unknown") and not action.given_up,
        "message": GIVEN_UP if action.given_up else action.message,
    }

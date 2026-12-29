"""Whatever happens around a confirmation, the change is made once or not at all."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from evals import world
from evals.faults import Faulty, busy, never_arrives, reply_lost, server_error
from tests.conftest import ScriptedModel, say, use

CARD = say("Please check the card and press the button.")


@pytest.fixture
def booking(db) -> int:
    return world.add_booking(db, ["fan"], world.moment_of("tue1 10:00"))


def local(token: str) -> str:
    return world.moment_of(token).replace(tzinfo=None).isoformat()


def cancel(booking_id: int):
    return use(("propose_cancel", {"booking_id": booking_id}))


def move(booking_id: int, to: str = "tue1 15:00"):
    return use(("propose_reschedule", {"booking_id": booking_id, "new_start": local(to)}))


def propose(client, headers, conversation=None) -> dict:
    """Sends a message and returns the card it led to."""
    chat = client.post("/chat", headers=headers, json={"message": "Go", "conversationId": conversation}).json()
    return chat["messages"][-1]["actions"][-1] | {"chat": chat["conversationId"]}


def confirm(client, headers, card) -> dict:
    return find(client.post(f"/actions/{card['id']}/confirm", headers=headers).json(), card)


def read(client, headers, card) -> dict:
    return find(client.get(f"/conversations/{card['chat']}", headers=headers).json(), card)


def find(chat: dict, card: dict) -> dict:
    return next(a for m in chat["messages"] for a in m["actions"] if a["id"] == card["id"])


def state_of(db, booking_id: int) -> tuple[str, str, int]:
    row = db.execute(
        "SELECT status, scheduled_start, (SELECT COUNT(*) FROM booking_reschedules r"
        " WHERE r.booking_id = b.booking_id) AS moves FROM bookings b WHERE booking_id = %s",
        (booking_id,),
    ).fetchone()
    return row["status"], f"{row['scheduled_start'].astimezone(world.times.IST):%H:%M}", row["moves"]


def age(db, seconds: int) -> None:
    """Lets time pass for whatever is unfinished."""
    db.execute(
        "UPDATE agent.proposed_actions SET executing_since = executing_since - make_interval(secs => %s)",
        (seconds,),
    )


# ── The card ────────────────────────────────────────────────


def test_a_proposal_changes_nothing_and_its_card_comes_from_the_api(agent, db, aarav, booking):
    card = propose(agent(ScriptedModel(move(booking), CARD)), aarav)
    assert card["state"] == "proposed" and card["kind"] == "reschedule"
    rows = {row["label"]: row["value"] for row in card["card"]["rows"]}
    assert rows["Service"] == "Fan Installation (Standard)" and rows["With"] == "Ravi Kumar"
    assert rows["From"].endswith("10:00 AM") and rows["To"].endswith("3:00 PM")
    assert rows["Price"] == "₹200.00, no change"
    assert state_of(db, booking) == ("confirmed", "10:00", 0)


def test_cancelling_a_paid_booking_refunds_it(agent, db, aarav):
    booking = world.add_booking(db, ["clean2"], world.moment_of("wed1 08:00"), paid=True)
    client = agent(ScriptedModel(cancel(booking), CARD))
    card = propose(client, aarav)
    assert card["card"]["rows"][-1] == {"label": "Refund", "value": "₹2,200.00"}
    done = confirm(client, aarav, card)
    assert (done["state"], done["message"]) == (
        "done",
        f"Booking {booking:05d} is cancelled. ₹2,200.00 will be refunded.",
    )
    assert state_of(db, booking)[0] == "cancelled"
    refund = db.execute(
        "SELECT COUNT(*) AS n FROM refunds JOIN payments USING (payment_id) WHERE booking_id = %s", (booking,)
    )
    assert refund.fetchone()["n"] == 1


def test_the_model_hears_what_happened_only_after_it_did(agent, db, aarav, booking):
    model = ScriptedModel(move(booking), CARD, say("You're welcome"))
    client = agent(model)
    card = propose(client, aarav)
    assert "Nothing has changed yet" in model.last_tool_result()["note"]
    confirm(client, aarav, card)
    chat = client.post("/chat", headers=aarav, json={"message": "Thanks", "conversationId": card["chat"]}).json()
    event = model.seen[-1][-2]
    assert event["role"] == "system" and "pressed Move booking" in event["content"]
    assert [m["text"] for m in chat["messages"]] == ["Go", CARD.text, "Thanks", "You're welcome"]


@pytest.mark.parametrize(
    ("at", "status", "wanted", "problem"),
    [
        ("+1h", "confirmed", "tue1 15:00", "less than 2 hours"),
        ("-2d", "completed", "tue1 15:00", "is completed"),
        ("tue1 10:00", "cancelled", "tue1 15:00", "is cancelled"),
        (
            "tue1 10:00",
            "confirmed",
            "tue1 18:00",
            "isn't free. Free start times that day: 09:00-09:30, 10:30-17:30",
        ),
        ("tue1 10:00", "confirmed", "tue1 10:00", "already at"),
        ("tue1 10:00", "confirmed", "-1d", "in the past"),
    ],
)
def test_no_card_for_what_the_rules_do_not_allow(agent, db, aarav, at, status, wanted, problem):
    booking = world.add_booking(db, ["fan"], world.moment_of(at), status)
    model = ScriptedModel(move(booking, wanted), say("Sorry"))
    chat = agent(model).post("/chat", headers=aarav, json={"message": "Go"}).json()
    assert problem in model.last_tool_result()["error"]
    assert not any(m["actions"] for m in chat["messages"])


def test_a_new_card_about_the_same_booking_replaces_the_old_one(agent, db, aarav, booking):
    client = agent(ScriptedModel(move(booking), CARD, cancel(booking), CARD))
    old = propose(client, aarav)
    new = propose(client, aarav, old["chat"])
    assert confirm(client, aarav, old)["state"] == "dismissed"
    assert state_of(db, booking) == ("confirmed", "10:00", 0)
    assert confirm(client, aarav, new)["state"] == "done"


# ── Clicking ────────────────────────────────────────────────


def test_clicking_twice_moves_once(agent, db, aarav, booking):
    client = agent(ScriptedModel(move(booking), CARD))
    card = propose(client, aarav)
    assert [confirm(client, aarav, card)["state"] for _ in range(2)] == ["done", "done"]
    assert state_of(db, booking) == ("confirmed", "15:00", 1)


def test_ten_clicks_at_once_send_one_request(agent, db, aarav, booking):
    transport = Faulty(never_arrives, times=0)
    client = agent(ScriptedModel(move(booking), CARD), transport)
    card = propose(client, aarav)
    with ThreadPoolExecutor(10) as pool:
        states = list(pool.map(lambda _: confirm(client, aarav, card)["state"], range(10)))
    assert set(states) <= {"done", "executing"} and "done" in states
    assert transport.changes_sent == 1
    assert state_of(db, booking) == ("confirmed", "15:00", 1)


def test_an_expired_card_does_nothing(agent, db, aarav, booking):
    client = agent(ScriptedModel(cancel(booking), CARD))
    card = propose(client, aarav)
    db.execute("UPDATE agent.proposed_actions SET expires_at = now()")
    assert read(client, aarav, card)["state"] == "expired"
    assert confirm(client, aarav, card)["state"] == "expired"
    assert state_of(db, booking)[0] == "confirmed"


def test_a_dismissed_card_cannot_be_confirmed_later(agent, db, aarav, booking):
    client = agent(ScriptedModel(cancel(booking), CARD))
    card = propose(client, aarav)
    assert find(client.post(f"/actions/{card['id']}/dismiss", headers=aarav).json(), card)["state"] == "dismissed"
    assert confirm(client, aarav, card)["state"] == "dismissed"
    assert state_of(db, booking)[0] == "confirmed"


def test_another_customer_cannot_use_the_card(agent, db, aarav, priya, booking):
    client = agent(ScriptedModel(cancel(booking), CARD))
    card = propose(client, aarav)
    for what in ("confirm", "dismiss"):
        assert client.post(f"/actions/{card['id']}/{what}", headers=priya).status_code == 404
    assert read(client, aarav, card)["state"] == "proposed"
    assert state_of(db, booking)[0] == "confirmed"


def test_a_confirmation_while_an_answer_is_being_written_loses_neither(agent, db, aarav, booking):
    def confirm_meanwhile(_):
        confirm(client, aarav, card)
        return say("And what else?")

    client = agent(ScriptedModel(move(booking), CARD, confirm_meanwhile))
    card = propose(client, aarav)
    chat = client.post("/chat", headers=aarav, json={"message": "Hm", "conversationId": card["chat"]}).json()
    assert chat["messages"][-1]["text"] == "And what else?"
    assert find(chat, card)["state"] == "done"


# ── When the world changed in between ───────────────────────


def test_a_time_taken_before_the_click_changes_nothing(agent, db, aarav, booking):
    client = agent(ScriptedModel(move(booking), CARD))
    card = propose(client, aarav)
    world.add_booking(db, ["fan"], world.moment_of("tue1 15:00"), customer=3)
    failed = confirm(client, aarav, card)
    assert (failed["state"], failed["message"]) == (
        "failed",
        "That time slot has just been taken. Nothing was changed.",
    )
    assert state_of(db, booking) == ("confirmed", "10:00", 0)


def test_a_booking_that_changed_before_the_click_is_left_alone(agent, db, aarav, booking):
    client = agent(ScriptedModel(move(booking), CARD))
    card = propose(client, aarav)
    db.execute("UPDATE bookings SET status = 'cancelled' WHERE booking_id = %s", (booking,))
    assert confirm(client, aarav, card)["state"] == "failed"
    assert state_of(db, booking) == ("cancelled", "10:00", 0)


# ── When the answer is lost ─────────────────────────────────


@pytest.mark.parametrize("fault", [reply_lost, never_arrives, server_error])
@pytest.mark.parametrize("change", [move, cancel])
def test_no_answer_is_settled_on_the_next_read(agent, db, aarav, booking, fault, change):
    transport = Faulty(fault)
    client = agent(ScriptedModel(change(booking), CARD), transport)
    card = propose(client, aarav)
    assert confirm(client, aarav, card)["state"] == "unknown"

    age(db, 3)
    assert read(client, aarav, card)["state"] == "done"
    assert state_of(db, booking) == (("confirmed", "15:00", 1) if change is move else ("cancelled", "10:00", 0))
    # A cancellation has no key, so the API is asked first; it is sent again only if it isn't done.
    assert transport.changes_sent == (1 if change is cancel and fault is reply_lost else 2)


@pytest.mark.parametrize("already_saved", [True, False])
@pytest.mark.parametrize("change", [move, cancel])
def test_a_crash_half_way_is_settled_on_the_next_read(agent, db, aarav, booking, change, already_saved):
    """The service stopped after it wrote "executing", before or after the API did the work."""
    client = agent(ScriptedModel(change(booking), CARD), Faulty(reply_lost if already_saved else never_arrives))
    card = propose(client, aarav)
    confirm(client, aarav, card)
    db.execute("UPDATE agent.proposed_actions SET state = 'executing', result = NULL")

    assert read(client, aarav, card)["state"] == "executing"  # It might still be running
    age(db, 31)
    assert read(client, aarav, card)["state"] == "done"
    assert state_of(db, booking) == (("confirmed", "15:00", 1) if change is move else ("cancelled", "10:00", 0))


def test_ten_reads_at_once_settle_it_once(agent, db, aarav, booking):
    transport = Faulty(never_arrives)
    client = agent(ScriptedModel(move(booking), CARD), transport)
    card = propose(client, aarav)
    confirm(client, aarav, card)
    age(db, 3)
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(lambda _: read(client, aarav, card), range(10)))
    assert transport.changes_sent == 2
    assert state_of(db, booking) == ("confirmed", "15:00", 1)


def test_the_next_message_settles_it_first(agent, db, aarav, booking):
    model = ScriptedModel(move(booking), CARD, say("Yes, it did"))
    client = agent(model, Faulty(reply_lost))
    card = propose(client, aarav)
    assert confirm(client, aarav, card)["settling"]
    age(db, 3)
    client.post("/chat", headers=aarav, json={"message": "Did it work?", "conversationId": card["chat"]})
    assert "is now on" in model.seen[-1][-2]["content"]


def test_an_old_unanswered_request_is_never_sent_again(agent, db, aarav, booking):
    client = agent(ScriptedModel(cancel(booking), CARD), Faulty(never_arrives))
    card = propose(client, aarav)
    confirm(client, aarav, card)
    db.execute("UPDATE agent.proposed_actions SET expires_at = now() - interval '16 minutes'")
    age(db, 1200)
    left = read(client, aarav, card)
    assert left["state"] == "unknown" and not left["settling"]
    assert "look at My bookings" in left["message"]
    assert state_of(db, booking)[0] == "confirmed"


def test_a_busy_api_is_tried_again_and_then_reported(agent, db, aarav, booking, monkeypatch):
    monkeypatch.setattr("sevak_agent.actions.time.sleep", lambda _: None)
    client = agent(ScriptedModel(move(booking), CARD), Faulty(busy, times=2))
    assert confirm(client, aarav, propose(client, aarav))["state"] == "done"
    client = agent(ScriptedModel(cancel(booking), CARD), Faulty(busy, times=3))
    assert confirm(client, aarav, propose(client, aarav))["state"] == "failed"
    assert state_of(db, booking) == ("confirmed", "15:00", 1)


# ── New bookings and complaints ─────────────────────────────

FAN = [{"service_id": 1, "option_id": 1}]


def book(**changes):
    request = {"provider_id": 1, "items": FAN, "start": local("tue1 11:00"), "address_id": 1}
    return use(("propose_booking", request | changes))


def bookings(db) -> list[dict]:
    return db.execute(
        "SELECT booking_id, status, location_id, total_amount, special_instructions FROM bookings"
        " WHERE customer_id = 1 ORDER BY booking_id"
    ).fetchall()


def complaints(db, booking_id: int) -> list[dict]:
    return db.execute(
        "SELECT subject, description, raised_by, status FROM complaints WHERE booking_id = %s", (booking_id,)
    ).fetchall()


def test_a_booking_is_made_as_the_card_says(agent, db, aarav):
    client = agent(ScriptedModel(book(notes="Ring the bell twice"), CARD))
    card = propose(client, aarav)
    rows = {row["label"]: row["value"] for row in card["card"]["rows"]}
    assert rows["Service"] == "Fan Installation (Standard)" and rows["With"] == "Ravi Kumar"
    assert rows["When"].endswith("11:00 AM") and rows["Where"].startswith("Home: ")
    assert (rows["Notes"], rows["Price"]) == ("Ring the bell twice", "₹200.00")
    assert bookings(db) == []

    assert "It is confirmed once they accept" in confirm(client, aarav, card)["message"]
    [made] = bookings(db)
    assert (made["status"], made["location_id"], made["total_amount"]) == ("pending", 1, 200)
    assert made["special_instructions"] == "Ring the bell twice"


def test_a_coupon_shows_on_the_card(agent, db, aarav):
    clean = [{"service_id": 3, "option_id": 3}]
    model = ScriptedModel(book(provider_id=2, items=clean, start=local("wed1 09:00"), coupon="newuser25"), CARD)
    card = propose(agent(model), aarav)
    assert card["card"]["rows"][-1]["value"] == "₹1,125.00 (₹375.00 off with NEWUSER25)"


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"address_id": 3}, "isn't one of the customer's saved addresses"),
        ({"items": [{"service_id": 1}]}, "Fan Installation needs one of these options: 1 Standard"),
        ({"items": [{"service_id": 4}]}, "doesn't offer service 4"),
        ({"start": "2020-01-07T10:00"}, "is in the past"),
        ({"start": local("tue1 03:00")}, "isn't free. Free start times that day: 09:00-17:30"),
        ({"coupon": "NOSUCH"}, "coupon is invalid"),
        ({"start": "tomorrow"}, "Times look like"),
    ],
)
def test_no_card_for_a_booking_that_would_be_refused(agent, db, aarav, changes, problem):
    model = ScriptedModel(book(**changes), say("Sorry"))
    chat = agent(model).post("/chat", headers=aarav, json={"message": "Go"}).json()
    assert problem in model.last_tool_result()["error"]
    assert not any(m["actions"] for m in chat["messages"])


def test_a_price_that_changed_after_the_card_books_nothing(agent, db, aarav):
    kitchen = [{"service_id": 4}]
    client = agent(ScriptedModel(book(provider_id=2, items=kitchen, start=local("wed1 09:00")), CARD))
    card = propose(client, aarav)
    db.execute("UPDATE provider_services SET price = 900 WHERE provider_id = 2 AND service_id = 4")
    failed = confirm(client, aarav, card)
    assert (failed["state"], failed["message"]) == (
        "failed",
        "The price has changed. It is now ₹900.00. Nothing was changed.",
    )
    assert bookings(db) == []


@pytest.mark.parametrize("fault", [reply_lost, never_arrives, server_error])
def test_a_booking_whose_answer_was_lost_is_made_once(agent, db, aarav, fault):
    client = agent(ScriptedModel(book(), CARD), Faulty(fault))
    card = propose(client, aarav)
    assert confirm(client, aarav, card)["state"] == "unknown"
    age(db, 3)
    assert read(client, aarav, card)["state"] == "done"
    assert len(bookings(db)) == 1


@pytest.mark.parametrize("fault", [reply_lost, never_arrives])
def test_a_complaint_whose_answer_was_lost_is_filed_once(agent, db, aarav, fault):
    booking = world.add_booking(db, ["fan"], world.moment_of("-3d"), "completed")
    complain = use(
        ("propose_complaint", {"booking_id": booking, "subject": "Noisy fan", "description": "Since Monday"})
    )
    client = agent(ScriptedModel(complain, CARD), Faulty(fault))
    card = propose(client, aarav)
    assert [row["value"] for row in card["card"]["rows"]][-2:] == ["Noisy fan", "Since Monday"]
    assert complaints(db, booking) == []
    confirm(client, aarav, card)
    age(db, 3)
    assert "is filed" in read(client, aarav, card)["message"]
    assert complaints(db, booking) == [
        {"subject": "Noisy fan", "description": "Since Monday", "raised_by": 1, "status": "open"}
    ]


def test_another_time_for_the_same_job_replaces_the_card(agent, db, aarav):
    client = agent(ScriptedModel(book(), CARD, book(start=local("tue1 15:00")), CARD))
    old = propose(client, aarav)
    new = propose(client, aarav, old["chat"])
    assert confirm(client, aarav, old)["state"] == "dismissed"
    assert confirm(client, aarav, new)["state"] == "done"
    assert len(bookings(db)) == 1

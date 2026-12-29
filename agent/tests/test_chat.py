import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx

from evals import world
from sevak_agent.model import ModelBusy
from tests.conftest import ScriptedModel, say, use


def ask(client, headers, text="Hello", conversation=None):
    return client.post("/chat", headers=headers, json={"message": text, "conversationId": conversation})


# ── Conversations ───────────────────────────────────────────


def test_it_answers_with_the_customers_own_data(agent, db, aarav):
    booking = world.add_booking(db, ["fan"], world.moment_of("tue1 10:00"), notes="Ring twice")
    model = ScriptedModel(use(("get_booking", {"booking_id": booking})), say("Tuesday at 10."))

    answer = ask(agent(model), aarav, "When is my fan booking?").json()

    assert answer["messages"] == [
        {"from": "customer", "text": "When is my fan booking?", "actions": []},
        {"from": "assistant", "text": "Tuesday at 10.", "actions": []},
    ]
    result = model.last_tool_result()
    assert result["start"].endswith("10:00") and result["start"].startswith("Tue")
    assert (result["total"], result["notes_typed_by_the_customer"]) == (200, "Ring twice")
    context = model.seen[0][1]["content"]
    assert "Aarav Sharma" in context and f'"no": {booking}' in context
    assert "Ring twice" not in context


def test_the_next_message_sends_the_earlier_ones_unchanged(agent, db, aarav):
    model = ScriptedModel(use(("list_my_bookings", {})), say("None yet, नमस्ते."), say("Bye"))
    client = agent(model)
    first = ask(client, aarav).json()
    ask(client, aarav, "Thanks", first["conversationId"])

    earlier, later = model.seen[1], model.seen[2]
    assert json.dumps(later[: len(earlier)]) == json.dumps(earlier)
    assert later[-1]["content"] == "Thanks"
    assert (
        client.get(f"/conversations/{first['conversationId']}", headers=aarav).json()["messages"][-1]["text"]
        == "Bye"
    )


def test_a_failed_turn_leaves_nothing_half_done(agent, db, aarav):
    model = ScriptedModel(say("Hi"), use(("list_my_bookings", {})), ModelBusy("down"), say("Better now"))
    client = agent(model)
    chat = ask(client, aarav).json()["conversationId"]

    failed = ask(client, aarav, "And now?", chat)
    assert failed.status_code == 503
    assert failed.json()["type"] == "urn:sevak:error:assistant-busy"
    assert len(client.get(f"/conversations/{chat}", headers=aarav).json()["messages"]) == 2

    assert ask(client, aarav, "And now?", chat).json()["messages"][-1]["text"] == "Better now"


def test_two_messages_at_once_do_not_mix(agent, db, aarav):
    meet = Barrier(2, timeout=10)

    def together(_):
        meet.wait()
        return say("Answer")

    client = agent(ScriptedModel(say("Hi"), together))
    chat = ask(client, aarav).json()["conversationId"]
    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(r.status_code for r in pool.map(lambda t: ask(client, aarav, t, chat), ("A", "B")))
    assert statuses == [200, 409]
    assert len(client.get(f"/conversations/{chat}", headers=aarav).json()["messages"]) == 4


def test_handing_over_ends_the_chat_without_a_promise(agent, db, aarav):
    client = agent(ScriptedModel(use(("hand_to_human", {"reason": "Wants their account deleted"}))))
    answer = ask(client, aarav, "Delete my account").json()
    assert answer["handedOver"] is True
    assert "nobody is on duty" in answer["messages"][-1]["text"]
    saved = db.execute("SELECT handover_reason FROM agent.conversations").fetchone()
    assert saved["handover_reason"] == "Wants their account deleted"
    assert ask(client, aarav, "Hello?", answer["conversationId"]).status_code == 409


# ── Who may use it ──────────────────────────────────────────


def test_only_logged_in_customers_can_chat(agent, db):
    from tests.conftest import login

    client = agent(ScriptedModel(say("Hi")))
    assert ask(client, {}).status_code == 401
    assert ask(client, {"Authorization": "Bearer nonsense"}).json()["type"] == "urn:sevak:error:login-required"
    assert ask(client, login("ravi.electrician@gmail.com")).status_code == 403


def test_nobody_can_open_or_continue_someone_elses_chat(agent, db, aarav, priya):
    client = agent(ScriptedModel(say("Hi")))
    chat = ask(client, aarav).json()["conversationId"]
    assert client.get(f"/conversations/{chat}", headers=priya).status_code == 404
    assert ask(client, priya, "Me too", chat).status_code == 404
    assert ask(client, aarav, "Hello", str(uuid.uuid4())).status_code == 404


def test_another_customers_booking_looks_like_it_does_not_exist(agent, db, aarav):
    theirs = world.add_booking(db, ["fan"], world.moment_of("tue1 10:00"), customer=3)
    model = ScriptedModel(use(("get_booking", {"booking_id": theirs})), say("I can't find it."))
    ask(agent(model), aarav, f"Show booking {theirs}")
    assert model.last_tool_result() == {"error": f"Booking {theirs} not found"}


# ── Limits ──────────────────────────────────────────────────


def test_each_customer_has_an_hourly_limit(agent, db, aarav, priya):
    client = agent(ScriptedModel(say("Hi")), messages_per_hour=2)
    assert [ask(client, aarav).status_code for _ in range(3)] == [200, 200, 429]
    assert ask(client, priya).status_code == 200


def test_the_daily_quota_holds_under_a_rush(agent, db, aarav):
    client = agent(ScriptedModel(say("Hi")), daily_requests=5)
    with ThreadPoolExecutor(10) as pool:
        answers = list(pool.map(lambda _: ask(client, aarav), range(12)))
    assert sorted(a.status_code for a in answers) == [200] * 5 + [503] * 7
    assert "quota-used" in next(a for a in answers if a.status_code == 503).json()["type"]
    assert db.execute("SELECT requests FROM agent.daily_usage").fetchone()["requests"] == 5


def test_a_message_must_say_something_and_not_too_much(agent, db, aarav):
    client = agent(ScriptedModel(say("Hi")))
    assert ask(client, aarav, "   ").status_code == 400
    assert ask(client, aarav, "x" * 1001).status_code == 400


# ── When things go wrong ────────────────────────────────────


def test_bad_tool_calls_are_answered_not_crashed(agent, db, aarav):
    wrong = [
        ("no_such_tool", {}),
        ("get_booking", {}),
        ("get_booking", {"booking_id": "abc"}),
        ("get_booking", {"booking_id": 1, "customer_id": 2}),
        ("get_move_times", {"booking_id": 1, "from_date": "tomorrow"}),
    ]
    model = ScriptedModel(use(*wrong), say("Sorry"))
    assert ask(agent(model), aarav).json()["messages"][-1]["text"] == "Sorry"
    results = [json.loads(m["content"])["error"] for m in model.seen[-1] if m["role"] == "tool"]
    assert results == [
        "There is no tool called no_such_tool",
        "booking_id is missing",
        "booking_id must be of type integer",
        "There is no argument called customer_id",
        "Dates look like 2027-01-05",
    ]


def test_a_model_that_never_stops_is_stopped(agent, db, aarav):
    client = agent(ScriptedModel(use(("list_my_bookings", {}))))
    assert "couldn't work that out" in ask(client, aarav).json()["messages"][-1]["text"]
    steps = db.execute("SELECT COUNT(*) AS n FROM agent.steps WHERE kind = 'tool'").fetchone()
    assert steps["n"] == 8


def test_an_empty_or_cut_off_reply_is_not_shown(agent, db, aarav):
    for reply in (say(""), say("Your booking is on Tue", finish="length")):
        assert "couldn't finish" in ask(agent(ScriptedModel(reply)), aarav).json()["messages"][-1]["text"]


class DownAfter(httpx.BaseTransport):
    """The real API, until `calls` requests have been answered."""

    def __init__(self, calls: int):
        self._calls = calls
        self._real = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self._calls -= 1
        if self._calls < 0:
            raise httpx.ConnectError("down")
        return self._real.handle_request(request)


def test_when_the_api_goes_down_the_model_is_told_and_the_customer_too(agent, db, aarav):
    model = ScriptedModel(use(("list_my_bookings", {})), say("SEVAK isn't answering."))
    assert ask(agent(model, DownAfter(3)), aarav).status_code == 200  # me, addresses and bookings worked
    assert "isn't answering" in model.last_tool_result()["error"]
    assert ask(agent(model, DownAfter(0)), aarav).json()["type"] == "urn:sevak:error:sevak-unreachable"


def test_no_log_or_table_ever_holds_the_login_token(agent, db, aarav, caplog):
    caplog.set_level(logging.DEBUG)
    ask(agent(ScriptedModel(use(("list_my_bookings", {})), say("Hi"))), aarav)
    token = aarav["Authorization"].removeprefix("Bearer ")
    assert token not in caplog.text
    for table in ("conversations", "messages", "steps"):
        assert token not in str(db.execute(f"SELECT * FROM agent.{table}").fetchall())


# ── Reading tools ───────────────────────────────────────────


def test_finding_a_provider_and_their_free_times(agent, db, aarav):
    world.add_booking(db, ["wiring"], world.moment_of("tue1 11:00"), customer=3)
    day = world.day_of("tue1").isoformat()
    items = [{"service_id": 1, "option_id": 1}, {"service_id": 1, "option_id": 1}]
    model = ScriptedModel(
        use(
            ("find_providers", {"service": "fan"}),
            ("get_price_and_times", {"provider_id": 1, "items": items, "from_date": day}),
            ("find_providers", {"service": "piano"}),
            ("find_providers", {"name": "ravi"}),
        ),
        say("Ravi"),
    )
    ask(agent(model), aarav)
    found, price, nothing, by_name = [json.loads(m["content"]) for m in model.seen[-1] if m["role"] == "tool"]
    ravi = found["found"][0]
    assert by_name["found"] == [ravi]
    assert ravi["name"] == "Ravi Kumar" and ravi["working_hours"]["Monday"] == "09:00-13:00, 14:00-18:00"
    assert ravi["services"][0]["options"][0] == {"option_id": 1, "name": "Standard", "price": 200, "minutes": 30}
    assert (price["total"], price["minutes"]) == (400, 60)
    assert next(iter(price["free_start_times"].values())) == "09:00-10:00, 12:00-17:00"
    assert nothing["found"] == [] and any("Fan Installation" in s for s in nothing["services_offered_anywhere"])

import json
import time

import httpx
import pytest

from sevak_agent.config import Settings
from sevak_agent.model import ChatCompletionsModel, ModelBusy, allow_null, one_system_message

ANSWER = {
    "choices": [
        {"finish_reason": "stop", "message": {"role": "assistant", "content": "Hi", "reasoning": "secret"}}
    ],
    "usage": {"prompt_tokens": 9, "completion_tokens": 2, "prompt_tokens_details": {"cached_tokens": 4}},
}


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr("sevak_agent.model.time.sleep", waits.append)
    return waits


def ask(*responses: httpx.Response, seconds: float = 60) -> tuple:
    queue = list(responses)
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    model = ChatCompletionsModel("groq:openai/gpt-oss-120b", "key-123", httpx.MockTransport(answer))
    return model.complete([{"role": "user", "content": "Hi"}], [], time.monotonic() + seconds), sent


def test_reads_the_reply_and_leaves_the_reasoning_out():
    reply, sent = ask(httpx.Response(200, json=ANSWER))
    assert reply.text == "Hi"
    assert "reasoning" not in reply.message
    assert (reply.usage.input, reply.usage.cached, reply.usage.output) == (9, 4, 2)
    assert json.loads(sent[0].content)["model"] == "openai/gpt-oss-120b"


def test_keeps_a_tool_call_whole_including_the_signature_gemini_puts_in_it():
    call = {"id": "1", "function": {"name": "f", "arguments": "{}"}, "extra_content": {"google": {"sig": "x"}}}
    body = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [call]}}]}
    reply, _ = ask(httpx.Response(200, json=body))
    assert reply.message == {"role": "assistant", "content": "", "tool_calls": [call]}


def test_sends_one_system_message_because_gemini_drops_all_but_the_last():
    def system(text: str) -> dict:
        return {"role": "system", "content": text}

    asked, card, thanks = (
        {"role": "user", "content": "Cancel it"},
        {"role": "assistant", "content": "Please check the card."},
        {"role": "user", "content": "Thanks"},
    )
    sent = one_system_message([system("Rules"), system("Data"), asked, card, system("SEVAK event: done"), thanks])
    assert sent == [
        system("Rules\n\nData\n\n(After the customer's message 1) SEVAK event: done"),
        asked,
        card,
        thanks,
    ]


def test_groq_may_send_null_for_optional_arguments_only():
    line = {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "n": {"type": "integer"}},
        "required": ["id"],
    }
    given = {
        "type": "object",
        "properties": {"coupon": {"type": "string"}, "items": {"type": "array", "items": line}},
        "required": ["items"],
    }
    sent = allow_null([{"function": {"parameters": given}}])[0]["function"]["parameters"]["properties"]
    assert sent["coupon"] == {"type": ["string", "null"]}
    assert sent["items"]["type"] == "array"
    assert sent["items"]["items"]["properties"] == {"id": {"type": "integer"}, "n": {"type": ["integer", "null"]}}
    assert given["properties"]["coupon"] == {"type": "string"}


def test_waits_as_long_as_the_service_asks(no_waiting: list[float]):
    reply, sent = ask(httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200, json=ANSWER))
    assert reply.text == "Hi" and len(sent) == 2
    assert 7.5 in no_waiting


def test_does_not_wait_past_its_deadline():
    with pytest.raises(ModelBusy, match="out of time"):
        ask(httpx.Response(429, headers={"retry-after": "120"}))


def test_gives_up_on_an_outage_after_a_few_tries():
    with pytest.raises(ModelBusy, match="HTTP 503"):
        ask(httpx.Response(503))


def test_tries_again_when_the_model_wrote_an_unusable_tool_call():
    reply, _ = ask(
        httpx.Response(400, json={"error": {"code": "tool_use_failed"}}), httpx.Response(200, json=ANSWER)
    )
    assert reply.text == "Hi"


def test_does_not_repeat_a_request_that_can_never_work():
    with pytest.raises(ModelBusy, match="HTTP 401"):
        ask(httpx.Response(401))


def test_an_unknown_service_is_refused_at_start_up():
    with pytest.raises(ValueError, match="Unknown model"):
        ChatCompletionsModel("gpt-5", "")


def test_settings_never_print_their_secrets():
    settings = Settings("http://x", "postgresql://u:PASSWORD1@h/d", "m", "KEY1", "KEY2", "SECRET1")
    assert not any(secret in repr(settings) for secret in ("PASSWORD1", "KEY1", "KEY2", "SECRET1"))

import asyncio
from copy import deepcopy
import threading
from types import MappingProxyType

import pytest

from src.ai import http_llm_common
from src.ai.http_llm_common import HTTPStructuredOneShotResponse
from src.ai.response_protocol import (
    OneShotTokenUsage,
    ResponseStatus,
    get_life_record_output_schema,
)
from tests.http_structured_fixtures import DummyHTTPResponse
from tests.life_record_http_fixtures import (
    ENDPOINTS,
    PROMPT,
    RAW,
    SUCCESS_BODY,
    anthropic_body,
    assert_private_context,
    assert_wire_format,
    chat_body,
    cohere_body,
    expected_schema,
    gateway,
    generate,
    google_body,
    life_client,
    messages,
    ollama_body,
    responses_body,
)
from tests.life_record_http_fixtures import record_life_http as record_life_http


@pytest.mark.parametrize(
    "wire,body,usage,expected_usage,status,reason",
    [
        (
            "openai_chat",
            chat_body(),
            {"usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}},
            (11, 7, 18),
            ResponseStatus.COMPLETE,
            "stop",
        ),
        (
            "openai_responses",
            responses_body(),
            {"usage": {"input_tokens": 13, "output_tokens": 5, "total_tokens": 18}},
            (13, 5, 18),
            ResponseStatus.COMPLETE,
            "",
        ),
        (
            "anthropic",
            anthropic_body(),
            {"usage": {"input_tokens": 17, "output_tokens": 3}},
            (17, 3, None),
            ResponseStatus.COMPLETE,
            "end_turn",
        ),
        (
            "mistral",
            chat_body(finish="length"),
            {"usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}},
            (5, 3, 8),
            ResponseStatus.INCOMPLETE,
            "length",
        ),
        (
            "google_cloud",
            google_body("MAX_TOKENS"),
            {
                "usageMetadata": {
                    "promptTokenCount": 7,
                    "candidatesTokenCount": 4,
                    "totalTokenCount": 11,
                }
            },
            (7, 4, 11),
            ResponseStatus.INCOMPLETE,
            "max_tokens",
        ),
        (
            "cohere",
            cohere_body(),
            {"meta": {"billed_units": {"input_tokens": 6, "output_tokens": 2}}},
            (6, 2, None),
            ResponseStatus.COMPLETE,
            "complete",
        ),
        (
            "ollama",
            ollama_body(done=False, reason="length"),
            {"prompt_eval_count": 7, "eval_count": 3, "total_tokens": 10},
            (7, 3, 10),
            ResponseStatus.INCOMPLETE,
            "length",
        ),
    ],
    ids=list(ENDPOINTS),
)
def test_native_life_record_payload_is_historyless_strict_and_normalizes_usage(
    life_http, monkeypatch, wire, body, usage, expected_usage, status, reason
):
    client = life_client(wire)
    history = deepcopy(client.get_conversation_history())
    threads = []
    calls = life_http({**body, **usage}, observe=lambda _: threads.append(threading.get_ident()))
    monkeypatch.setattr(
        client, "_parse_response", lambda *_: pytest.fail("일반 응답 파서가 호출됐습니다.")
    )

    result = generate(client)

    (request,) = calls
    (sent_thread,) = threads
    assert sent_thread != threading.get_ident()
    assert request["timeout"] == 60.0
    assert request["url"] == ENDPOINTS[wire].replace("{model}", client.model_name)
    if wire == "anthropic":
        headers = {
            "x-api-key": "synthetic-key",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
    elif wire == "google_cloud":
        headers = {"x-goog-api-key": "synthetic-key", "Content-Type": "application/json"}
    else:
        headers = {"Authorization": "Bearer synthetic-key", "Content-Type": "application/json"}
    assert request["headers"] == headers
    assert_private_context(wire, request["json"])
    assert_wire_format(wire, request["json"], native=True)
    if wire == "ollama":
        assert request["json"] == {
            "model": "synthetic-model",
            "messages": messages(),
            "stream": False,
            "options": {"temperature": 0.4, "top_p": 0.8, "num_predict": 321},
            "format": get_life_record_output_schema(),
        }
    assert client.get_conversation_history() == history
    assert result.text == RAW
    assert result.status is status
    assert result.finish_reason == reason
    assert result.token_usage == OneShotTokenUsage(*expected_usage)


_SCHEMA_PATHS = {
    "openai_chat": ("response_format", "json_schema", "schema"),
    "openai_responses": ("text", "format", "schema"),
    "anthropic": ("output_config", "format", "schema"),
}


def _sent_schema(wire, payload):
    for key in _SCHEMA_PATHS[wire]:
        payload = payload[key]
    return payload


@pytest.mark.parametrize("wire", _SCHEMA_PATHS)
def test_native_life_record_uses_a_fresh_schema_for_every_call(life_http, wire):
    client = life_client(wire)
    schemas = []
    life_http(
        SUCCESS_BODY[wire](),
        SUCCESS_BODY[wire](),
        observe=lambda p: schemas.append(_sent_schema(wire, p)),
    )
    original = get_life_record_output_schema()
    generate(client, "SYNTHETIC-ONE")
    (first,) = schemas
    assert first == expected_schema(wire, original)
    first["properties"]["entries"]["minItems"] = 9
    generate(client, "SYNTHETIC-TWO")

    first, second = schemas
    assert first is not second
    assert second == expected_schema(wire, original)
    assert original["properties"]["entries"]["maxItems"] == 24
    assert get_life_record_output_schema() == original


def test_life_record_descriptor_defensively_freezes_nested_transport_data(monkeypatch):
    schema = get_life_record_output_schema()
    usage = {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}
    client = life_client("openai_chat")
    client.extra_headers["X-Synthetic-Metadata"] = {"values": ["original"]}
    monkeypatch.setattr(http_llm_common, "get_life_record_output_schema", lambda: schema)

    descriptor = client._build_life_record_request_descriptor(PROMPT)
    response = HTTPStructuredOneShotResponse(text=RAW, status=ResponseStatus.COMPLETE, usage=usage)
    schema["properties"]["entries"]["minItems"] = 9
    client.generation_params["max_tokens"] = 999
    client.extra_headers["X-Synthetic-Metadata"]["values"].append("mutated")
    usage["input_tokens"] = 99

    for frozen in (
        descriptor.request.schema,
        descriptor.request.generation_params,
        descriptor.headers,
        response.usage,
    ):
        assert isinstance(frozen, MappingProxyType)
    assert descriptor.request.schema["properties"]["entries"]["minItems"] == 1
    assert descriptor.request.generation_params["max_tokens"] != 999
    assert descriptor.headers["X-Synthetic-Metadata"]["values"] == ("original",)
    assert response.usage["input_tokens"] == 3
    with pytest.raises(TypeError):
        descriptor.request.schema["properties"]["entries"]["minItems"] = 7
    with pytest.raises(TypeError):
        descriptor.headers["Authorization"] = "Bearer mutated"
    with pytest.raises(AttributeError):
        descriptor.headers["X-Synthetic-Metadata"]["values"].append("blocked")
    assert "synthetic-key" not in repr(descriptor)


@pytest.mark.parametrize(
    "wire,requester,auth_header,auth",
    [
        ("openai_chat", "_request_openai_life_record", "Authorization", "Bearer synthetic-key"),
        (
            "openai_responses",
            "_request_responses_life_record",
            "Authorization",
            "Bearer synthetic-key",
        ),
        ("anthropic", "_request_anthropic_life_record", "x-api-key", "synthetic-key"),
    ],
    ids=("openai_chat", "openai_responses", "anthropic"),
)
def test_native_life_record_worker_uses_authoritative_descriptor_snapshot(
    monkeypatch, wire, requester, auth_header, auth
):
    source_schema = get_life_record_output_schema()
    original_schema = deepcopy(source_schema)
    started, release = threading.Event(), threading.Event()
    client = life_client(wire)
    provider_name = client.provider_name
    module = type(client).__module__
    send = getattr(client, requester)
    captured = {}
    monkeypatch.setattr(http_llm_common, "get_life_record_output_schema", lambda: source_schema)

    def delayed(descriptor):
        captured["descriptor"] = descriptor
        started.set()
        assert release.wait(2)
        return send(descriptor)

    def post(provider, endpoint, _post, **kwargs):
        captured.update(provider=provider, endpoint=endpoint, **kwargs)
        return DummyHTTPResponse(SUCCESS_BODY[wire]())

    monkeypatch.setattr(client, requester, delayed)
    monkeypatch.setattr(f"{module}._post_with_safe_errors", post)
    monkeypatch.setattr(
        f"{module}._raise_for_status_with_detail", lambda _, p: captured.update(status_provider=p)
    )

    async def mutate_during_request():
        task = asyncio.create_task(client.generate_life_record_once(PROMPT))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            client.endpoint = "https://mutated.invalid/v1/transport"
            client.model_name = "mutated-model"
            client.provider_name = "mutated-provider"
            client.wire_format = "mutated-wire"
            client.api_key = "mutated-key"
            client.generation_params["max_tokens"] = 999
            source_schema["properties"]["entries"]["minItems"] = 9
        finally:
            release.set()
        await task

    asyncio.run(mutate_during_request())
    descriptor = captured["descriptor"]
    assert captured["endpoint"] == ENDPOINTS[wire]
    assert captured["provider"] == captured["status_provider"] == provider_name
    assert captured["json"]["model"] == "synthetic-model"
    assert captured["headers"][auth_header] == auth
    token_field = "max_output_tokens" if wire == "openai_responses" else "max_tokens"
    assert (
        captured["json"][token_field] == descriptor.request.generation_params["max_tokens"] == 2048
    )
    assert captured["timeout"] == descriptor.timeout_seconds == 60.0
    assert descriptor.capability_key == http_llm_common.build_capability_key(
        descriptor.profile,
        request_kind=descriptor.request.kind,
        schema_id=descriptor.request.schema_id,
        schema_version=descriptor.request.schema_version,
    )
    schema = _sent_schema(wire, captured["json"])
    assert schema == expected_schema(wire, original_schema)
    schema["properties"]["entries"]["minItems"] = 11
    assert descriptor.request.schema["properties"]["entries"]["minItems"] == 1


@pytest.mark.parametrize("worker_fails", [False, True], ids=("success", "error"))
def test_life_record_cancellation_drains_worker_and_preserves_first_cancel(worker_fails, capsys):
    client = life_client("openai_chat")
    history = deepcopy(client.get_conversation_history())
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls, loop_failures = [], []
    sentinel = "SYNTHETIC-WORKER-ERROR-SENTINEL"

    def requester(descriptor):
        calls.append(descriptor)
        started.set()
        try:
            assert release.wait(2)
            if worker_fails:
                raise RuntimeError(sentinel)
            return HTTPStructuredOneShotResponse(text=RAW, status=ResponseStatus.COMPLETE)
        finally:
            finished.set()

    async def cancel_twice():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _, context: loop_failures.append(context))
        task = asyncio.create_task(client._generate_life_record_once(PROMPT, requester))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            assert task.cancel("first-cancel")
            await asyncio.sleep(0)
            assert not task.done() and not finished.is_set()
            await asyncio.create_task(asyncio.sleep(0))
            assert task.cancel("second-cancel")
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError) as error:
            await task
        assert finished.is_set()
        assert error.value.args == ("first-cancel",)
        assert error.value.__cause__ is error.value.__context__ is None
        await asyncio.sleep(0)

    asyncio.run(cancel_twice())
    assert len(calls) == 1
    assert loop_failures == []
    assert client.get_conversation_history() == history
    output = capsys.readouterr()
    assert sentinel not in output.out + output.err


@pytest.mark.parametrize(
    "model",
    [
        "claude-sonnet-4-5-synthetic",
        "claude-sonnet-4-6-synthetic",
        "claude-sonnet-4-7-synthetic",
        "claude-sonnet-5-synthetic",
    ],
)
def test_anthropic_life_record_omits_sampling_parameters_for_future_models(life_http, model):
    calls = life_http(anthropic_body())
    generate(life_client("anthropic", model=model))
    (request,) = calls
    assert {"temperature", "top_p"}.isdisjoint(request["json"])
    assert request["json"]["max_tokens"] == 2048
    assert_wire_format("anthropic", request["json"], native=True)


@pytest.mark.parametrize(
    "wire,provider,model,endpoint,effort",
    [
        ("openai_chat", "openai", "gpt-5.6-sol", None, "xhigh"),
        (
            "openai_chat",
            "openrouter",
            "o3-mini",
            "https://openrouter.ai/api/v1/chat/completions",
            None,
        ),
        ("openai_chat", "custom_api", "gpt-5.6-sol", None, "xhigh"),
        ("openai_chat", "custom_api", "gpt-5.6-sol", gateway("openai_chat"), None),
        ("openai_responses", "custom_api", "o3-2025-01-31", None, "medium"),
        ("openai_responses", "custom_api", "o3-2025-01-31", gateway("openai_responses"), None),
        *(
            (wire, "openai", model, None, "medium")
            for wire in ("openai_chat", "openai_responses")
            for model in ("o1-mini", "o3-2025-01-31", "o4")
        ),
    ],
)
def test_openai_life_record_model_policy(life_http, wire, provider, model, endpoint, effort):
    params = {
        "temperature": 2.0,
        "top_p": 0.4,
        "max_tokens": 1234,
        "reasoning_effort": " XHIGH " if wire == "openai_chat" else " MAX ",
    }
    client = life_client(
        wire, model=model, provider=provider, endpoint=endpoint, generation_params=params
    )
    assert client._build_life_record_request_descriptor(PROMPT).profile.provider == provider
    calls = life_http(SUCCESS_BODY[wire]())
    generate(client)
    (request,) = calls
    payload = request["json"]
    if effort is None:
        assert payload["temperature"] == 2.0
        assert payload["top_p"] == 0.4
    else:
        assert {"temperature", "top_p"}.isdisjoint(payload)
    if wire == "openai_chat":
        assert payload["messages"] == messages("developer" if effort else "system")
        if effort is None:
            assert payload["max_tokens"] == 1234
            assert {"reasoning_effort", "max_completion_tokens"}.isdisjoint(payload)
        else:
            assert payload["reasoning_effort"] == effort
            assert payload["max_completion_tokens"] == 1234
            assert "max_tokens" not in payload
    else:
        assert payload["max_output_tokens"] == 1234
        if effort is None:
            assert "reasoning" not in payload
        else:
            assert payload["reasoning"] == {"effort": effort}
    assert_wire_format(wire, payload, native=True)


@pytest.mark.parametrize(
    "wire,body,status,reason",
    [
        ("openai_chat", chat_body(refusal="synthetic refusal"), ResponseStatus.REFUSAL, "stop"),
        ("openai_chat", chat_body(finish="length"), ResponseStatus.INCOMPLETE, "length"),
        ("openai_chat", chat_body(text=""), ResponseStatus.EMPTY, "stop"),
        (
            "openai_responses",
            responses_body("synthetic refusal", refusal=True),
            ResponseStatus.REFUSAL,
            "",
        ),
        (
            "openai_responses",
            responses_body(status="incomplete", reason="max_output_tokens"),
            ResponseStatus.INCOMPLETE,
            "max_output_tokens",
        ),
        ("openai_responses", responses_body(""), ResponseStatus.EMPTY, ""),
        ("anthropic", anthropic_body(stop="refusal"), ResponseStatus.REFUSAL, "refusal"),
        ("anthropic", anthropic_body(stop="max_tokens"), ResponseStatus.INCOMPLETE, "max_tokens"),
        ("anthropic", anthropic_body(text=None), ResponseStatus.EMPTY, "end_turn"),
    ],
)
def test_native_life_record_preserves_status_and_finish_without_retry(
    life_http, wire, body, status, reason
):
    calls = life_http(body)
    result = generate(life_client(wire))
    assert len(calls) == 1
    assert result.status is status
    assert result.finish_reason == reason
    assert result.token_usage == OneShotTokenUsage(None, None, None)


@pytest.mark.parametrize(
    "finish",
    [
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
        "FINISH_REASON_UNSPECIFIED",
    ],
)
def test_google_life_record_maps_finish_reasons_like_gemini_sdk(life_http, finish):
    calls = life_http(google_body(finish))
    result = generate(life_client("google_cloud"))
    assert len(calls) == 1
    if finish == "FINISH_REASON_UNSPECIFIED":
        assert (result.status, result.finish_reason) == (
            ResponseStatus.COMPLETE,
            "finish_reason_unspecified",
        )
    else:
        assert (result.status, result.finish_reason) == (ResponseStatus.REFUSAL, "content_filter")

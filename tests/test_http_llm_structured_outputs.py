"""HTTP 어댑터에 실제로 전송된 요청과 구조화 응답의 처리 결과를 검증한다."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
import requests

from src.ai.http_llm_clients import AnthropicClient, OllamaClient
from src.ai.http_llm_common import _mood_policy_callbacks
from src.ai.llm_provider import LLMProviderConfig, create_llm_client
from src.ai.response_envelope import (
    RESPONSE_ENVELOPE_SCHEMA_NAME,
    RESPONSE_ENVELOPE_V1_SCHEMA,
    RESPONSE_REPAIR_SCHEMA_NAME,
    get_response_repair_schema,
)
from src.ai.response_protocol import LLMRequestKind, ProviderRefusalError
from tests.http_provider_fixtures import HTTP_WIRES, final_request, make_http_client
from tests.http_structured_fixtures import (
    DummyHTTPResponse,
    capture_http_posts,
    legacy_final_reply,
    structured_settings,
)
from tests.structured_mood_fixtures import (
    CALLBACK_CASES,
    INVALID_CONTEXTS,
    MOOD_CONTEXT,
    MOOD_SETTINGS,
    FaultyCallbackMoodManager,
    PreviewingMoodManager,
    UntouchedMoodManager,
    break_manager_attribute,
    mood_analysis,
)
from tests.structured_response_fixtures import repair_json, valid_envelope_json


USER = "합성 격자의 칸을 세어 주세요."
REPLY = "합성 격자는 네 칸입니다."
THOUGHT = "합성 격자를 확인했습니다."
JSON_INSTRUCTION = "Return the final response as a valid JSON object."
OPENAI_CHAT = "https://api.openai.com/v1/chat/completions"
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
DEEPSEEK = "https://api.deepseek.com/chat/completions"
DEEPSEEK_BETA = "https://api.deepseek.com/beta/chat/completions"
CUSTOM = "https://gateway.example.invalid/v1/chat/completions"
OLLAMA = "http://127.0.0.1:11434/api/chat"


def _responses_body(carrier, *, status="completed", item_status=None):
    return {
        "id": "resp_synthetic",
        "status": status,
        "output": [
            {
                "id": "msg_synthetic",
                "type": "message",
                "role": "assistant",
                "status": item_status or status,
                "content": [{"type": "output_text", "text": carrier, "annotations": []}],
            }
        ],
    }


def _chat_body(carrier, *, finish_reason="stop"):
    return {
        "id": "chatcmpl_synthetic",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": carrier},
            }
        ],
    }


def _tool_body(arguments, *, name=f"emit_{RESPONSE_ENVELOPE_SCHEMA_NAME}", content=None):
    body = _chat_body(content, finish_reason="tool_calls")
    body["choices"][0]["message"]["tool_calls"] = [
        {
            "id": "call_synthetic",
            "type": "function",
            "function": {"name": name, "arguments": arguments},
        }
    ]
    return body


def _anthropic_body(carrier, *, stop_reason="end_turn"):
    return {"content": [{"type": "text", "text": carrier}], "stop_reason": stop_reason}


def _ollama_body(carrier, *, done=True, done_reason="stop"):
    body = {"message": {"content": carrier}, "done_reason": done_reason}
    if done is not None:
        body["done"] = done
    return body


# 경로별 기본값은 실제 공급자 선택에 쓰는 입력이다. 기대하는 요청 형식은 각 테스트가 지정한다.
_ROUTES = {
    "responses": ("openai_responses", _responses_body, {"model_name": "gpt-4o-mini"}),
    "chat": ("openai_chat", _chat_body, {}),
    "router": ("openai_chat", _chat_body, {"provider_name": "openrouter", "endpoint": OPENROUTER}),
    "deepseek": ("openai_chat", _chat_body, {"provider_name": "deepseek", "endpoint": DEEPSEEK}),
    "beta": ("openai_chat", _tool_body, {"provider_name": "custom_api", "endpoint": DEEPSEEK_BETA}),
    "anthropic": ("anthropic", _anthropic_body, {}),
    "ollama": ("ollama", _ollama_body, {"api_key": "", "endpoint": OLLAMA}),
}


def _client(route, **overrides):
    wire, _, defaults = _ROUTES[route]
    return make_http_client(wire, structured=True, **(defaults | overrides))


@pytest.fixture
def exchange(monkeypatch):
    """문자열은 해당 경로의 정상 응답에 넣고, 특수 종료나 오류는 지정한 그대로 전송한다."""

    def prepare(route, *outcomes, **overrides):
        _, wrap, _ = _ROUTES[route]
        calls = capture_http_posts(
            monkeypatch, *(wrap(value) if isinstance(value, str) else value for value in outcomes)
        )
        return _client(route, **overrides), calls

    return prepare


def _system_content(payload):
    return next(item["content"] for item in payload["messages"] if item["role"] == "system")


def _assert_wire(
    payload, mode, name=RESPONSE_ENVELOPE_SCHEMA_NAME, schema=RESPONSE_ENVELOPE_V1_SCHEMA
):
    """기본 답변과 필드 복구 요청의 스키마 및 경로별 전송 제약을 같은 기준으로 확인한다."""
    named_schema = {"name": name, "strict": True, "schema": schema}
    if mode == "responses":
        assert payload["text"]["format"] == {"type": "json_schema", **named_schema}
    elif mode in ("router", "chat"):
        assert payload["response_format"] == {"type": "json_schema", "json_schema": named_schema}
        if mode == "router":
            assert payload["provider"] == {"require_parameters": True}
        else:
            assert "provider" not in payload
        assert "tools" not in payload and "tool_choice" not in payload
        assert JSON_INSTRUCTION not in _system_content(payload)
    elif mode == "deepseek":
        assert payload["response_format"] == {"type": "json_object"}
        assert "tools" not in payload and "tool_choice" not in payload
        assert _system_content(payload).count(JSON_INSTRUCTION) == 1
    elif mode == "beta":
        function = payload["tools"][0]["function"]
        assert function["name"] == f"emit_{name}"
        assert function["strict"] is True
        assert function["parameters"] == schema
        assert payload["tool_choice"] == {"type": "function", "function": {"name": f"emit_{name}"}}
        assert "response_format" not in payload
        assert JSON_INSTRUCTION not in _system_content(payload)
    elif mode == "anthropic":
        assert payload["output_config"]["format"] == {"type": "json_schema", "schema": schema}
    else:
        assert mode == "ollama"
        assert payload["format"] == schema


@pytest.mark.parametrize(
    "route", ["responses", "router", "deepseek", "beta", "anthropic", "ollama"]
)
def test_final_reply_uses_native_wire_contract(exchange, route):
    carrier = valid_envelope_json(reply=REPLY)
    # 엄격한 도구 호출에서는 같은 응답의 content에 다른 정상 JSON이 있어도 arguments를 읽어야 한다.
    outcome = (
        _tool_body(carrier, content=valid_envelope_json(reply="선택하면 안 되는 합성 답변"))
        if route == "beta"
        else carrier
    )
    client, calls = exchange(route, outcome)

    assert client.send_message(USER)[0] == REPLY
    (call,) = calls
    _assert_wire(call["json"], route)
    if route == "ollama":
        assert call["headers"] == {"Content-Type": "application/json"}


@pytest.mark.parametrize(
    ("provider", "endpoint", "mode"),
    [
        ("openai", OPENAI_CHAT, "chat"),
        ("custom_api", OPENAI_CHAT, "chat"),
        ("deepseek", "https://api.deepseek.com/v1/chat/completions", "deepseek"),
        ("custom_api", OPENROUTER, "router"),
        ("custom_api", "https://OPENROUTER.ai/api/v1/chat/completions", "router"),
        ("custom_api", "https://API.DEEPSEEK.com/chat/completions", "deepseek"),
        ("custom_api", "https://API.DEEPSEEK.com/beta/chat/completions", "beta"),
        ("custom_api", "http://localhost:8765/v1/chat/completions", "chat"),
        ("custom_api", OPENROUTER + "/extra", "chat"),
        ("custom_api", OPENROUTER + "?route=synthetic", "chat"),
        ("custom_api", DEEPSEEK + "/extra", "chat"),
        ("custom_api", DEEPSEEK_BETA + "?mode=synthetic", "chat"),
    ],
)
def test_compatible_endpoint_selects_expected_wire_contract(exchange, provider, endpoint, mode):
    carrier = valid_envelope_json(reply=REPLY)
    response = _tool_body(carrier) if mode == "beta" else _chat_body(carrier)
    client, calls = exchange("chat", response, provider_name=provider, endpoint=endpoint)

    assert client.send_message(USER)[0] == REPLY
    (call,) = calls
    _assert_wire(call["json"], mode)


@pytest.mark.parametrize(
    "route", ["responses", "router", "deepseek", "beta", "anthropic", "ollama"]
)
def test_repair_uses_only_requested_fields_and_keeps_wire_contract(exchange, route):
    repair = repair_json(thought=THOUGHT)
    if route == "beta":
        repair = _tool_body(repair, name=f"emit_{RESPONSE_REPAIR_SCHEMA_NAME}")
    client, calls = exchange(
        route,
        valid_envelope_json(reply=REPLY),
        repair,
        settings=structured_settings(enable_ene_thoughts=True),
    )

    result = client.send_message(USER)

    assert result[0] == REPLY and result[6] == THOUGHT
    primary, repair_call = calls
    _assert_wire(primary["json"], route)
    _assert_wire(
        repair_call["json"],
        route,
        RESPONSE_REPAIR_SCHEMA_NAME,
        get_response_repair_schema(("thought",)),
    )


def test_deepseek_json_object_instruction_copies_system_message(monkeypatch):
    client = _client("deepseek")
    source = [{"role": "system", "content": "합성 고정 지침"}, {"role": "user", "content": USER}]
    original = deepcopy(source)
    monkeypatch.setattr(client, "_messages_for_openai", lambda *_args, **_kwargs: source)

    def post(_url, *, json, **_kwargs):
        # 참조 동일성은 요청 기록용 복사본을 만들기 전에 검증한다.
        messages = json["messages"]
        assert messages is not source and messages[0] is not source[0]
        assert messages[0]["content"].count(JSON_INSTRUCTION) == 1
        return DummyHTTPResponse(_chat_body(valid_envelope_json(reply=REPLY)))

    monkeypatch.setattr(requests, "post", post)
    assert client.send_message(USER)[0] == REPLY
    assert source == original


@pytest.mark.parametrize("route", ["router", "deepseek", "beta"])
def test_openai_compatible_one_shot_has_no_native_response_contract(exchange, route):
    client, calls = exchange(route, _chat_body(REPLY))

    assert client._request_one_shot_raw(USER, request_kind=LLMRequestKind.SUMMARY) == REPLY
    (call,) = calls
    assert {"response_format", "tools", "tool_choice", "provider"}.isdisjoint(call["json"])
    assert JSON_INSTRUCTION not in _system_content(call["json"])


@pytest.mark.parametrize("route", ["anthropic", "ollama"])
def test_direct_and_one_shot_remain_plain_text(exchange, route):
    direct = "합성 원문"
    incomplete = (
        _anthropic_body(direct, stop_reason="refusal")
        if route == "anthropic"
        else _ollama_body(direct, done=False, done_reason="length")
    )
    client, calls = exchange(route, incomplete, REPLY)

    assert final_request(client, route, USER) == direct
    assert client._request_one_shot_raw(USER, request_kind=LLMRequestKind.SUMMARY) == REPLY
    plain_field = "output_config" if route == "anthropic" else "format"
    assert len(calls) == 2
    assert all(plain_field not in call["json"] for call in calls)


@pytest.mark.parametrize(
    ("route", "client_type", "endpoint", "api_key"),
    [
        ("anthropic", AnthropicClient, "https://api.anthropic.com/v1/messages", "synthetic-key"),
        ("ollama", OllamaClient, OLLAMA, ""),
    ],
)
def test_custom_exact_endpoint_reuses_native_adapter_wire(
    monkeypatch, route, client_type, endpoint, api_key
):
    body = _ROUTES[route][1](valid_envelope_json(reply=REPLY))
    calls = capture_http_posts(monkeypatch, body)
    client = create_llm_client(
        LLMProviderConfig(provider="custom_api", api_key=api_key, model_name=""),
        settings=structured_settings(
            custom_api_format=route,
            custom_api_url=endpoint,
            custom_api_request_model="synthetic-model",
        ),
    )

    assert type(client) is client_type
    assert (client.provider_name, client.wire_format, client.endpoint) == (
        "custom_api",
        route,
        endpoint,
    )
    assert client.send_message(USER)[0] == REPLY
    (call,) = calls
    _assert_wire(call["json"], route)


def test_remote_ollama_sends_schema_on_first_request(exchange):
    client, calls = exchange(
        "ollama", valid_envelope_json(reply=REPLY), endpoint="https://ollama.com/api/chat"
    )

    assert client.send_message(USER)[0] == REPLY
    (call,) = calls
    _assert_wire(call["json"], "ollama")
    assert client.get_last_response_delivery_metadata().response_mode == "json_schema"


def _length_response(route, *, carrier=None, omit_done=False):
    if route == "responses":
        body = _responses_body('{"reply":', item_status="incomplete")
        body["output"][0]["incomplete_details"] = {"reason": "max_output_tokens"}
        return body
    if route == "deepseek":
        return _chat_body('{"reply":', finish_reason="length")
    if carrier is None:
        carrier = valid_envelope_json(reply="잘린 응답으로 표시하면 안 되는 합성 문장")
    if route == "anthropic":
        return _anthropic_body(carrier, stop_reason="max_tokens")
    assert route == "ollama"
    return _ollama_body(carrier, done=None if omit_done else True, done_reason="length")


def _wire_budget(route, payload):
    if route == "ollama":
        return payload["options"].get("num_predict")
    return payload.get("max_output_tokens" if route == "responses" else "max_tokens")


# 예산 0에서 Anthropic은 2048을 명시하고 다른 세 경로는 제한을 생략한다.
_BUDGET_CASES = (
    [
        (route, 0, 2048 if route == "anthropic" else None, 1536, False)
        for route in ("responses", "deepseek", "anthropic", "ollama")
    ]
    + [
        (route, initial, initial, retry, False)
        for route in ("responses", "deepseek", "anthropic", "ollama")
        for initial, retry in [(2048, 2048), (256, 768)]
    ]
    + [
        ("responses", 1024, 1024, 1536, False),
        ("deepseek", 1024, 1024, 1536, False),
        ("ollama", 1024, 1024, 1536, True),
    ]
)


@pytest.mark.parametrize(("route", "initial", "primary", "retry", "omit_done"), _BUDGET_CASES)
def test_length_retry_expands_wire_budget_without_mutating_snapshot(
    exchange, monkeypatch, route, initial, primary, retry, omit_done
):
    client, calls = exchange(
        route,
        _length_response(route, omit_done=omit_done),
        valid_envelope_json(reply=REPLY),
        generation_params={"max_tokens": initial},
    )
    monkeypatch.setattr(client, "_response_output_token_cap", lambda: 1536)
    original = dict(client.generation_params)
    wire = _ROUTES[route][0]
    endpoint = DEEPSEEK if route == "deepseek" else client.endpoint
    method = HTTP_WIRES[wire][1]
    request = getattr(client, method)
    snapshots = []

    def record(*args, request_descriptor, **kwargs):
        snapshot = request_descriptor.context.generation_params
        assert snapshot == original
        snapshots.append(snapshot)
        return request(*args, request_descriptor=request_descriptor, **kwargs)

    monkeypatch.setattr(client, method, record)
    assert client.send_message(USER)[0] == REPLY
    assert [_wire_budget(route, call["json"]) for call in calls] == [primary, retry]
    assert [call["url"] for call in calls] == [endpoint, endpoint]
    for call in calls:
        _assert_wire(call["json"], route)
    assert snapshots == [original, original]
    assert client.generation_params == original


@pytest.mark.parametrize(
    ("route", "model", "expected"),
    [
        ("responses", "gpt-4o", 16384),
        ("responses", "gpt-4o-mini", 16384),
        ("responses", "gpt-4o-realtime-preview", 8192),
        ("responses", "synthetic-unknown-model", 8192),
        ("deepseek", "synthetic-model", 8192),
        ("deepseek", "deepseek-v4-synthetic", 8192),
    ],
)
def test_output_token_cap_uses_exact_known_models(route, model, expected):
    assert _client(route, model_name=model)._response_output_token_cap() == expected


_REJECTED_CARRIER = valid_envelope_json(reply="완료로 오인하면 안 되는 합성 답변")


@pytest.mark.parametrize(
    ("route", "response"),
    [
        pytest.param(
            "responses", _responses_body(_REJECTED_CARRIER, item_status="failed"), id="failed-item"
        ),
        pytest.param("deepseek", _chat_body("not-json"), id="malformed-json"),
        pytest.param(
            "deepseek", _chat_body(_REJECTED_CARRIER, finish_reason="error"), id="chat-error"
        ),
        pytest.param(
            "deepseek",
            _chat_body(_REJECTED_CARRIER, finish_reason="insufficient_system_resource"),
            id="insufficient-system-resource",
        ),
        pytest.param(
            "anthropic",
            _anthropic_body(_REJECTED_CARRIER, stop_reason="synthetic_unknown_stop"),
            id="unknown-stop",
        ),
        pytest.param(
            "ollama", _ollama_body(_REJECTED_CARRIER, done=False, done_reason=None), id="unfinished"
        ),
        pytest.param(
            "ollama",
            _ollama_body(_REJECTED_CARRIER, done_reason="synthetic_unknown_reason"),
            id="unknown-done",
        ),
        pytest.param(
            "ollama",
            _ollama_body(_REJECTED_CARRIER, done=None, done_reason="synthetic_unknown_reason"),
            id="missing-done-unknown-reason",
        ),
    ],
)
def test_non_length_failure_regenerates_on_same_route_and_budget(exchange, route, response):
    client, calls = exchange(
        route, response, valid_envelope_json(reply=REPLY), generation_params={"max_tokens": 1024}
    )
    endpoint = DEEPSEEK if route == "deepseek" else client.endpoint

    assert client.send_message(USER)[0] == REPLY
    assert [_wire_budget(route, call["json"]) for call in calls] == [1024, 1024]
    for call in calls:
        assert call["url"] == endpoint
        _assert_wire(call["json"], route)


@pytest.mark.parametrize(
    ("route", "response"),
    [
        (
            "anthropic",
            _anthropic_body(valid_envelope_json(reply=REPLY), stop_reason="stop_sequence"),
        ),
        ("ollama", {"message": {"content": valid_envelope_json(reply=REPLY)}}),
    ],
)
def test_complete_stop_or_missing_done_metadata_needs_no_regeneration(exchange, route, response):
    client, calls = exchange(route, response)

    assert client.send_message(USER)[0] == REPLY
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("route", "repair"),
    [
        (
            "anthropic",
            _anthropic_body(repair_json(thought=THOUGHT), stop_reason="synthetic_unknown_stop"),
        ),
        (
            "ollama",
            _ollama_body(repair_json(thought=THOUGHT), done_reason="synthetic_unknown_reason"),
        ),
    ],
)
def test_incomplete_repair_is_not_merged(exchange, route, repair):
    client, calls = exchange(
        route,
        valid_envelope_json(reply=REPLY),
        repair,
        settings=structured_settings(enable_ene_thoughts=True),
    )

    result = client.send_message(USER)
    assert result[0] == REPLY and result[6] == ""
    assert len(calls) == 2


def test_openai_responses_prefers_output_item_carrier_over_compatibility_field(exchange):
    body = _responses_body(valid_envelope_json(reply=REPLY))
    body["output_text"] = valid_envelope_json(reply="잘못 선택된 합성 호환 필드")
    client, _ = exchange("responses", body)

    assert client.send_message(USER)[0] == REPLY


@pytest.mark.parametrize(
    "invalid",
    [
        pytest.param(
            _tool_body(_REJECTED_CARRIER, name="emit_wrong_schema", content=_REJECTED_CARRIER),
            id="wrong-name",
        ),
        pytest.param(_tool_body("", content=_REJECTED_CARRIER), id="empty-arguments"),
        pytest.param(_chat_body(_REJECTED_CARRIER, finish_reason="tool_calls"), id="missing-tool"),
    ],
)
def test_deepseek_invalid_tool_call_does_not_fallback_to_content(exchange, invalid):
    client, calls = exchange("beta", invalid, valid_envelope_json(reply=REPLY))

    assert client.send_message(USER)[0] == REPLY
    assert len(calls) == 2
    for call in calls:
        _assert_wire(call["json"], "beta")


def _responses_refusal():
    body = _responses_body("")
    body["output"][0]["content"] = [{"type": "refusal", "refusal": "합성 거절"}]
    return body


def _responses_content_filter():
    body = _responses_body('{"reply":"합성 차단 조각"}', status="incomplete")
    body["incomplete_details"] = {"reason": "content_filter"}
    return body


def _chat_refusal():
    body = _chat_body(_REJECTED_CARRIER)
    body["choices"][0]["message"]["refusal"] = "합성 거절"
    return body


@pytest.mark.parametrize(
    ("route", "refusal"),
    [
        pytest.param("responses", _responses_refusal(), id="responses-refusal"),
        pytest.param("responses", _responses_content_filter(), id="responses-filter"),
        pytest.param("router", _chat_refusal(), id="chat-refusal"),
        pytest.param(
            "router",
            _chat_body('{"reply":"합성 차단 조각"}', finish_reason="content_filter"),
            id="chat-filter",
        ),
        pytest.param(
            "anthropic",
            _anthropic_body(_REJECTED_CARRIER, stop_reason="refusal"),
            id="anthropic-refusal",
        ),
    ],
)
def test_refusal_ends_turn_without_history_or_capability_downgrade(exchange, route, refusal):
    client, calls = exchange(route, refusal, valid_envelope_json(reply=REPLY))
    with pytest.raises(ProviderRefusalError):
        client.send_message("합성 거절 요청")

    _assert_next_turn_native(route, client, calls)


def _assert_next_turn_native(route, client, calls):
    assert client.get_conversation_history() == []
    assert client.send_message(USER)[0] == REPLY
    assert len(calls) == 2
    for call in calls:
        _assert_wire(call["json"], route)


@pytest.mark.parametrize("route", ["responses", "router"])
@pytest.mark.parametrize("status", ["timeout", 429, 503])
def test_transient_failure_keeps_native_capability(exchange, route, status):
    if status == "timeout":
        failure = requests.Timeout("synthetic timeout")
        error = requests.Timeout
    else:
        failure = DummyHTTPResponse({"error": {"message": "합성 일시 오류"}}, status_code=status)
        error = requests.HTTPError
    client, calls = exchange(route, failure, valid_envelope_json(reply=REPLY))

    with pytest.raises(error) as caught:
        client.send_message("합성 전송 오류 요청")
    if status == "timeout":
        assert "category=network_error" in str(caught.value)
        assert "synthetic timeout" not in str(caught.value)
    _assert_next_turn_native(route, client, calls)


@pytest.mark.parametrize(
    ("route", "provider", "endpoint", "parameter", "wire_key"),
    [
        ("responses", "openai", "https://api.openai.com/v1/responses", "text.format", "text"),
        ("router", "openrouter", OPENROUTER, "response_format", "response_format"),
        ("chat", "custom_api", CUSTOM, "response_format", "response_format"),
    ],
)
def test_explicit_unsupported_downgrades_and_isolates_model_key(
    exchange, route, provider, endpoint, parameter, wire_key
):
    unsupported = DummyHTTPResponse(
        {"error": {"message": f"Unknown parameter: {parameter}"}}, status_code=400
    )
    cached = "캐시를 사용한 합성 답변"
    client, calls = exchange(
        route,
        unsupported,
        legacy_final_reply(REPLY),
        legacy_final_reply(cached),
        valid_envelope_json(reply="다른 합성 모델의 답변"),
        provider_name=provider,
        endpoint=endpoint,
        model_name="synthetic-model-a",
    )
    assert client.send_message(USER)[0] == REPLY
    assert client.send_message("두 번째 합성 입력")[0] == cached
    client.model_name = "synthetic-model-b"
    assert client.send_message("모델 변경 후 합성 입력")[0] == "다른 합성 모델의 답변"

    assert [wire_key in call["json"] for call in calls] == [True, False, False, True]
    is_router = provider == "openrouter"
    assert ["provider" in call["json"] for call in calls] == [is_router, False, False, is_router]


@pytest.mark.parametrize("context", INVALID_CONTEXTS)
def test_http_malformed_mood_context_uses_peek_only(context):
    client = SimpleNamespace(mood_manager=PreviewingMoodManager())
    snapshot, preview = _mood_policy_callbacks(client, enabled=True, mood_event_context=context)
    assert snapshot is not None and preview is None


def _mood_turn(exchange, manager, analysis):
    client, _ = exchange(
        "responses",
        valid_envelope_json(mood_analysis=analysis),
        settings=structured_settings(**MOOD_SETTINGS),
        mood_manager=manager,
    )
    return client


@pytest.mark.parametrize(
    ("analysis", "expected"),
    [
        pytest.param(mood_analysis(stance="distance"), mood_analysis(), id="none-stance"),
        pytest.param({"risk_class": "none"}, None, id="malformed-analysis"),
    ],
)
def test_http_keeps_first_reply_and_only_corrects_mood_metadata(exchange, analysis, expected):
    manager = PreviewingMoodManager()
    client, calls = exchange(
        "responses",
        valid_envelope_json(reply=REPLY, mood_analysis=analysis),
        valid_envelope_json(mood_analysis=mood_analysis()),
        settings=structured_settings(**MOOD_SETTINGS),
        mood_manager=manager,
    )

    result = client.send_message(USER, mood_event_context=MOOD_CONTEXT)

    assert len(calls) == 1
    assert result[0] == REPLY and result[10] == expected
    assert client.get_conversation_history() == [
        {"role": "user", "content": USER},
        {"role": "assistant", "content": REPLY},
    ]
    assert manager.preview_calls == (
        [(MOOD_CONTEXT["event_id"], analysis, MOOD_CONTEXT["occurred_at_utc"])] if expected else []
    )


def test_http_disabled_mood_analysis_does_not_touch_manager(exchange):
    client, _ = exchange("responses", valid_envelope_json(), mood_manager=UntouchedMoodManager())
    assert client.send_message(USER)[10] is None


def test_http_preview_failure_falls_back_to_one_peek(exchange):
    manager = PreviewingMoodManager(fail_preview=True, peek_rupture=True)
    client = _mood_turn(exchange, manager, mood_analysis(stance="boundary"))
    result = client.send_message(USER, mood_event_context=MOOD_CONTEXT)

    assert result[10]["proposed_stance"] == "boundary"
    assert (len(manager.preview_calls), manager.peek_calls) == (1, 1)


@pytest.mark.parametrize(
    ("fail_peek", "fail_preview", "invalid_context", "stance", "expected_calls"), CALLBACK_CASES
)
def test_http_callback_setup_failures_are_independent_and_neutral(
    exchange, fail_peek, fail_preview, invalid_context, stance, expected_calls
):
    manager = FaultyCallbackMoodManager(fail_peek=fail_peek, fail_preview=fail_preview)
    client = _mood_turn(exchange, manager, mood_analysis(stance=stance))
    context = {"event_id": MOOD_CONTEXT["event_id"]} if invalid_context else MOOD_CONTEXT
    result = client.send_message(USER, mood_event_context=context)

    assert result[10]["proposed_stance"] == stance
    assert (manager.peek_calls, manager.preview_calls) == expected_calls


def test_http_manager_attribute_failure_uses_neutral_policy(exchange, monkeypatch):
    client = _mood_turn(exchange, None, mood_analysis())
    break_manager_attribute(monkeypatch, client)
    assert client.send_message(USER)[10]["proposed_stance"] == "cooperative"


def test_openai_urgent_retry_keeps_expanded_wire_budget(exchange, monkeypatch):
    client, calls = exchange(
        "responses",
        _length_response("responses"),
        valid_envelope_json(mood_analysis=mood_analysis(risk="urgent", stance="distance")),
        valid_envelope_json(mood_analysis=mood_analysis(risk="urgent")),
        settings=structured_settings(**MOOD_SETTINGS),
        generation_params={"max_tokens": 256},
    )
    monkeypatch.setattr(client, "_response_output_token_cap", lambda: 1536)

    client.send_message(USER)

    assert [_wire_budget("responses", call["json"]) for call in calls] == [256, 768, 768]
    original, retry = (call["json"] for call in calls[1:])
    assert original["input"] == retry["input"]
    assert retry["instructions"].startswith(original["instructions"])
    appendix = retry["instructions"].removeprefix(original["instructions"])
    assert "mood_stance_safety_not_allowed" in appendix and USER not in appendix


@pytest.mark.parametrize(
    ("route", "analysis", "expected"),
    [
        ("anthropic", mood_analysis(stance="distance"), mood_analysis()),
        ("ollama", {"risk_class": "none"}, None),
    ],
)
def test_first_complete_reply_after_length_retry_only_corrects_metadata(
    exchange, monkeypatch, route, analysis, expected
):
    client, calls = exchange(
        route,
        _length_response(route, carrier='{"reply":'),
        valid_envelope_json(reply=REPLY, mood_analysis=analysis),
        settings=structured_settings(**MOOD_SETTINGS),
        generation_params={"max_tokens": 256},
    )
    monkeypatch.setattr(client, "_response_output_token_cap", lambda: 1536)

    result = client.send_message(USER)
    assert [_wire_budget(route, call["json"]) for call in calls] == [256, 768]
    assert result[0] == REPLY and result[10] == expected


@pytest.mark.parametrize("phase", ["repair", "regenerate", "policy_regenerate"])
def test_http_retries_never_repeat_tool_round(monkeypatch, phase):
    settings = structured_settings(web_search_enabled=True, web_search_api_keys={"tavily": "synthetic"},
                                   enable_ene_thoughts=phase == "repair", **(MOOD_SETTINGS if phase == "policy_regenerate" else {}))
    client = _client("router", settings=settings)
    if phase == "repair":
        first, last = valid_envelope_json(reply=REPLY), repair_json(thought=THOUGHT)
    elif phase == "regenerate":
        first, last = "{", valid_envelope_json(reply=REPLY)
    else:
        first = valid_envelope_json(reply=REPLY, mood_analysis=mood_analysis(risk="urgent", stance="distance"))
        last = valid_envelope_json(reply=REPLY, mood_analysis=mood_analysis(risk="urgent"))
    posts = capture_http_posts(monkeypatch, _tool_body('{"query":"synthetic grid"}', name="web_search"),
                               {"results": [{"title": "Grid reference", "url": "https://example.invalid/grid"}]},
                               _chat_body(first), _chat_body(last))
    assert REPLY in client.send_message(USER)[0]
    primary, search, final, retry = posts
    assert search["url"] == "https://api.tavily.com/search" and "tools" in primary["json"]
    assert all("tools" not in post["json"] for post in (final, retry))
    assert "[WEB_SEARCH_RESULTS]" in str(final["json"]["messages"][-1])
    assert ("[WEB_SEARCH_RESULTS]" in str(retry["json"]["messages"][-1])) is (phase != "repair")
    assert "[WEB_SEARCH_" not in str(client.get_conversation_history())


def test_ollama_web_search_decision_omits_persona_and_uses_zero_temperature(monkeypatch):
    client = make_http_client("ollama", generation_params={"temperature": 0.75})
    body = {"message": {"content": '{"need_search": false}'}}
    posts = capture_http_posts(monkeypatch, body, body)
    client._create_web_search_decision_provider()(USER)
    client._request_one_shot_raw(USER, request_kind=LLMRequestKind.DECISION)
    decision, ordinary = [post["json"] for post in posts]
    assert decision["options"]["temperature"] == 0
    assert ordinary["options"]["temperature"] == 0.75
    assert len(decision["messages"][0]["content"]) < len(ordinary["messages"][0]["content"])


@pytest.mark.parametrize("revoke_at", ["fallback_decision", "cached_decision", "cached_after_search", "searching"])
def test_screen_search_respects_revocation_and_keeps_usage(monkeypatch, revoke_at):
    import asyncio
    from src.core.screen_frame import SCREEN_UNAVAILABLE_HINT, ScreenFrame

    client = _client("chat", settings=structured_settings(web_search_enabled=True, web_search_api_keys={"tavily": "synthetic"}))
    monkeypatch.setattr(client, "_allows_screen_input", lambda **kw: True)
    frame, posts = ScreenFrame(b"synthetic-frame", lambda: True), []
    billed = {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}
    refusal = DummyHTTPResponse({"error": {"message": "tools cannot be used with response_format"}, "usage": billed}, status_code=400)
    initial = revoke_at == "fallback_decision"
    if revoke_at.startswith("cached"):
        warm = capture_http_posts(monkeypatch, refusal, _chat_body('{"should_search":false}'), _chat_body(valid_envelope_json(reply=REPLY)))
        assert client.send_message(USER)[0] == REPLY and len(warm) == 3
    if revoke_at == "cached_after_search":
        request = client._request_screen

        def expire_before_final(descriptor, screen):
            frame.close()
            return request(descriptor, screen)

        monkeypatch.setattr(client, "_request_screen", expire_before_final)

    def post(url, **kwargs):
        posts.append((url, deepcopy(kwargs["json"])))
        if len(posts) == 1 and initial:
            return refusal
        if url == "https://api.tavily.com/search":
            return DummyHTTPResponse({"results": [{"title": "Synthetic metadata", "url": "https://example.invalid/geometry"}]})
        if len(posts) == 1 + initial:
            if revoke_at.endswith("decision"):
                frame.close()
            data = (_tool_body('{"query":"synthetic metadata"}', name="web_search") if revoke_at == "searching"
                    else _chat_body('{"should_search":true,"query":"synthetic metadata","reason":"current"}'))
            usage = {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
        else:
            data = _chat_body(valid_envelope_json(reply=REPLY))
            usage = {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}
        return DummyHTTPResponse({**data, "usage": usage})

    def progress(stage):
        if stage == "searching" and revoke_at == "searching":
            frame.close()

    monkeypatch.setattr(requests, "post", post)
    assert asyncio.run(client.send_screen_question(USER, frame, progress_callback=progress))[0] == REPLY
    urls = [url for url, _ in posts]
    assert urls.count(client.endpoint) == 2 + initial
    assert urls.count("https://api.tavily.com/search") == int(revoke_at == "cached_after_search")
    final = str(posts[-1][1]["messages"])
    assert SCREEN_UNAVAILABLE_HINT in final
    assert not any(value in final for value in ("[WEB_SEARCH_", "synthetic metadata", "data:image/", "tool_call_id"))
    assert client.get_last_token_usage() == {
        "input_tokens": 8 + initial, "output_tokens": 9 + 2 * initial, "total_tokens": 17 + 3 * initial,
    }

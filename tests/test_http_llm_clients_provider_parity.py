import asyncio
from copy import deepcopy
import inspect
import json
from types import SimpleNamespace
from typing import get_type_hints
from unittest.mock import AsyncMock, Mock

import pytest
import requests

from src.ai.llm_provider import (
    LLMClientProtocol,
    LLMProviderConfig,
    create_llm_client,
    get_supported_llm_providers,
)
from src.ai.response_protocol import (
    LLMRequestKind,
    OneShotGenerationResult,
    ResponseMode,
)
from tests.gemini_structured_fixtures import FakeResponse, FakeSdkClient
from tests.http_provider_fixtures import HTTP_WIRES, final_request, make_http_client
from tests.http_structured_fixtures import (
    DummyHTTPResponse, capture_http_posts, explicit_unsupported_error, install_client_request_sequence,
    legacy_final_reply, native_final_reply, structured_settings,
)
from tests.privacy_assertions import assert_private, console_output


RAW_OUTPUT = """
[analysis]
user_emotion=calm
user_intent=greeting
confidence=0.8
[/analysis]
[약속:2026-04-06T21:10:00+09:00|쉬는 시간|user|10분만 쉬고 다시 할게]
좋은 저녁이에요. [smile]
こんばんは。
""".strip()

ANALYSIS_APPENDIX_MARKERS = (
    "[Internal Analysis Output Rules]",
    "[내부 분석 출력 규칙]",
)

SUMMARY_OUTPUT = """
[SUMMARY]
요약 대상 대화만 정리했다.

[MASTER_INFO]
- none

[ENE_INFO]
- none

[MEMORY_META]
memory_type: general
importance_reason: test
confidence: 0.9
entity_names: none

[TOPIC_MEMORY]
- keyword: Project Lambda
  subject: summary handoff
  text: Project Lambda summary handoff is ready.
  retrieval_terms: summary, handoff
""".strip()


# 입력 장치 회귀 테스트에서도 이 팩터리로 같은 구조화 응답 설정을 사용한다.
def _build_task10_openai_chat_client():
    return make_http_client("openai_chat", structured=True)


def _build_task10_openai_responses_client():
    return make_http_client("openai_responses", structured=True)


def _build_task10_mistral_client():
    return make_http_client("mistral", structured=True)


def _build_task10_google_client():
    return make_http_client("google_cloud", structured=True)


def _build_task10_cohere_client():
    return make_http_client("cohere", structured=True)


def _build_task10_anthropic_client():
    return make_http_client("anthropic", structured=True)


def _build_task10_ollama_client():
    return make_http_client("ollama", structured=True)


_CUSTOM_WIRES = {
    "openai_compatible": ("openai_chat", "https://api.openai.com/v1/chat/completions"),
    "openai_response_api": ("openai_responses", "https://api.openai.com/v1/responses"),
    "anthropic": ("anthropic", "https://api.anthropic.com/v1/messages"),
    "mistral": ("mistral", "https://api.mistral.ai/v1/chat/completions"),
    "google_cloud": ("google_cloud", "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"),
    "cohere": ("cohere", "https://api.cohere.com/v1/chat"),
    "ollama": ("ollama", "http://127.0.0.1:11434/api/chat"),
}
_DEFAULT_WIRES = {
    "openai": "openai_responses", "openrouter": "openai_chat", "deepseek": "openai_chat",
    "anthropic": "anthropic", "ollama": "ollama", "custom_api": "openai_chat",
}
_DEFAULT_ENDPOINT = "https://synthetic.invalid/v1/generate"
_LIFE_RESULT = '{"entries":[],"ending_state":{}}'
_LIFE_PROMPT = "SYNTHETIC-RUNTIME-LIFE-PROMPT"
_LIFE_SYSTEM = "SYNTHETIC-RUNTIME-LIFE-SYSTEM"
_HISTORY_SENTINEL = "SYNTHETIC-OLD-HISTORY-MUST-NOT-BE-SENT"
_PRIVATE_USER = "비공개 사용자 메시지"


def _history(question, answer):
    return [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]


def _response_body(wire, text, *, finished=True):
    if wire in {"openai_chat", "mistral"}:
        stop = {"finish_reason": "stop"} if finished else {}
        return {"choices": [{"message": {"content": text}, **stop}]}
    if wire == "google_cloud":
        stop = {"finishReason": "STOP"} if finished else {}
        return {"candidates": [{"content": {"parts": [{"text": text}]}, **stop}]}
    body, stop = {
        "openai_responses": ({"output_text": text}, {"status": "completed"}),
        "anthropic": ({"content": [{"type": "text", "text": text}]}, {"stop_reason": "end_turn"}),
        "cohere": ({"text": text}, {"finish_reason": "COMPLETE"}),
        "ollama": ({"message": {"content": text}}, {"done": True, "done_reason": "stop"}),
    }[wire]
    return body | stop if finished else body


def _post_replies(monkeypatch, wire, *replies, finished=True):
    return capture_http_posts(monkeypatch, *(
        _response_body(wire, reply, finished=finished) if isinstance(reply, str) else reply
        for reply in replies
    ))


def _assert_life_payload_uses_selected_wire(payload, wire):
    if wire in {"openai_chat", "mistral", "ollama"}:
        assert payload["messages"][0] == {"role": "system", "content": _LIFE_SYSTEM}
        assert payload["messages"][-1] == {"role": "user", "content": _LIFE_PROMPT}
        if wire == "mistral":
            assert payload["response_format"]["type"] == "json_schema"
        if wire == "ollama":
            assert payload["format"]["type"] == "object"
    elif wire == "openai_responses":
        assert payload["instructions"] == _LIFE_SYSTEM
        assert payload["input"] == [{"role": "user", "content": [{"type": "input_text", "text": _LIFE_PROMPT}]}]
    elif wire == "anthropic":
        assert payload["system"] == _LIFE_SYSTEM
        assert payload["messages"] == [{"role": "user", "content": [{"type": "text", "text": _LIFE_PROMPT}]}]
    elif wire == "google_cloud":
        assert payload["systemInstruction"] == {"parts": [{"text": _LIFE_SYSTEM}]}
        assert payload["contents"] == [{"role": "user", "parts": [{"text": _LIFE_PROMPT}]}]
    else:
        assert wire == "cohere"
        assert payload["preamble"] == _LIFE_SYSTEM
        assert payload["message"] == _LIFE_PROMPT
        assert payload["chat_history"] == []


def _runtime_client(provider, custom_format=None, endpoint=_DEFAULT_ENDPOINT, **settings):
    if provider == "custom_api":
        settings.update(custom_api_format=custom_format or "openai_compatible",
                        custom_api_url=endpoint, custom_api_request_model="synthetic-model")
    config = LLMProviderConfig(provider=provider, api_key="synthetic-key", model_name="synthetic-model")
    return create_llm_client(config, settings=settings)


@pytest.mark.parametrize(("provider", "custom_format", "wire", "endpoint"), [
    *(pytest.param(provider, None, wire, _DEFAULT_ENDPOINT, id=provider) for provider, wire in _DEFAULT_WIRES.items()),
    *(pytest.param("custom_api", fmt, wire, url, id=f"custom-{fmt}") for fmt, (wire, url) in _CUSTOM_WIRES.items()),
])
def test_runtime_http_life_record_uses_selected_wire_without_history(monkeypatch, provider, custom_format, wire, endpoint):
    monkeypatch.setattr("src.ai.http_llm_common.build_life_record_system_instruction", lambda _settings: _LIFE_SYSTEM)
    calls = _post_replies(monkeypatch, wire, _LIFE_RESULT)
    client = _runtime_client(provider, custom_format, endpoint)
    before = [{"role": "user", "content": _HISTORY_SENTINEL}]
    client._history = deepcopy(before)

    result = asyncio.run(client.generate_life_record_once(_LIFE_PROMPT))

    assert isinstance(result, OneShotGenerationResult)
    assert result.text == _LIFE_RESULT
    assert client.wire_format == wire
    call, = calls
    _assert_life_payload_uses_selected_wire(call["json"], wire)
    assert _HISTORY_SENTINEL not in json.dumps(call["json"], ensure_ascii=False)
    assert client._history == before
    if custom_format == "ollama":
        assert client.provider_name == "custom_api"


def test_runtime_gemini_life_record_uses_sdk_without_history(monkeypatch):
    sdk = FakeSdkClient(chat_responses=[])
    sent = []

    def capture(**kwargs):
        sent.append(deepcopy(kwargs))
        return FakeResponse(_LIFE_RESULT)

    generate = AsyncMock(side_effect=capture)
    sdk.aio = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    monkeypatch.setattr("src.ai.llm_client.genai.Client", lambda **_kwargs: sdk)
    monkeypatch.setattr("src.ai.llm_client.build_life_record_system_instruction", lambda _settings: _LIFE_SYSTEM)
    http = capture_http_posts(monkeypatch)
    client = _runtime_client("gemini")
    client.chat = client._create_chat_session(history=[{"role": "user", "parts": [{"text": _HISTORY_SENTINEL}]}])
    before = deepcopy(client.chat.get_history(curated=True))

    result = asyncio.run(client.generate_life_record_once(_LIFE_PROMPT))

    assert isinstance(result, OneShotGenerationResult)
    assert result.text == _LIFE_RESULT
    assert http == []
    generate.assert_awaited_once()
    request, = sent
    assert request["contents"] == _LIFE_PROMPT
    assert _HISTORY_SENTINEL not in json.dumps(request, ensure_ascii=False)
    assert client.chat.get_history(curated=True) == before


def _assert_life_method(client):
    assert inspect.iscoroutinefunction(client.generate_life_record_once)
    assert get_type_hints(client.generate_life_record_once)["return"] is OneShotGenerationResult


@pytest.mark.parametrize(("provider", "custom_format"), [
    *(pytest.param(provider, None, id=provider) for provider in get_supported_llm_providers()),
    *(pytest.param("custom_api", fmt, id=f"custom-{fmt}") for fmt in _CUSTOM_WIRES),
])
def test_every_runtime_selectable_client_satisfies_life_record_protocol(provider, custom_format):
    client = _runtime_client(
        provider, custom_format, custom_api_format=custom_format or "openai_compatible",
        custom_api_url=_DEFAULT_ENDPOINT, custom_api_request_model="synthetic-model",
    )
    assert isinstance(client, LLMClientProtocol)
    _assert_life_method(client)


@pytest.mark.parametrize("wire", ["openai_chat", "openai_responses", "anthropic"])
def test_native_http_clients_expose_async_life_record_generation(wire):
    _assert_life_method(make_http_client(wire))


@pytest.fixture(params=("mistral", "google_cloud", "cohere"))
def custom_schema_chat(request):
    return _runtime_client("custom_api", request.param, "https://gateway.example.invalid/v1/chat", **structured_settings())


def _chat_formats(wire, calls):
    formats = []
    for call in calls:
        payload = call["json"]
        if wire != "google_cloud":
            formats.append(payload.get("response_format"))
        elif "generation_config" in payload:
            assert "generationConfig" not in payload
            assert {"responseMimeType", "responseJsonSchema"}.isdisjoint(payload["generation_config"])
            formats.append(None)
        else:
            config = payload["generationConfig"]
            formats.append((config["responseMimeType"], config["responseJsonSchema"]))
    return formats


def test_custom_chat_sends_native_final_and_repair_schema(monkeypatch, custom_schema_chat):
    from src.ai.response_envelope import (
        RESPONSE_ENVELOPE_SCHEMA_NAME,
        RESPONSE_REPAIR_SCHEMA_NAME,
        get_response_envelope_v1_schema,
        get_response_repair_schema,
    )
    client = custom_schema_chat
    client.settings["enable_ene_thoughts"] = True
    calls = _post_replies(
        monkeypatch, client.wire_format,
        native_final_reply("합성 도형은 둘입니다."),
        '{"thought":"도형 수를 확인했다."}',
    )

    reply = client.send_message("가상의 도형을 세어 줘.")

    assert (reply[0], reply[6]) == ("합성 도형은 둘입니다.", "도형 수를 확인했다.")
    expected = [
        (RESPONSE_ENVELOPE_SCHEMA_NAME, get_response_envelope_v1_schema()),
        (RESPONSE_REPAIR_SCHEMA_NAME, get_response_repair_schema(("thought",))),
    ]
    formats = _chat_formats(client.wire_format, calls)
    if client.wire_format == "mistral":
        assert formats == [
            {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": schema},
            }
            for name, schema in expected
        ]
    elif client.wire_format == "google_cloud":
        assert formats == [
            ("application/json", schema) for _, schema in expected
        ]
    else:
        assert formats == [{"type": "json_object", "schema": schema} for _, schema in expected]


def test_custom_chat_retries_only_for_truncation(monkeypatch, custom_schema_chat):
    from src.ai.response_protocol import ProviderRefusalError

    client = custom_schema_chat
    wire = client.wire_format
    client.generation_params["max_tokens"] = 256
    cut = _response_body(wire, native_final_reply("잘린 합성 결과"))
    final = _response_body(wire, native_final_reply("완료된 합성 결과"))
    if wire == "mistral":
        cut["choices"][0]["finish_reason"] = "length"
        refusal = {"choices": [{"message": {"content": None, "refusal": "거절"}}]}
    elif wire == "google_cloud":
        cut["candidates"][0]["finishReason"] = "MAX_TOKENS"
        parts = final["candidates"][0]["content"]["parts"]
        raw = parts[0]["text"]
        parts[:] = [{"thought": True, "text": "합성 중간 메모"}, {"text": raw[:5]}, {"text": raw[5:]}]
        refusal = {"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}
    else:
        cut["finish_reason"] = "MAX_TOKENS"
        refusal = {"text": None, "finish_reason": "ERROR_TOXIC"}
    calls = _post_replies(monkeypatch, wire, cut, final, refusal)
    assert client.send_message("합성 도형 계산")[0] == "완료된 합성 결과"
    before = client.get_conversation_history()
    with pytest.raises(ProviderRefusalError):
        client.send_message("합성 거절 확인")
    assert client.get_conversation_history() == before and len(calls) == 3
    payloads = [call["json"] for call in calls[:2]]
    limits = [p["generationConfig"]["maxOutputTokens"] if wire == "google_cloud" else p["max_tokens"] for p in payloads]
    assert limits[1] > limits[0]


def test_mistral_null_content_is_empty_in_legacy_helper(monkeypatch):
    client = make_http_client("mistral")
    _post_replies(monkeypatch, "mistral", _response_body("mistral", None))
    assert final_request(client, "mistral", "합성 색상") == ""


def test_custom_chat_forced_legacy_omits_schema(monkeypatch, custom_schema_chat):
    client = custom_schema_chat
    client.settings["structured_response_mode"] = "legacy"
    calls = _post_replies(
        monkeypatch, client.wire_format, legacy_final_reply("원형입니다."),
    )

    assert client.send_message("가상 도형의 모양을 알려 줘.")[0] == "원형입니다."
    assert _chat_formats(client.wire_format, calls) == [None]


def test_mistral_on_openrouter_sends_only_mistral_schema_options(monkeypatch):
    client = _runtime_client("custom_api", "mistral", "https://openrouter.ai/api/v1/chat/completions", **structured_settings())
    calls = _post_replies(monkeypatch, "mistral", native_final_reply("도형 표식입니다."))

    assert client.send_message("가상 표식을 읽어 줘.")[0] == "도형 표식입니다."
    payload = calls[0]["json"]
    assert len(calls) == 1
    assert payload["response_format"]["type"] == "json_schema"
    assert "provider" not in payload


def test_custom_chat_explicit_unsupported_retries_and_caches_legacy(monkeypatch, custom_schema_chat):
    client = custom_schema_chat
    unsupported_message = (
        """Unknown name "responseJsonSchema" at 'generationConfig': Cannot find field."""
        if client.wire_format == "google_cloud" else "Unknown parameter: response_format"
    )
    unsupported = DummyHTTPResponse({"error": {"message": unsupported_message}}, status_code=400)
    calls = _post_replies(
        monkeypatch, client.wire_format, unsupported,
        legacy_final_reply("사각형입니다."), legacy_final_reply("삼각형입니다."),
    )

    assert client.send_message("첫 번째 가상 도형은 어떤 모양이야?")[0] == "사각형입니다."
    assert client.send_message("두 번째 가상 도형은 어떤 모양이야?")[0] == "삼각형입니다."
    formats = _chat_formats(client.wire_format, calls)
    assert formats[0] is not None
    assert formats[1:] == [None, None]


def test_old_ollama_rejecting_format_object_caches_the_legacy_wire(monkeypatch):
    client = make_http_client("ollama", structured=True)
    refusal = DummyHTTPResponse({"error": "json: cannot unmarshal object into Go struct field ChatRequest.format of type string"}, status_code=400)
    calls = _post_replies(monkeypatch, "ollama", refusal, legacy_final_reply("가"), legacy_final_reply("나"))
    assert [client.send_message(q)[0] for q in ("합성 첫 도형", "합성 다음 도형")] == ["가", "나"]
    assert ["format" in c["json"] for c in calls] == [True, False, False]


_LEGACY_WIRES = ("openai_chat", "google_cloud", "cohere", "anthropic", "ollama")


@pytest.mark.parametrize("wire", _LEGACY_WIRES)
def test_provider_requests_include_analysis_appendix(monkeypatch, wire):
    calls = _post_replies(monkeypatch, wire, "응답", finished=False)
    final_request(make_http_client(wire), wire, "테스트")
    payload = calls[0]["json"]
    if wire in {"openai_chat", "ollama"}:
        prompt = payload["messages"][0]["content"]
    elif wire == "google_cloud":
        prompt = payload["systemInstruction"]["parts"][0]["text"]
    else:
        prompt = payload["system" if wire == "anthropic" else "preamble"]
    assert any(marker in prompt for marker in ANALYSIS_APPENDIX_MARKERS)


@pytest.mark.parametrize("wire", HTTP_WIRES)
@pytest.mark.parametrize("kind", [LLMRequestKind.FINAL_REPLY, LLMRequestKind.SUMMARY])
def test_request_transmits_only_its_context_and_records_private_fingerprint(monkeypatch, wire, kind):
    final = kind is LLMRequestKind.FINAL_REPLY
    history = _history("비공개 이전 질문", "비공개 이전 답변") if final else _history("오래된 히스토리", "오래된 답변")
    client = make_http_client(wire)
    client._history = deepcopy(history)
    calls = _post_replies(monkeypatch, wire, "응답", finished=False)
    if final:
        final_request(client, wire, _PRIVATE_USER)
    else:
        assert client._request_one_shot_raw("요약 프롬프트", request_kind=kind) == "응답"

    call, = calls
    payload = call["json"]
    fingerprint = client.get_last_request_context_fingerprint()
    assert fingerprint["provider_format"] == (wire if final else f"{wire}_one_shot")
    assert fingerprint["history_turns"] == (2 if final else 0)
    assert fingerprint["request_kind"] == kind.value
    assert fingerprint["response_mode"] == ResponseMode.LEGACY_TAGS.value
    assert fingerprint["schema_version"] == "1"
    assert client.get_conversation_history() == history
    if final:
        assert all(fingerprint[key] for key in ("system_prompt_sha256", "user_content_sha256", "history_sha256"))
        assert_private(str(fingerprint), ("비공개", "사용자 메시지", "이전 질문"))
        assert history[0]["content"] in str(payload)
        assert _PRIVATE_USER in str(payload)
    else:
        fields = {"openai_responses": "input", "google_cloud": "contents"}
        content = payload if wire == "cohere" else payload[fields.get(wire, "messages")]
        assert "요약 프롬프트" in str(content)
        assert_private(str(payload), (turn["content"] for turn in history))


def test_request_context_deep_copies_nested_history_before_fingerprinting():
    client = make_http_client("openai_chat")
    image_turn = {
        "role": "user",
        "content": [
            {"type": "text", "text": "이전 이미지"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
        ],
    }
    client._history = [image_turn]

    context = client._build_request_context(
        "다음 질문",
        provider_format="test",
        request_kind=LLMRequestKind.FINAL_REPLY,
    )
    before = context.fingerprint()

    image_turn["content"][0]["text"] = "변경된 히스토리"
    image_turn["content"][1]["image_url"]["url"] = "data:image/png;base64,REVG"

    after = context.fingerprint()
    assert context.history[0]["content"][0]["text"] == "이전 이미지"
    assert context.history[0]["content"][1]["image_url"]["url"] == "data:image/png;base64,QUJD"
    assert after == before


def test_request_context_fingerprint_records_kind_mode_and_schema_version():
    client = make_http_client("openai_chat")

    context = client._build_request_context(
        "합성 요청",
        provider_format="openai_responses",
        request_kind=LLMRequestKind.FINAL_REPLY,
        response_mode=ResponseMode.JSON_SCHEMA,
    )

    fingerprint = context.fingerprint()
    assert fingerprint["request_kind"] == "final_reply"
    assert fingerprint["response_mode"] == "json_schema"
    assert fingerprint["schema_version"] == "1"


def test_http_web_search_decision_uses_decision_request_kind(monkeypatch):
    client = make_http_client("openai_chat")
    generate = Mock(return_value='{"should_search": false, "query": "", "reason": "synthetic context"}')
    monkeypatch.setattr(client, "_request_one_shot_raw", generate)
    decision = client._create_web_search_decision_provider()("합성 최신 정보 질문")
    assert decision.should_search is False
    assert generate.call_args.kwargs["request_kind"] is LLMRequestKind.DECISION
    generate.assert_called_once()


def test_http_one_shot_methods_use_explicit_kinds(monkeypatch):
    client = make_http_client("openai_chat")
    generate = Mock(return_value="합성 일회성 응답")
    monkeypatch.setattr(client, "_request_one_shot_raw", generate)
    monkeypatch.setattr(client, "_build_memory_context", AsyncMock(return_value="합성 메모리 컨텍스트"))
    for method, kind, include_sub_prompt in (
        ("generate_markdown_document", LLMRequestKind.MARKDOWN, False),
        ("generate_diary_completion_reply", LLMRequestKind.PLAIN_TEXT, True),
        ("generate_note_command_plan", LLMRequestKind.DECISION, False),
        ("generate_note_execution_report", LLMRequestKind.PLAIN_TEXT, True),
    ):
        generate.reset_mock()
        asyncio.run(getattr(client, method)("합성 요청"))
        generate.assert_called_once()
        assert generate.call_args.kwargs == {"request_kind": kind, "include_sub_prompt": include_sub_prompt}


def test_include_sub_prompt_true_does_not_make_one_shot_a_final_reply(monkeypatch):
    client = make_http_client("openai_chat")
    calls = _post_replies(monkeypatch, "openai_chat", "합성 완료 안내", finished=False)
    assert client._request_one_shot_raw(
        "합성 완료 컨텍스트", request_kind=LLMRequestKind.PLAIN_TEXT, include_sub_prompt=True,
    ) == "합성 완료 안내"
    system = calls[0]["json"]["messages"][0]["content"]
    assert client.get_last_request_context_fingerprint()["request_kind"] == "plain_text"
    assert_private(system, (*ANALYSIS_APPENDIX_MARKERS, "[최종 응답 형식]", "[Final Response Format]"))


@pytest.mark.parametrize("enabled", [True, False, None], ids=["opt-in", "off", "unset"])
def test_debug_context_parity_logs_only_opted_in_fingerprints(monkeypatch, capsys, enabled):
    settings = {} if enabled is None else {"debug_llm_context_parity": enabled}
    client = make_http_client("google_cloud", settings=SimpleNamespace(get=settings.get))
    calls = _post_replies(monkeypatch, "google_cloud", "응답", finished=False)
    client._history = _history("비공개 이전 질문", "비공개 이전 답변")
    encoded = "aW1hZ2UtYnl0ZXM="
    client._request_google(_PRIVATE_USER, images_data=[{"dataUrl": f"data:image/png;base64,{encoded}"}])

    fingerprint = client.get_last_request_context_fingerprint()
    assert fingerprint["attachment_count"] == 1
    log = console_output(capsys)
    assert_private(log, ("비공개", "사용자 메시지", "이전 질문", encoded.rstrip("="), "image-bytes"))
    for field in ("request context fingerprint", fingerprint["attachments_sha256"]):
        assert (field in log) is bool(enabled)
    assert calls[0]["json"]["contents"][-1]["parts"][-1]["inlineData"]["data"] == encoded


@pytest.mark.parametrize("wire", _LEGACY_WIRES)
def test_provider_send_message_keeps_visible_legacy_output_in_history(monkeypatch, wire):
    client = make_http_client(wire, settings={"structured_response_mode": "legacy"})
    monkeypatch.setattr(client, HTTP_WIRES[wire][1], lambda *_args, **_kwargs: RAW_OUTPUT)
    payload = client.send_message("테스트")
    text, emotion, tts, events, analysis, promises, thought, *rest = payload
    assert len(rest) == 4
    assert (text, emotion, tts, events, thought) == ("좋은 저녁이에요.", "smile", "こんばんは。", [], "")
    assert analysis["user_intent"] == "greeting"
    assert promises == [{
        "trigger_at": "2026-04-06T21:10:00+09:00", "title": "쉬는 시간",
        "source": "user", "source_excerpt": "10분만 쉬고 다시 할게",
    }]
    assert client.get_conversation_history()[-1] == {"role": "assistant", "content": text}


@pytest.mark.parametrize("wire", (*_LEGACY_WIRES, "openai_responses"))
def test_provider_send_message_returns_fallback_when_response_is_empty(monkeypatch, wire):
    client = make_http_client(wire)
    monkeypatch.setattr(client, HTTP_WIRES[wire][1], lambda *_args, **_kwargs: "   ")
    payload = client.send_message("테스트")
    fallback = "음... 무슨 일이 있었나봐요."
    assert len(payload) == 11
    assert tuple(payload[:7]) == (fallback, "confused", None, [], {}, [], "")
    assert client.get_conversation_history()[-1] == {"role": "assistant", "content": fallback}


_SUMMARY_TURN = [("user", "요약 대상 대화", "2026-05-25 10:00")]


@pytest.mark.parametrize("wire", HTTP_WIRES)
def test_provider_summarizes_only_supplied_turns(monkeypatch, wire):
    client = make_http_client(wire)
    history = _history("오래된 히스토리", "오래된 답변")
    client._history = deepcopy(history)
    generate = Mock(return_value=SUMMARY_OUTPUT)
    monkeypatch.setattr(client, "_request_one_shot_raw", generate)
    monkeypatch.setattr(client, HTTP_WIRES[wire][1], Mock(side_effect=AssertionError("일회성 요청에 대화 이력이 포함됐습니다.")))

    summary, _, _, memory_meta, topics = asyncio.run(client.summarize_conversation(_SUMMARY_TURN))
    assert summary == "요약 대상 대화만 정리했다."
    assert memory_meta["memory_type"] == "general"
    assert [topic.keyword for topic in topics] == ["Project Lambda"]
    prompt = generate.call_args.args[0]
    assert_private(prompt, (history[0]["content"], history[1]["content"]), contains=("요약 대상 대화",))
    assert client.get_conversation_history() == history
    assert generate.call_args.kwargs == {"request_kind": LLMRequestKind.SUMMARY, "include_sub_prompt": False}


@pytest.mark.parametrize("wire", HTTP_WIRES)
def test_provider_summarize_conversation_accepts_loaded_topic_memory_context(monkeypatch, wire):
    client = make_http_client(wire)
    generate = Mock(return_value=SUMMARY_OUTPUT)
    monkeypatch.setattr(client, "_request_one_shot_raw", generate)
    topic = ("- keyword: Project Lambda\n  subject: rollout status\n  type: status_flow\n"
             "  state: active\n  text: Rollout is in progress.")
    asyncio.run(client.summarize_conversation(
        [("user", "Project Lambda finished rollout.", "2026-05-25 10:00")], loaded_topic_memory_context=topic,
    ))
    prompt = generate.call_args.args[0]
    for marker in ("[LOADED_TOPIC_MEMORY]", "Project Lambda", "비교용 기존 주제 기억"):
        assert marker in prompt
    assert generate.call_args.kwargs == {"request_kind": LLMRequestKind.SUMMARY, "include_sub_prompt": False}


def test_provider_summarize_conversation_empty_response_returns_topic_hints_fallback(monkeypatch):
    client = make_http_client("openai_chat")
    monkeypatch.setattr(client, "_request_one_shot_raw", Mock(return_value="   "))
    summary, user_facts, ene_facts, meta, topics = asyncio.run(client.summarize_conversation(_SUMMARY_TURN))
    assert summary and meta["importance_reason"] == "empty_llm_response"
    assert user_facts == ene_facts == topics == []


def test_raw_summary_retry_keeps_request_kind_and_returns_complete_sections(monkeypatch):
    client = make_http_client("openai_chat")
    generate = Mock(side_effect=["[SUMMARY]\n부분 합성 요약", SUMMARY_OUTPUT])
    monkeypatch.setattr(client, "_request_one_shot_raw", generate)
    assert client._request_summary_text("합성 요약 입력") == SUMMARY_OUTPUT
    assert [call.kwargs for call in generate.call_args_list] == [
        {"request_kind": LLMRequestKind.SUMMARY, "include_sub_prompt": False},
        {"request_kind": LLMRequestKind.SUMMARY, "include_sub_prompt": False},
    ]


def test_summary_retry_keeps_request_kind_and_restores_budget(monkeypatch):
    client = make_http_client("openai_chat")
    client.generation_params["max_tokens"] = 2048
    budgets = []
    outputs = iter(["[SUMMARY]\n부분 합성 요약", SUMMARY_OUTPUT])

    def generate(_prompt, *, request_kind, include_sub_prompt=True):
        assert request_kind is LLMRequestKind.SUMMARY
        assert include_sub_prompt is False
        budgets.append(client.generation_params["max_tokens"])
        return next(outputs)

    monkeypatch.setattr(client, "_request_one_shot_raw", generate)
    summary, _, _, _, topics = asyncio.run(client.summarize_conversation(_SUMMARY_TURN))
    assert summary == "요약 대상 대화만 정리했다."
    assert [topic.keyword for topic in topics] == ["Project Lambda"]
    assert budgets == [4096, 4096]
    assert client.generation_params["max_tokens"] == 2048


@pytest.mark.parametrize("wire", _LEGACY_WIRES)
@pytest.mark.parametrize("prefix", ["<think>\n내부 추론은 사용자에게 보이면 안 된다.\n</think>", "</think>"],
                         ids=["complete-thought", "orphan-close"])
def test_parse_response_strips_thinking_before_extracting_tts(wire, prefix):
    payload = make_http_client(wire)._parse_response(f"{prefix}\n좋은 저녁이에요. [smile]\nこんばんは。")
    assert len(payload) == 11
    assert tuple(payload[:7]) == ("좋은 저녁이에요.", "smile", "こんばんは。", [], {}, [], "")


@pytest.mark.parametrize("wire", HTTP_WIRES)
def test_provider_send_message_stores_visible_reply_only_in_history(monkeypatch, wire):
    visible = "검증된 합성 표시 답변"
    client = make_http_client(wire, structured=True)
    records = install_client_request_sequence(monkeypatch, client, HTTP_WIRES[wire][1], [native_final_reply(visible)])
    payload = client.send_message("중립 합성 입력")

    assert payload[0] == visible
    assert client.get_conversation_history() == _history("중립 합성 입력", visible)
    assert records[0].context.response_mode is ResponseMode.JSON_SCHEMA
    metadata = client.get_last_response_delivery_metadata()
    assert metadata.response_mode == records[0].context.response_mode.value
    assert metadata.schema_version == "1"
    assert client.get_last_token_usage() == {"input_tokens": None, "output_tokens": None, "total_tokens": None}


def test_http_final_response_regenerates_from_same_history_snapshot(monkeypatch):
    client = _build_task10_openai_chat_client()
    before = _history("Earlier synthetic question.", "Earlier synthetic answer.")
    client._history = deepcopy(before)
    records = install_client_request_sequence(
        monkeypatch,
        client,
        "_request_openai",
        ["not-json", native_final_reply("Regenerated visible reply.")],
    )

    payload = client.send_message("Current synthetic question.")

    assert payload[0] == "Regenerated visible reply."
    assert [record.attempt.phase for record in records] == ["primary", "regenerate"]
    assert records[0].context.history == records[1].context.history == before
    assert client.get_conversation_history()[-2:] == [
        {"role": "user", "content": "Current synthetic question."},
        {"role": "assistant", "content": "Regenerated visible reply."},
    ]


def test_explicit_unsupported_downgrades_and_caches_only_same_profile(monkeypatch):
    client = _build_task10_openai_chat_client()
    records = install_client_request_sequence(
        monkeypatch,
        client,
        "_request_openai",
        [
            explicit_unsupported_error(),
            legacy_final_reply("Legacy fallback reply."),
            legacy_final_reply("Cached legacy reply."),
            native_final_reply("Different model native reply."),
        ],
    )

    assert client.send_message("First request.")[0] == "Legacy fallback reply."
    assert client.send_message("Second request.")[0] == "Cached legacy reply."
    client.model_name = "different-synthetic-model"
    assert client.send_message("Third request.")[0] == "Different model native reply."

    assert [record.context.response_mode for record in records] == [
        ResponseMode.JSON_SCHEMA,
        ResponseMode.LEGACY_TAGS,
        ResponseMode.LEGACY_TAGS,
        ResponseMode.JSON_SCHEMA,
    ]


def test_http_failure_keeps_history_and_clears_delivery_metadata(monkeypatch):
    client = _build_task10_openai_chat_client()
    install_client_request_sequence(
        monkeypatch,
        client,
        "_request_openai",
        [native_final_reply("Committed reply."), requests.Timeout("synthetic timeout")],
    )

    client.send_message("Committed request.")
    committed_history = client.get_conversation_history()
    assert client.get_last_response_delivery_metadata().response_mode == "json_schema"

    with pytest.raises(requests.Timeout, match="synthetic timeout"):
        client.send_message("Failed request.")

    assert client.get_conversation_history() == committed_history
    assert client.get_last_response_delivery_metadata().response_mode == ""


def test_repair_is_historyless_and_uses_frozen_turn_context(monkeypatch):
    client = make_http_client(
        "openai_chat", structured=True,
        generation_params={"max_tokens": 321},
        settings=structured_settings(enable_ene_thoughts=True),
    )
    original_history = _history("Earlier private-free fixture.", "Earlier visible fixture.")
    client._history = list(original_history)
    records = []

    def fake_request(*_args, request_descriptor=None, **_kwargs):
        records.append(request_descriptor)
        if len(records) == 1:
            client.settings["prompt_language"] = "en"
            client.generation_params["max_tokens"] = 999
            client._history.append(
                {"role": "assistant", "content": "Transient mutation."}
            )
            return native_final_reply("Validated visible reply.")
        return '{"thought":"Synthetic short inner note."}'

    monkeypatch.setattr(client, "_request_openai", fake_request)

    payload = client.send_message("Current repair request.")

    assert payload[0] == "Validated visible reply."
    assert payload[6] == "Synthetic short inner note."
    assert [record.attempt.phase for record in records] == ["primary", "repair"]
    primary, repair = records
    assert primary.context.history == original_history
    assert repair.context.history == []
    assert repair.context.attachments_metadata == []
    assert repair.context.system_prompt == ""
    assert repair.context.include_sub_prompt is False
    assert repair.context.generation_params == primary.context.generation_params
    assert repair.context.generation_params["max_tokens"] == 321
    assert repair.schema_name == "ene_response_repair_v1"
    assert tuple(repair.schema["properties"]) == ("thought",)
    assert "Response language: ko" in repair.context.user_content
    assert "Current repair request." not in repair.context.user_content
    assert "Earlier private-free fixture." not in repair.context.user_content
    assert client.get_conversation_history() == original_history + [
        {"role": "user", "content": "Current repair request."},
        {"role": "assistant", "content": "Validated visible reply."},
    ]
    assert client.get_last_response_delivery_metadata().repair_performed is True


@pytest.mark.parametrize("wire", HTTP_WIRES)
def test_memory_path_commits_original_user_message_only(monkeypatch, wire):
    client = make_http_client(wire, structured=True)

    monkeypatch.setattr(client, "_build_memory_context", AsyncMock(return_value="Synthetic memory context."))
    records = install_client_request_sequence(
        monkeypatch,
        client,
        HTTP_WIRES[wire][1],
        [native_final_reply("Visible memory reply.")],
    )

    payload = asyncio.run(
        client.send_message_with_memory(
            "Original synthetic user message.",
            latest_user_message="Original synthetic user message.",
        )
    )

    assert payload[0] == "Visible memory reply."
    request, = records
    content = request.context.user_content
    if wire == "anthropic":
        block, = content
        assert block["type"] == "text"
        content = block["text"]
    assert "Synthetic memory context." in content
    assert "Original synthetic user message." in content
    assert client.get_conversation_history() == [
        {"role": "user", "content": "Original synthetic user message."},
        {"role": "assistant", "content": "Visible memory reply."},
    ]

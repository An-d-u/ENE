from __future__ import annotations

from base64 import b64encode, urlsafe_b64encode
from copy import deepcopy
from types import SimpleNamespace

import pytest
import subprocess
import sys
from google import genai
import httpx

from src.ai.llm_client import GeminiClient, _mood_policy_callbacks
from src.ai.response_envelope import RESPONSE_ENVELOPE_V1_SCHEMA
from src.ai.response_protocol import (
    ChatRequestHTTPError,
    LLMRequestKind,
    ProviderRefusalError,
    RESPONSE_ENVELOPE_SCHEMA_VERSION,
    ResponseMode,
    ResponseStatus,
)
from src.core.debug_logging import configure_debug_logging
from tests.gemini_structured_fixtures import valid_envelope_json
from tests.privacy_assertions import assert_private, console_output
from tests.structured_mood_fixtures import (
    CALLBACK_CASES, INVALID_CONTEXTS, MOOD_CONTEXT, MOOD_SETTINGS, FaultyCallbackMoodManager,
    PreviewingMoodManager, UntouchedMoodManager, break_manager_attribute, mood_analysis,
)


def _usage(input_tokens=None, output_tokens=None, total_tokens=None):
    return {"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": total_tokens}


@pytest.mark.parametrize("context", INVALID_CONTEXTS)
def test_gemini_malformed_mood_context_uses_peek_only(context):
    client = SimpleNamespace(mood_manager=PreviewingMoodManager())
    snapshot, preview = _mood_policy_callbacks(client, enabled=True, mood_event_context=context)
    assert snapshot is not None and preview is None


def test_gemini_final_reply_config_uses_json_schema_and_json_mime_type(
    gemini_harness,
):
    client = gemini_harness.client([valid_envelope_json()])

    config = client._build_chat_config(
        request_kind=LLMRequestKind.FINAL_REPLY,
        response_mode=ResponseMode.JSON_SCHEMA,
    )

    assert config["response_mime_type"] == "application/json"
    assert config["response_json_schema"] == RESPONSE_ENVELOPE_V1_SCHEMA
    assert config["response_json_schema"] is not RESPONSE_ENVELOPE_V1_SCHEMA


def test_gemini_non_final_configs_omit_envelope_schema(gemini_harness):
    client = gemini_harness.client([valid_envelope_json()])

    for request_kind in (
        LLMRequestKind.SUMMARY,
        LLMRequestKind.DECISION,
        LLMRequestKind.MARKDOWN,
        LLMRequestKind.PLAIN_TEXT,
    ):
        config = client._build_chat_config(
            include_sub_prompt=True,
            request_kind=request_kind,
            response_mode=ResponseMode.JSON_SCHEMA,
        )
        assert "response_mime_type" not in config
        assert "response_json_schema" not in config
        assert "response_schema" not in config


def test_gemini_session_signature_changes_with_mode_schema_and_final_prompt(
    gemini_harness,
):
    client = gemini_harness.client([valid_envelope_json()])
    first = client._runtime_prompt_signature(response_mode=ResponseMode.JSON_SCHEMA)
    second = client._runtime_prompt_signature(response_mode=ResponseMode.LEGACY_TAGS)
    assert first != second
    assert RESPONSE_ENVELOPE_SCHEMA_VERSION in first

    old = client._runtime_prompt_signature(response_mode=ResponseMode.JSON_SCHEMA)
    client.settings["enable_ene_thoughts"] = True
    new = client._runtime_prompt_signature(response_mode=ResponseMode.JSON_SCHEMA)
    assert old != new

    old = new
    client.settings["tts_language"] = "ja"
    new = client._runtime_prompt_signature(response_mode=ResponseMode.JSON_SCHEMA)
    assert old != new


def test_gemini_invalid_primary_restores_pre_turn_history_before_regeneration(
    gemini_harness,
):
    initial_history = [
        {"role": "user", "parts": [{"text": "이전 합성 질문"}]},
        {"role": "model", "parts": [{"text": "이전 합성 답변"}]},
    ]
    client = gemini_harness.client(
        ["not-json", valid_envelope_json(reply="재생성된 합성 답변")],
        history=initial_history,
    )

    result = client.send_message("현재 합성 질문")

    assert result[0] == "재생성된 합성 답변"
    assert gemini_harness.created_histories[-1] == initial_history
    history = client.get_conversation_history()
    assert history[-2] == {
        "role": "user",
        "parts": [{"text": "현재 합성 질문"}],
    }
    assert history[-1] == {
        "role": "model",
        "parts": [{"text": "재생성된 합성 답변"}],
    }
    assert "not-json" not in str(history)


def test_gemini_keeps_first_concern_reply_and_history_after_correcting_stance(gemini_harness):
    user_content = "합성 타일의 모양을 설명해 주세요."
    first_reply = "합성 타일은 삼각형입니다."
    client = gemini_harness.client(
        [
            valid_envelope_json(
                reply=first_reply, mood_analysis=mood_analysis(risk="concern", stance="distance")
            ),
            valid_envelope_json(mood_analysis=mood_analysis(risk="concern")),
        ],
        settings=MOOD_SETTINGS,
    )

    payload = client.send_message(user_content)

    assert len(gemini_harness.sdk.send_message_configs) == 1
    assert not gemini_harness.repair_calls
    assert payload[0] == first_reply
    assert payload[10] == mood_analysis(risk="concern")
    assert client.get_conversation_history() == [
        {"role": "user", "parts": [{"text": user_content}]},
        {"role": "model", "parts": [{"text": first_reply}]},
    ]


def test_gemini_urgent_retry_uses_safe_appendix_and_reuses_preview_id(gemini_harness):
    user_content = "Synthetic policy request marker."
    client = gemini_harness.client(
        [
            valid_envelope_json(
                reply="First policy reply.",
                mood_analysis=mood_analysis(risk="urgent", stance="distance"),
            ),
            valid_envelope_json(
                reply="Second policy reply.",
                mood_analysis=mood_analysis(risk="urgent"),
            ),
        ],
        settings=MOOD_SETTINGS,
    )
    manager = PreviewingMoodManager()
    client.mood_manager = manager
    first_system_prompt = gemini_harness.created_configs[0]["system_instruction"]

    result = client.send_message(user_content, mood_event_context=MOOD_CONTEXT)

    retry_config = gemini_harness.sdk.send_message_configs[1]
    retry_system_prompt = retry_config["system_instruction"]
    appendix = retry_system_prompt[len(first_system_prompt):]
    assert retry_system_prompt != first_system_prompt
    assert retry_system_prompt.startswith(first_system_prompt)
    assert len(gemini_harness.sdk.send_message_configs) == 2
    assert "mood_stance_safety_not_allowed" in appendix
    assert "proactive, cooperative, brief" in appendix
    assert user_content not in appendix
    assert "0.731" not in appendix
    assert "boundary_violation" not in appendix
    assert result[0].startswith("Second policy reply.\n\n")
    assert result[10]["proposed_stance"] == "cooperative"
    assert manager.peek_calls == 0
    assert len(manager.preview_calls) == 2
    assert manager.preview_calls[0][0] == manager.preview_calls[1][0] == MOOD_CONTEXT["event_id"]
    assert manager.preview_calls[0][2] == manager.preview_calls[1][2] == MOOD_CONTEXT["occurred_at_utc"]
    history = client.get_conversation_history()
    assert "First policy reply." not in str(history)
    assert history[-1]["parts"] == [{"text": result[0]}]


def test_gemini_disabled_mood_analysis_does_not_touch_manager(gemini_harness):
    client = gemini_harness.client([valid_envelope_json()])
    client.mood_manager = UntouchedMoodManager()

    result = client.send_message("Synthetic disabled mood request.")

    assert result[10] is None


def _mood_client(gemini_harness, manager, analysis):
    client = gemini_harness.client([valid_envelope_json(mood_analysis=analysis)], settings=MOOD_SETTINGS)
    client.mood_manager = manager
    return client


def test_gemini_preview_failure_falls_back_to_one_peek(gemini_harness):
    manager = PreviewingMoodManager(fail_preview=True, peek_rupture=True)
    client = _mood_client(gemini_harness, manager, mood_analysis(stance="boundary"))
    result = client.send_message("합성 미리보기 입력", mood_event_context=MOOD_CONTEXT)

    assert result[10]["proposed_stance"] == "boundary"
    assert (len(manager.preview_calls), manager.peek_calls) == (1, 1)


@pytest.mark.parametrize(("fail_peek", "fail_preview", "invalid_context", "stance", "expected_calls"), CALLBACK_CASES)
def test_gemini_callback_setup_failures_are_independent_and_neutral(
    gemini_harness, fail_peek, fail_preview, invalid_context, stance, expected_calls,
):
    manager = FaultyCallbackMoodManager(fail_peek=fail_peek, fail_preview=fail_preview)
    client = _mood_client(gemini_harness, manager, mood_analysis(stance=stance))
    context = {"event_id": MOOD_CONTEXT["event_id"]} if invalid_context else MOOD_CONTEXT
    result = client.send_message("합성 콜백 입력", mood_event_context=context)

    assert result[10]["proposed_stance"] == stance
    assert (manager.peek_calls, manager.preview_calls) == expected_calls


def test_gemini_manager_attribute_failure_uses_neutral_policy(gemini_harness, monkeypatch):
    client = _mood_client(gemini_harness, None, mood_analysis())
    break_manager_attribute(monkeypatch, client)
    assert client.send_message("합성 관리자 입력")[10]["proposed_stance"] == "cooperative"


def test_gemini_clamps_first_complete_reply_after_token_limit_retry(gemini_harness):
    incomplete = gemini_harness.response(
        '{"reply":',
        finish_reason="MAX_TOKENS",
    )
    client = gemini_harness.client(
        [
            incomplete,
            valid_envelope_json(
                mood_analysis=mood_analysis(stance="distance")
            ),
        ],
        settings=MOOD_SETTINGS,
        max_tokens=256,
    )

    result = client.send_message("Synthetic expanded Gemini policy request.")

    assert gemini_harness.sdk.send_message_configs[0] is None
    assert [
        config["max_output_tokens"]
        for config in gemini_harness.sdk.send_message_configs[1:]
    ] == [8192]
    assert result[10] == mood_analysis()


def test_gemini_success_history_stores_visible_reply_not_raw_envelope(gemini_harness):
    reply = "표시할 합성 답변"
    raw = valid_envelope_json(reply=reply)
    client = gemini_harness.client([raw])
    client.send_message("중립 합성 입력")

    public = client.get_conversation_history()
    assert client.chat.get_history_calls[0] is True
    for history in (public, client.chat.get_history(curated=True), client.chat.get_history(curated=False)):
        assert raw not in str(history)
        assert history[-1]["parts"] == [{"text": reply}]


def test_gemini_repair_is_historyless_and_uses_reduced_schema(gemini_harness):
    raw = valid_envelope_json(reply="복구 전 합성 답변", thought="")
    client = gemini_harness.client(
        [raw],
        repair_responses=['{"thought":"복구된 합성 생각"}'],
        settings={"enable_ene_thoughts": True},
    )
    history_before = deepcopy(client.get_conversation_history())

    result = client.send_message("복구용 합성 입력")

    assert result[0] == "복구 전 합성 답변"
    assert result[6] == "복구된 합성 생각"
    assert len(gemini_harness.repair_calls) == 1
    repair = gemini_harness.repair_calls[0]
    assert repair["config"]["response_mime_type"] == "application/json"
    assert set(repair["config"]["response_json_schema"]["properties"]) == {"thought"}
    assert "system_instruction" not in repair["config"]
    assert "복구용 합성 입력" not in str(repair["contents"])
    assert client.get_conversation_history()[: len(history_before)] == history_before


@pytest.mark.parametrize("initial", [None, [{"role": "model", "parts": [{"text": "이전 합성 답변"}]}]],
                         ids=["empty-history", "seeded-history"])
def test_gemini_multimodal_retry_preserves_image_and_visible_history(gemini_harness, initial):
    question = "합성 격자를 설명해 주세요."
    reply = "이미지 합성 답변"
    client = gemini_harness.client(["not-json", valid_envelope_json(reply=reply)], history=initial)
    result = client._execute_final_response([object(), question], history_user_content=question, label="멀티모달")

    assert result[0] == reply
    history = client.get_conversation_history()
    assert history[-2]["parts"] == [{"inline_data": {"synthetic": True}}, {"text": question}]
    assert history[-1]["parts"] == [{"text": reply}]
    assert client.get_last_token_usage() == _usage(6, 10, 16)


class _SyntheticGeminiError(RuntimeError):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@pytest.mark.parametrize("unsupported", [
    genai.errors.ClientError(400, {"error": {"message": "Unknown parameter: response_json_schema is unsupported"}}),
    _SyntheticGeminiError(400, "Unknown field: responseJsonSchema is unsupported"),
    _SyntheticGeminiError(400, "Unknown parameter: response_json_schema is unsupported"),
], ids=["google-sdk", "camel-case", "snake-case"])
def test_gemini_explicit_native_parameter_unsupported_downgrades_and_caches(gemini_harness, unsupported):
    client = gemini_harness.client([unsupported, "하향된 합성 답변 [normal]"])

    assert client.send_message("합성 하향 입력")[0] == "하향된 합성 답변"
    assert client.get_last_response_delivery_metadata().response_mode == "legacy_tags"
    assert "response_json_schema" not in gemini_harness.created_configs[-1]
    assert client.get_last_token_usage() == _usage()

    cached = gemini_harness.client(["캐시된 합성 답변 [normal]"])
    assert "response_json_schema" not in gemini_harness.created_configs[0]
    assert cached.send_message("합성 캐시 입력")[0] == "캐시된 합성 답변"


def _logged_http_error(client, prompt, root):
    configure_debug_logging({"debug_mode": True}, root=root)
    try:
        with pytest.raises(ChatRequestHTTPError) as caught:
            client.send_message(prompt)
    finally:
        configure_debug_logging({"debug_mode": False}, root=root)
    log, = root.rglob("*.jsonl")
    return caught.value, log.read_text(encoding="utf-8")


@pytest.mark.parametrize(("code", "reason"), [
    (401, "시험 키를 확인하세요."), (404, "시험 모델이 없습니다."),
    (429, "시험 할당량이 소진됐습니다."), (503, "시험 서버가 준비 중입니다."),
])
def test_gemini_text_http_error_preserves_reason_and_scrubs_raw_sdk_data(
    gemini_harness, tmp_path, capsys, code, reason,
):
    key = "synthetic-key"
    token = "demo-grid-token"
    sent_key = "demo-transport-value"
    private_detail = "fixture-detail-hidden-from-output"
    tail = "가상 진단의 마지막 문장입니다."
    message = f"{reason} {key} {sent_key} token={token} " + "합성 안내. " * 55 + tail
    sent_request = httpx.Request("POST", "https://example.invalid/v1/text",
                                 headers={"x-goog-api-key": sent_key})
    sdk_error = genai.errors.APIError(
        code, {"error": {"message": message, "details": [private_detail]}},
        response=httpx.Response(code, request=sent_request),
    )
    initial = [{"role": "model", "parts": [{"text": "합성 격자입니다."}]}]
    client = gemini_harness.client([sdk_error], history=initial)
    error, logged = _logged_http_error(client, "합성 격자의 칸 수는?", tmp_path)

    public = error.public_message()
    assert public.startswith(f"chat_request_error:HTTP {code}") and reason in public
    assert reason in logged and tail in logged and tail not in public
    assert_private(public + logged + console_output(capsys), (key, token, sent_key, private_detail))
    assert error.__context__ is None
    assert client.get_conversation_history() == initial
    assert client.get_last_response_delivery_metadata().response_mode == ""
    assert len(gemini_harness.sdk.send_message_configs) == 1


@pytest.mark.parametrize("sdk_history", [False, True], ids=["dict", "sdk"])
@pytest.mark.parametrize("binary_field", ["image", "signature"])
def test_gemini_text_http_error_masks_only_reflected_history_bytes(
    gemini_harness, tmp_path, sdk_history, binary_field,
):
    raw = b"\xfa\xfb\xfc\xfd\xfe\xff" * 8
    encoded = b64encode(raw).decode("ascii")
    standard_fragment = encoded[4:20]
    urlsafe_fragment = urlsafe_b64encode(raw).decode("ascii")[4:20]
    if binary_field == "image":
        sdk_part = genai.types.Part.from_bytes(data=raw, mime_type="image/png")
        dict_part = {"inlineData": {"mimeType": "image/png", "data": encoded}}
        role = "user"
    else:
        sdk_part = genai.types.Part(text="합성 도형입니다.", thought_signature=raw)
        dict_part = {"text": "합성 도형입니다.", "thoughtSignature": encoded}
        role = "model"
    item = (genai.types.Content(role=role, parts=[sdk_part]) if sdk_history else
            {"role": role, "parts": [dict_part]})
    reason = "이전 도형의 크기가 너무 큽니다."
    failure = genai.errors.ClientError(400, {"error": {
        "message": f"{reason} {standard_fragment} {urlsafe_fragment}",
    }})
    client = gemini_harness.client([failure], history=[item])
    error, logged = _logged_http_error(client, "다음 가상 도형을 알려 줘.", tmp_path)

    public = error.public_message()
    assert public.startswith("chat_request_error:HTTP 400") and reason in public
    assert client.get_conversation_history() == [item]
    assert reason in logged
    assert_private(public + logged, (standard_fragment, urlsafe_fragment))


@pytest.mark.parametrize("code", [True, "429", 399, 600])
def test_gemini_sdk_error_without_integer_http_failure_is_unchanged(gemini_harness, code):
    original = genai.errors.APIError(code, {"error": {"message": "시험 상태를 확인하세요."}})
    client = gemini_harness.client([original])

    with pytest.raises(genai.errors.APIError) as caught:
        client.send_message("가상 표의 칸을 확인해 줘.")

    assert caught.value is original
    assert client.get_conversation_history() == []


def _assert_next_client_native(gemini_harness):
    reply = "다음 네이티브 합성 답변"
    client = gemini_harness.client([valid_envelope_json(reply=reply)])
    assert "response_json_schema" in gemini_harness.created_configs[0]
    assert client.send_message("다음 합성 입력")[0] == reply


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (400, "Invalid schema validation for response_json_schema"),
        (429, "response_json_schema request rate exceeded"),
        (500, "response_json_schema upstream failure"),
    ],
)
def test_gemini_non_unsupported_errors_do_not_downgrade_or_leak_history(
    gemini_harness,
    code,
    message,
):
    initial = [{"role": "model", "parts": [{"text": "이전 합성 답변"}]}]
    client = gemini_harness.client(
        [_SyntheticGeminiError(code, message)],
        history=initial,
    )

    with pytest.raises(_SyntheticGeminiError):
        client.send_message("오류 합성 입력")

    assert client.get_conversation_history() == initial
    assert client.get_last_response_delivery_metadata().response_mode == ""
    _assert_next_client_native(gemini_harness)


def test_gemini_refusal_restores_history_without_capability_downgrade(
    gemini_harness,
):
    initial = [{"role": "model", "parts": [{"text": "이전 합성 답변"}]}]
    refusal = gemini_harness.response(
        valid_envelope_json(reply="표시하면 안 되는 합성 carrier"),
        finish_reason="SAFETY",
    )
    client = gemini_harness.client([refusal], history=initial)

    with pytest.raises(ProviderRefusalError):
        client.send_message("거절 합성 입력")

    assert client.get_conversation_history() == initial
    _assert_next_client_native(gemini_harness)


def test_gemini_candidate_absence_returns_fallback_and_resets_metadata(
    gemini_harness,
):
    client = gemini_harness.client([valid_envelope_json(reply="첫 합성 답변")])
    assert client.send_message("첫 합성 입력")[0] == "첫 합성 답변"
    assert client.get_last_response_delivery_metadata().response_mode == "json_schema"

    gemini_harness.sdk.chat_responses.extend(
        [
            gemini_harness.response(None, finish_reason=""),
            gemini_harness.response(None, finish_reason=""),
        ]
    )
    result = client.send_message("빈 후보 합성 입력")

    assert result[1] == "confused"
    assert client.get_last_response_delivery_metadata().response_mode == ""
    assert "빈 후보 합성 입력" not in str(client.get_conversation_history())


def test_gemini_length_recovery_delivers_experience_without_adding_attempts(gemini_harness):
    """추론과 구조화 출력이 작은 두 예산을 소진해도 한 번의 복구로 전달한다."""
    reply = "지난번 구슬의 양쪽 무게를 맞췄을 때 안정됐으니, 새 장식도 균형을 확인해봐요."

    def response_for_budget():
        request = gemini_harness.sdk.send_message_configs[-1] or gemini_harness.created_configs[-1]
        if request["max_output_tokens"] < 4096:
            return gemini_harness.response('{"reply":"합성 미완성', finish_reason="MAX_TOKENS")
        return gemini_harness.response(valid_envelope_json(reply=reply))

    client = gemini_harness.client(
        [response_for_budget, response_for_budget, valid_envelope_json(reply="다음 합성 답변")],
        max_tokens=1024,
    )
    assert client.send_message("새 장식이 기울어져요.")[0] == reply
    assert len(gemini_harness.sdk.send_message_configs) == 2
    assert gemini_harness.sdk.send_message_configs[-1]["max_output_tokens"] == 8192
    assert client.generation_params["max_tokens"] == 1024
    history = str(client.get_conversation_history())
    assert "합성 미완성" not in history
    assert reply in history
    assert client.send_message("다음 합성 질문")[0] == "다음 합성 답변"
    assert gemini_harness.created_configs[-1]["max_output_tokens"] == 1024


def test_gemini_attempt_diagnostics_distinguish_length_fallback_and_reset(gemini_harness):
    secret = "synthetic-private-response-marker"
    truncated = gemini_harness.response(secret, finish_reason="MAX_TOKENS")
    client = gemini_harness.client([truncated, truncated], max_tokens=1024)

    assert client.send_message("합성 진단 질문")[1] == "confused"
    diagnostics = client.get_last_response_diagnostics()
    assert diagnostics["outcome"] == "fallback"
    assert [row["phase"] for row in diagnostics["attempts"]] == ["primary", "regenerate"]
    assert [row["output_token_limit"] for row in diagnostics["attempts"]] == [1024, 8192]
    assert all(row["status"] == "incomplete" and row["finish_reason"] == "max_tokens"
               for row in diagnostics["attempts"])
    assert secret not in str(diagnostics)
    assert "합성 진단 질문" not in str(diagnostics)
    diagnostics["attempts"].clear()
    assert len(client.get_last_response_diagnostics()["attempts"]) == 2

    gemini_harness.sdk.chat_responses.append(gemini_harness.response(valid_envelope_json(reply="완성 합성 답변")))
    client.send_message("다음 합성 질문")
    diagnostics = client.get_last_response_diagnostics()
    assert diagnostics["outcome"] == "validated"
    assert len(diagnostics["attempts"]) == 1
    assert diagnostics["attempts"][0]["status"] == "complete"


def test_gemini_invalid_json_does_not_expand_budget_and_diagnostics_hide_values(gemini_harness):
    client = gemini_harness.client(["synthetic-private-invalid-json"] * 2, max_tokens=1024)
    client.send_message("형식 오류 합성 질문")
    diagnostics = client.get_last_response_diagnostics()
    assert diagnostics["outcome"] == "fallback"
    assert all(row["status"] == "complete" and row["output_token_limit"] == 1024
               for row in diagnostics["attempts"])
    assert "synthetic-private" not in str(diagnostics)


@pytest.mark.parametrize("entry", ["text", "memory", "image"])
def test_gemini_preparation_failure_clears_previous_response_diagnostics(gemini_harness, monkeypatch, entry):
    import asyncio
    client = gemini_harness.client([valid_envelope_json(reply="첫 합성 응답")])
    client.send_message("첫 합성 입력")
    assert client.get_last_response_diagnostics()["outcome"] == "validated"

    async def fail_memory(*args, **kwargs):
        raise RuntimeError("synthetic-preparation-failure")

    def fail_refresh(*args, **kwargs):
        raise RuntimeError("synthetic-preparation-failure")

    monkeypatch.setattr(client, "_build_memory_context", fail_memory)
    if entry == "text":
        monkeypatch.setattr(client, "_refresh_chat_session_for_runtime_prompt_if_needed", fail_refresh)
        with pytest.raises(RuntimeError):
            client.send_message("다음 합성 입력")
    elif entry == "memory":
        with pytest.raises(RuntimeError):
            asyncio.run(client.send_message_with_memory("다음 합성 입력"))
    else:
        import base64
        from io import BytesIO
        from PIL import Image
        image_bytes = BytesIO()
        Image.new("RGB", (1, 1)).save(image_bytes, format="PNG")
        data_url = "data:image/png;base64," + base64.b64encode(image_bytes.getvalue()).decode("ascii")
        result = asyncio.run(client.send_message_with_images("다음 합성 입력", [{"dataUrl": data_url}]))
        assert result[0] == "이미지를 처리하는 중에 문제가 생겼어요."
    assert client.get_last_response_diagnostics() == {"outcome": "error", "attempts": []}
    assert len(gemini_harness.sdk.send_message_configs) == 1


def test_gemini_unknown_finish_reason_regenerates_without_downgrade(
    gemini_harness,
):
    unknown = gemini_harness.response(
        valid_envelope_json(reply="미완료 합성 carrier"),
        finish_reason="UNEXPECTED_STOP",
    )
    client = gemini_harness.client(
        [unknown, valid_envelope_json(reply="재생성 합성 답변")]
    )

    assert client.send_message("종료 상태 합성 입력")[0] == "재생성 합성 답변"
    assert client.get_last_response_delivery_metadata().response_mode == "json_schema"
    assert "미완료 합성 carrier" not in str(client.get_conversation_history())


@pytest.mark.parametrize(
    ("initial_budget", "expected_retry_budget"),
    [
        (0, 8192),
        (256, 8192),
        (8192, 8192),
        (16384, 16384),
    ],
)
def test_gemini_max_tokens_budget_boundaries_keep_base_snapshot(
    gemini_harness,
    initial_budget,
    expected_retry_budget,
):
    incomplete = gemini_harness.response(
        valid_envelope_json(reply="잘린 합성 carrier"),
        finish_reason="MAX_TOKENS",
    )
    client = gemini_harness.client(
        [incomplete, valid_envelope_json(reply="완성 합성 답변")],
        max_tokens=initial_budget,
    )

    assert client.send_message("예산 경계 합성 입력")[0] == "완성 합성 답변"
    assert client.generation_params["max_tokens"] == initial_budget
    assert (
        gemini_harness.sdk.send_message_configs[-1]["max_output_tokens"]
        == expected_retry_budget
    )
    assert client.get_last_token_usage() == _usage(6, 10, 16)


def test_gemini_sdk_content_history_rewrite_preserves_image_part():
    image = genai.types.Part.from_bytes(data=b"synthetic", mime_type="image/png")
    history = [
        genai.types.Content(role="user", parts=[image, genai.types.Part.from_text(text="합성 확장 지침")]),
        genai.types.Content(role="model", parts=[genai.types.Part.from_text(text="합성 원문")]),
    ]
    client = object.__new__(GeminiClient)
    # 두 조회가 같은 SDK 객체를 돌려주는 세션도 원본 이미지와 텍스트 구분을 유지한다.
    client.chat = SimpleNamespace(get_history=lambda curated=False: history)
    client._replace_latest_user_history_text("표시할 합성 질문")
    client._replace_latest_model_history_with_visible_reply("표시할 합성 답변")

    assert history[0].parts[0].inline_data.data == b"synthetic"
    assert history[0].parts[1].text == "표시할 합성 질문"
    assert [part.text for part in history[1].parts] == ["표시할 합성 답변"]


def test_google_genai_generate_content_config_accepts_json_schema():
    script = "\n".join(
        [
            "from google.genai import types",
            "config = types.GenerateContentConfig(",
            "    response_mime_type='application/json',",
            "    response_json_schema={'type': 'object', 'properties': {}},",
            ")",
            "assert config.response_mime_type == 'application/json'",
            "assert config.response_json_schema == {'type': 'object', 'properties': {}}",
        ]
    )
    completed = subprocess.run(
        [sys.executable, "-c", script], check=False, capture_output=True, text=True
    )

    assert completed.returncode == 0, completed.stderr


def test_gemini_rewrites_distinct_curated_and_comprehensive_histories(gemini_harness):
    visible = "표시할 합성 답변"
    raw = valid_envelope_json(reply=visible)
    image = {"inline_data": {"synthetic": True}}
    client = gemini_harness.client([], history=[
        {"role": "user", "parts": [image, {"text": "합성 확장 지침"}]},
        {"role": "model", "parts": [{"text": raw}]},
    ])
    curated = client.chat.get_history(curated=True)
    comprehensive = client.chat.get_history(curated=False)
    assert curated is not comprehensive

    client._replace_latest_user_history_text("표시할 합성 질문")
    client._replace_latest_model_history_with_visible_reply(visible)

    for history in (curated, comprehensive):
        assert raw not in str(history)
        assert history[-2]["parts"] == [image, {"text": "표시할 합성 질문"}]
        assert history[-1]["parts"] == [{"text": visible}]


def test_gemini_length_retry_does_not_stick_expanded_budget(gemini_harness):
    incomplete = gemini_harness.response(
        valid_envelope_json(reply="Truncated synthetic reply"),
        finish_reason="MAX_TOKENS",
    )
    client = gemini_harness.client(
        [
            incomplete,
            valid_envelope_json(reply="Completed synthetic reply"),
            valid_envelope_json(reply="Next synthetic reply"),
        ],
        max_tokens=256,
    )

    assert (
        client.send_message("First synthetic prompt")[0] == "Completed synthetic reply"
    )
    assert gemini_harness.created_configs[-1]["max_output_tokens"] == 256
    assert gemini_harness.sdk.send_message_configs[-1]["max_output_tokens"] == 8192

    assert client.send_message("Next synthetic prompt")[0] == "Next synthetic reply"
    assert gemini_harness.sdk.send_message_configs[-1] is None


@pytest.mark.parametrize(
    "finish_reason",
    ["IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION"],
)
def test_gemini_image_safety_finish_reasons_are_refusals(
    gemini_harness,
    finish_reason,
):
    client = gemini_harness.client([valid_envelope_json()])
    response = gemini_harness.response(
        valid_envelope_json(reply="Blocked synthetic carrier"),
        finish_reason=finish_reason,
    )

    provider_response = client._provider_response(response, ResponseMode.JSON_SCHEMA)

    assert provider_response.status is ResponseStatus.REFUSAL
    assert provider_response.finish_reason == "content_filter"


@pytest.mark.parametrize(
    "block_reason_name",
    ["BLOCK_REASON_UNSPECIFIED", "BLOCKED_REASON_UNSPECIFIED"],
)
def test_gemini_unspecified_prompt_block_reason_is_empty_not_refusal(
    gemini_harness,
    block_reason_name,
):
    client = gemini_harness.client([valid_envelope_json()])
    response = gemini_harness.response(None, finish_reason="")
    response.prompt_feedback = SimpleNamespace(
        block_reason=SimpleNamespace(name=block_reason_name)
    )

    provider_response = client._provider_response(response, ResponseMode.JSON_SCHEMA)

    assert provider_response.status is ResponseStatus.EMPTY


def test_gemini_camel_case_invalid_schema_does_not_downgrade(gemini_harness):
    client = gemini_harness.client(
        [_SyntheticGeminiError(400, "Invalid schema for responseJsonSchema")],
    )

    with pytest.raises(_SyntheticGeminiError):
        client.send_message("Synthetic invalid schema prompt")



def test_gemini_turn_uses_one_frozen_settings_snapshot_across_retry(
    gemini_harness,
):
    holder = {}

    def mutate_settings_during_first_response():
        holder["client"].settings["enable_ene_thoughts"] = True
        return gemini_harness.response("not-json")

    client = gemini_harness.client(
        [
            mutate_settings_during_first_response,
            valid_envelope_json(reply="Frozen synthetic reply"),
            valid_envelope_json(
                reply="Next synthetic reply",
                thought="Next synthetic thought",
            ),
        ],
    )
    holder["client"] = client
    first_prompt = gemini_harness.created_configs[0]["system_instruction"]

    assert client.send_message("Frozen synthetic prompt")[0] == "Frozen synthetic reply"
    assert gemini_harness.created_configs[-1]["system_instruction"] == first_prompt
    assert (
        gemini_harness.sdk.send_message_configs[-1]["system_instruction"]
        == first_prompt
    )

    session_count = len(gemini_harness.created_configs)
    assert client.send_message("Next synthetic prompt")[0] == "Next synthetic reply"
    assert len(gemini_harness.created_configs) == session_count + 1
    assert gemini_harness.created_configs[-1]["system_instruction"] != first_prompt


@pytest.mark.parametrize(
    "message",
    [
        "response_json_schema has unsupported schema keyword additionalProperties",
        "Unknown field: minLength at responseJsonSchema.properties.reply",
        "unsupported field: response_json_schema.properties.reply",
        "unsupported field: response_json_schema[properties][reply]",
        "unknown field: response_json_schema/properties/reply",
        "unsupported parameter: response_json_schema-extra",
    ],
)
def test_gemini_nested_unsupported_schema_keyword_does_not_downgrade(
    gemini_harness,
    message,
):
    client = gemini_harness.client([valid_envelope_json()])
    failure = _SyntheticGeminiError(400, message)

    assert client._is_explicit_structured_output_unsupported(failure) is False


@pytest.mark.parametrize("message", [
    'Unknown name "responseJsonSchema" at generation_config: Cannot find field',
    "response_json_schema is not supported for this model",
    "This model does not support responseJsonSchema",
])
def test_gemini_direct_model_parameter_unsupported_is_detected(
    gemini_harness,
    message,
):
    client = gemini_harness.client([valid_envelope_json()])
    failure = _SyntheticGeminiError(400, message)

    assert client._is_explicit_structured_output_unsupported(failure) is True
    _assert_next_client_native(gemini_harness)


def test_gemini_token_usage_accumulates_primary_regeneration_and_repair(
    gemini_harness,
):
    primary = gemini_harness.response("not-json", input_tokens=10, output_tokens=4)
    regeneration = gemini_harness.response(
        valid_envelope_json(reply="복구 전 합성 답변", thought=""),
        input_tokens=8,
        output_tokens=3,
    )
    repair = gemini_harness.response(
        '{"thought":"복구된 합성 생각"}',
        input_tokens=2,
        output_tokens=1,
    )
    client = gemini_harness.client(
        [primary, regeneration],
        repair_responses=[repair],
        settings={"enable_ene_thoughts": True},
    )

    assert client.send_message("누산 합성 입력")[0] == "복구 전 합성 답변"
    assert client.get_last_token_usage() == _usage(20, 8, 28)


@pytest.mark.parametrize("failure", [
    _SyntheticGeminiError(429, "synthetic rate limit"),
    _SyntheticGeminiError(500, "synthetic upstream failure"),
    TimeoutError("synthetic_main_timeout"),
], ids=["rate-limit", "upstream", "timeout"])
def test_gemini_call_exception_records_unknown_attempt_usage(gemini_harness, failure):
    client = gemini_harness.client([failure])

    with pytest.raises(type(failure)):
        client.send_message("합성 오류 입력")
    assert client.get_last_token_usage() == _usage()


def test_gemini_refusal_response_usage_is_recorded(gemini_harness):
    refusal = gemini_harness.response(
        valid_envelope_json(reply="거절 carrier"),
        finish_reason="SAFETY",
        input_tokens=7,
        output_tokens=2,
    )
    client = gemini_harness.client([refusal])

    with pytest.raises(ProviderRefusalError):
        client.send_message("거절 usage 합성 입력")

    assert client.get_last_token_usage() == _usage(7, 2, 9)


def test_gemini_repair_exception_preserves_reply_and_nulls_turn_usage(
    gemini_harness,
):
    client = gemini_harness.client(
        [valid_envelope_json(reply="보존할 합성 답변", thought="")],
        repair_responses=[TimeoutError("synthetic_repair_timeout")],
        settings={"enable_ene_thoughts": True},
    )

    result = client.send_message("복구 예외 합성 입력")

    assert result[0] == "보존할 합성 답변"
    assert result[6] == ""
    assert client.get_last_token_usage() == _usage()


def test_gemini_partial_usage_keeps_only_complete_aggregate_keys(gemini_harness):
    first = gemini_harness.response("not-json", input_tokens=10, output_tokens=4)
    first.usage_metadata.candidates_token_count = None
    second = gemini_harness.response(
        valid_envelope_json(reply="완성 합성 답변"),
        input_tokens=2,
        output_tokens=1,
    )
    client = gemini_harness.client([first, second])

    client.send_message("부분 usage 합성 입력")

    assert client.get_last_token_usage() == _usage(12, None, 17)


def test_gemini_next_final_turn_resets_previous_aggregate(gemini_harness):
    client = gemini_harness.client(
        [
            "not-json",
            valid_envelope_json(reply="첫 합성 답변"),
            valid_envelope_json(reply="둘째 합성 답변"),
        ]
    )

    assert client.send_message("첫 누산 합성 입력")[0] == "첫 합성 답변"
    assert client.get_last_token_usage()["total_tokens"] == 16
    assert client.send_message("둘째 누산 합성 입력")[0] == "둘째 합성 답변"
    assert client.get_last_token_usage() == _usage(3, 5, 8)


def test_gemini_one_shot_does_not_overwrite_latest_final_turn_usage(
    gemini_harness,
):
    one_shot = gemini_harness.response(
        "일회성 합성 결과",
        input_tokens=90,
        output_tokens=30,
    )
    client = gemini_harness.client(
        [valid_envelope_json(reply="최종 합성 답변")],
        repair_responses=[one_shot],
    )
    client.send_message("최종 합성 입력")
    final_usage = client.get_last_token_usage()

    assert (
        client._generate_one_shot_text(
            "일회성 합성 입력",
            request_kind=LLMRequestKind.DECISION,
            include_sub_prompt=False,
        )
        == "일회성 합성 결과"
    )
    assert client.get_last_token_usage() == final_usage


def test_gemini_empty_response_usage_is_included_before_regeneration(
    gemini_harness,
):
    empty = gemini_harness.response(
        None,
        finish_reason="",
        input_tokens=11,
        output_tokens=0,
    )
    complete = gemini_harness.response(
        valid_envelope_json(reply="빈 응답 뒤 합성 답변"),
        input_tokens=3,
        output_tokens=2,
    )
    client = gemini_harness.client([empty, complete])

    assert (
        client.send_message("빈 응답 usage 합성 입력")[0]
        == "빈 응답 뒤 합성 답변"
    )
    assert client.get_last_token_usage() == _usage(14, 2, 16)


@pytest.mark.parametrize("failure_location", ["response", "field"])
def test_gemini_usage_property_failure_records_one_unknown_attempt(
    gemini_harness,
    failure_location,
):
    unknown_usage = _usage()

    class FailingUsage:
        @property
        def prompt_token_count(self):
            raise RuntimeError("synthetic_usage_field_failure")

        candidates_token_count = 5
        total_token_count = 8

    class ResponseUsageFailure:
        text = valid_envelope_json(reply="usage 접근 실패 뒤 합성 답변")
        candidates = [
            SimpleNamespace(
                finish_reason="STOP",
                finish_message="",
                safety_ratings=[],
            )
        ]
        prompt_feedback = None

        @property
        def usage_metadata(self):
            if failure_location == "response":
                raise RuntimeError("synthetic_response_usage_failure")
            return FailingUsage()

    response = ResponseUsageFailure()
    client = gemini_harness.client([lambda: response])
    recorded_attempts = []
    original_record = client._record_response_turn_usage

    def record_usage(usage):
        recorded_attempts.append(usage)
        original_record(usage)

    client._record_response_turn_usage = record_usage

    assert (
        client.send_message("usage 접근 실패 합성 입력")[0]
        == "usage 접근 실패 뒤 합성 답변"
    )
    assert recorded_attempts == [unknown_usage]
    assert client.get_last_token_usage() == unknown_usage


def test_gemini_thinking_reaches_decision_summary_and_repair(gemini_harness):
    client = gemini_harness.client([], repair_responses=["합성 결정"])
    client.model_name = "gemini-helium"
    client.generation_params["thinking_level"] = "minimal"
    client._generate_one_shot_text(
        "합성 입력", request_kind=LLMRequestKind.DECISION, include_sub_prompt=False,
        decision_system_prompt="합성 판단 기준",
    )
    for config in (
        gemini_harness.repair_calls[-1]["config"],
        client._build_summary_config(request_kind=LLMRequestKind.SUMMARY),
        client._build_repair_config(
            response_mode=ResponseMode.JSON_SCHEMA, schema={"type": "object"},
            generation_params=client.generation_params,
        ),
    ):
        assert config["thinking_config"] == {"thinking_level": "minimal"}
        assert "temperature" not in config and "top_p" not in config


def test_saved_gemini_level_refreshes_next_chat_without_losing_history(gemini_harness):
    replies = [valid_envelope_json(reply=reply) for reply in ("첫 답변", "다음 답변", "마지막 답변")]
    client = gemini_harness.client(replies)
    client.model_name = "gemini-helium"
    saved = {"thinking_level": "minimal"}
    client.settings["llm_model_params"] = {"gemini": {client.model_name: saved}}
    assert client.send_message("첫 질문")[0] == "첫 답변"
    assert gemini_harness.created_configs[-1]["thinking_config"] == {"thinking_level": "minimal"}
    saved["thinking_level"] = "xhigh"
    assert client.send_message("다음 질문")[0] == "다음 답변"
    assert gemini_harness.created_configs[-1]["thinking_config"] == {"thinking_level": "xhigh"}
    saved.clear()
    assert client.send_message("마지막 질문")[0] == "마지막 답변"
    assert "thinking_config" not in gemini_harness.created_configs[-1]
    assert "첫 답변" in str(client.get_conversation_history())


@pytest.mark.parametrize("level", ["minimal", "high"])
def test_gemini_explicit_thinking_level_survives_length_recovery(gemini_harness, level):
    client = gemini_harness.client([
        gemini_harness.response("", finish_reason="MAX_TOKENS"), valid_envelope_json(),
    ], max_tokens=1024)
    client.model_name = "gemini-3.5-flash-lite"
    client.generation_params["thinking_level"] = level
    client.send_message("합성 질문")
    assert gemini_harness.sdk.send_message_configs[-1]["thinking_config"] == {"thinking_level": level}
    assert client.generation_params["thinking_level"] == level


@pytest.mark.parametrize('model', ['gemini-3.8-flash', 'gemini-3-flash-preview', 'models/gemini-3.1-pro-preview'])
def test_length_recovery_limits_thinking_and_restores_next_turn(gemini_harness, model):
    reply = '전에 양쪽 구슬 무게를 맞춰 안정됐으니 새 장식의 균형도 확인해봐요.'
    def response_for_thinking():
        config = gemini_harness.sdk.send_message_configs[-1] or gemini_harness.created_configs[-1]
        if config.get('thinking_config', {}).get('thinking_level') != 'low':
            return gemini_harness.response('{"reply":"잘린 합성', finish_reason='MAX_TOKENS')
        return gemini_harness.response(valid_envelope_json(reply=reply))
    client = gemini_harness.client([response_for_thinking, response_for_thinking, valid_envelope_json(reply='다음 답변')], max_tokens=1024)
    client.model_name = model
    assert client.send_message('새 장식이 기울어졌어요.')[0] == reply
    assert len(gemini_harness.sdk.send_message_configs) == 2
    retry = gemini_harness.sdk.send_message_configs[-1]
    assert retry['max_output_tokens'] == 8192
    assert retry['thinking_config'] == {'thinking_level': 'low'}
    assert all('thinking_config' not in config for config in gemini_harness.created_configs)
    assert '잘린 합성' not in str(client.get_conversation_history())
    assert client.send_message('다음 합성 질문')[0] == '다음 답변'
    assert gemini_harness.sdk.send_message_configs[-1] is None
    assert 'thinking_config' not in gemini_harness.created_configs[-1]

@pytest.mark.parametrize('model', [
    'gemini-2.5-flash', 'gemini-synthetic', 'gemini-30-flash', 'gemini-3.1-flash-lite-image', 'gemini-3-unknown',
])
def test_length_recovery_does_not_add_thinking_to_other_models(gemini_harness, model):
    client = gemini_harness.client([gemini_harness.response('', finish_reason='MAX_TOKENS'), valid_envelope_json()], max_tokens=1024)
    client.model_name = model
    client.send_message('합성 질문')
    assert 'thinking_config' not in gemini_harness.sdk.send_message_configs[-1]

def test_format_recovery_keeps_default_thinking(gemini_harness):
    client = gemini_harness.client(['합성 형식 오류', valid_envelope_json()], max_tokens=1024)
    client.model_name = 'gemini-3.8-flash'
    client.send_message('합성 질문')
    assert len(gemini_harness.sdk.send_message_configs) == 2
    assert 'thinking_config' not in gemini_harness.sdk.send_message_configs[-1]
    assert gemini_harness.sdk.send_message_configs[-1]['max_output_tokens'] == 1024

def test_refusal_does_not_trigger_low_thinking_retry(gemini_harness):
    client = gemini_harness.client([gemini_harness.response('', finish_reason='SAFETY')], max_tokens=1024)
    client.model_name = 'gemini-3.8-flash'
    with pytest.raises(ProviderRefusalError):
        client.send_message('합성 질문')
    assert len(gemini_harness.sdk.send_message_configs) == 1

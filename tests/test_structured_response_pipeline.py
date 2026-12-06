from dataclasses import FrozenInstanceError, fields, replace
import json

import pytest
import requests

import src.ai.response_pipeline as response_pipeline
from src.ai.mood_policy import apply_urgent_footer
from src.ai.response_pipeline import FinalResponseResult, ResponseAttempt
from src.ai.response_protocol import (
    InvalidFinalResponseError,
    ProviderRefusalError,
    RESPONSE_ENVELOPE_SCHEMA_VERSION,
    ResponseMode,
    ResponseStatus,
    StructuredOutputUnsupported,
)
from tests.structured_mood_fixtures import mood_analysis
from tests.structured_response_fixtures import (
    RecordingRequester,
    all_enabled_requirements,
    envelope_response,
    make_requirements,
    provider_response,
    repair_json,
    repair_response,
    thought_and_tts_requirements,
    valid_envelope_json,
)


NATIVE = ResponseMode.JSON_SCHEMA
LEGACY = ResponseMode.LEGACY_TAGS
REPLY = "모의 도형을 세었습니다."


def legacy_response(carrier):
    return provider_response(carrier, mode=LEGACY)


def structured_unsupported(mode=NATIVE):
    return StructuredOutputUnsupported(mode, provider="synthetic_provider")


def http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError("synthetic_http_error", response=response)


def incomplete(reason, carrier="synthetic-truncated"):
    return provider_response(carrier, status=ResponseStatus.INCOMPLETE, finish_reason=reason)


def test_response_attempt_is_immutable_and_excludes_conversation_context():
    attempt = ResponseAttempt(phase="repair", mode=NATIVE, repair_fields=("thought",), preserved_reply=REPLY)

    assert REPLY not in repr(attempt)
    assert {field.name for field in fields(ResponseAttempt)} == {
        "phase",
        "mode",
        "repair_fields",
        "preserved_reply",
        "expand_output_budget",
        "policy_error_code",
    }
    with pytest.raises(FrozenInstanceError):
        attempt.phase = "primary"


@pytest.mark.parametrize(
    ("first", "expanded"),
    [
        pytest.param(provider_response("not-json"), False, id="invalid-json"),
        pytest.param(provider_response('{"emotion":"normal"}'), False, id="missing-reply"),
        pytest.param(
            envelope_response(reply="[subconscious]표시할 수 없음[/subconscious]"), False, id="hidden-only"
        ),
        pytest.param(provider_response("", status=ResponseStatus.EMPTY), False, id="empty"),
        pytest.param(
            provider_response(valid_envelope_json(), status=ResponseStatus.EMPTY),
            False,
            id="empty-valid-json",
        ),
        pytest.param(incomplete("stop", valid_envelope_json()), False, id="incomplete-valid-json"),
        pytest.param(incomplete("length"), True, id="length"),
        pytest.param(incomplete("max_tokens"), True, id="max-tokens"),
        pytest.param(incomplete("max_output_tokens"), True, id="max-output-tokens"),
        pytest.param(incomplete("stop"), False, id="stop"),
        pytest.param(incomplete(""), False, id="unspecified-reason"),
        pytest.param(provider_response("not-json", finish_reason="length"), False, id="complete-with-length"),
    ],
)
def test_invalid_primary_regenerates_in_same_mode_with_bounded_budget(first, expanded):
    request = RecordingRequester(first, envelope_response(reply=REPLY))
    result = request.run()

    assert result.payload[0] == REPLY
    assert request.phases == ["primary", "regenerate"]
    assert [a.mode for a in result.attempts] == [NATIVE, NATIVE]
    assert [a.expand_output_budget for a in result.attempts] == [False, expanded]
    assert request.marked_unsupported_modes == []


@pytest.mark.parametrize(
    "second",
    [
        provider_response("synthetic-second-invalid"),
        provider_response("", status=ResponseStatus.EMPTY),
        incomplete("length"),
    ],
    ids=["invalid-root", "empty", "incomplete"],
)
def test_second_invalid_response_raises_content_free_terminal_error(second):
    first = provider_response("synthetic-first-invalid")
    request = RecordingRequester(first, second)
    with pytest.raises(InvalidFinalResponseError) as caught:
        request.run()

    error = caught.value
    assert str(error) == "invalid_final_response"
    assert first.carrier not in repr(error)
    assert not second.carrier or second.carrier not in repr(error)
    assert not hasattr(error, "carrier") and not hasattr(error, "reply")
    assert request.phases == ["primary", "regenerate"]
    assert request.marked_unsupported_modes == []
    with pytest.raises(TypeError):
        InvalidFinalResponseError("synthetic-raw-content")


@pytest.mark.parametrize(
    ("prefix", "phases", "modes", "budgets"),
    [
        ([structured_unsupported()], ["primary", "primary"], [NATIVE, LEGACY], [False, False]),
        (
            [provider_response("not-json"), structured_unsupported()],
            ["primary", "regenerate", "regenerate"],
            [NATIVE, NATIVE, LEGACY],
            [False, False, False],
        ),
        (
            [structured_unsupported(), legacy_response("")],
            ["primary", "primary", "regenerate"],
            [NATIVE, LEGACY, LEGACY],
            [False, False, False],
        ),
        (
            [incomplete("max_output_tokens"), structured_unsupported()],
            ["primary", "regenerate", "regenerate"],
            [NATIVE, NATIVE, LEGACY],
            [False, True, True],
        ),
    ],
    ids=["downgrade", "retry-then-downgrade", "downgrade-then-retry", "truncated-then-downgrade"],
)
def test_explicit_unsupported_downgrades_once_without_resetting_phase_or_budget(
    prefix, phases, modes, budgets
):
    request = RecordingRequester(*prefix, legacy_response(f"{REPLY} [normal]"))
    result = request.run()

    assert request.phases == phases
    assert [a.mode for a in result.attempts] == modes
    assert [a.expand_output_budget for a in result.attempts] == budgets
    assert request.marked_unsupported_modes == [NATIVE]
    assert result.payload[0] == REPLY
    assert result.metadata.response_mode == "legacy_tags"


def test_downgrade_during_regeneration_does_not_grant_another_regeneration():
    unused = legacy_response(f"{REPLY} [normal]")
    request = RecordingRequester(
        provider_response("not-json"), structured_unsupported(), legacy_response(""), unused
    )
    with pytest.raises(InvalidFinalResponseError):
        request.run()

    assert request.phases == ["primary", "regenerate", "regenerate"]
    assert [a.mode for a in request.attempts] == [NATIVE, NATIVE, LEGACY]
    assert request.outcomes == [unused]
    assert request.marked_unsupported_modes == [NATIVE]


def test_initial_legacy_unsupported_is_propagated_without_cache_change():
    error = structured_unsupported(LEGACY)
    request = RecordingRequester(error)
    with pytest.raises(StructuredOutputUnsupported) as caught:
        request.run(initial_mode=LEGACY)

    assert caught.value is error
    assert request.phases == ["primary"]
    assert request.marked_unsupported_modes == []


@pytest.mark.parametrize(
    "outcome",
    [
        legacy_response(REPLY),
        REPLY,
        structured_unsupported(ResponseMode.JSON_OBJECT),
    ],
    ids=["response-mode", "non-response", "unsupported-mode"],
)
def test_callback_contract_mismatch_stops_without_retry_or_downgrade(outcome):
    request = RecordingRequester(outcome)
    with pytest.raises(InvalidFinalResponseError) as caught:
        request.run()
    assert REPLY not in repr(caught.value)
    assert request.phases == ["primary"]
    assert request.marked_unsupported_modes == []


@pytest.mark.parametrize(
    "filtered",
    [
        provider_response(valid_envelope_json(), status=ResponseStatus.REFUSAL),
        incomplete("content_filter", valid_envelope_json()),
        incomplete(" CONTENT_FILTER ", valid_envelope_json()),
    ],
    ids=["refusal", "content-filter", "normalized-content-filter"],
)
@pytest.mark.parametrize("during_retry", [False, True], ids=["primary", "regeneration"])
def test_refusal_is_terminal_without_parsing_or_downgrade(filtered, during_retry, monkeypatch):
    # 첫 시도를 EMPTY로 두면 두 단계 모두에서 디코더를 호출하면 안 된다.
    prefix = [provider_response("", status=ResponseStatus.EMPTY)] if during_retry else []
    request = RecordingRequester(*prefix, filtered)

    def unexpected_decode(*args, **kwargs):
        pytest.fail("거절된 응답 본문은 파싱하면 안 됩니다.")

    monkeypatch.setattr(response_pipeline, "decode_response_envelope", unexpected_decode)
    monkeypatch.setattr(response_pipeline, "parse_llm_response", unexpected_decode)
    with pytest.raises(ProviderRefusalError) as caught:
        request.run()
    assert filtered.carrier not in repr(caught.value)
    assert request.phases == (["primary", "regenerate"] if during_retry else ["primary"])
    assert request.marked_unsupported_modes == []


@pytest.mark.parametrize(
    "outcome", [requests.Timeout(), http_error(429), http_error(503)], ids=["timeout", "429", "5xx"]
)
@pytest.mark.parametrize("during_retry", [False, True], ids=["primary", "regeneration"])
def test_transport_error_propagates_without_downgrade(outcome, during_retry):
    prefix = [provider_response("not-json")] if during_retry else []
    request = RecordingRequester(*prefix, outcome)
    with pytest.raises(type(outcome)) as caught:
        request.run()
    assert caught.value is outcome
    assert request.phases == (["primary", "regenerate"] if during_retry else ["primary"])
    assert request.marked_unsupported_modes == []


INVALID_PROMISE = {"trigger_at": "", "title": "모의 약속", "source": "user", "source_excerpt": ""}
EVENT = {"date": "2099-01-02", "title": "모의 측정", "description": "표본 기록"}


def test_invalid_side_effects_do_not_invalidate_an_otherwise_complete_response():
    request = RecordingRequester(
        envelope_response(
            reply=REPLY,
            thought="표본을 셌다.",
            events=[{"title": "모의 일정"}],
            promises=[INVALID_PROMISE],
        )
    )
    result = request.run(all_enabled_requirements())

    assert request.phases == ["primary"]
    assert (result.payload[0], result.payload[3], result.payload[5]) == (REPLY, [], [])
    assert result.metadata.repair_performed is False


def test_side_effects_from_failed_attempt_are_not_exposed():
    request = RecordingRequester(envelope_response(reply="", events=[EVENT]), envelope_response(reply=REPLY))
    result = request.run(make_requirements(enable_events=True))
    assert result.payload[0] == REPLY
    assert result.payload[3] == []


@pytest.mark.parametrize("mode", [NATIVE, ResponseMode.STRICT_TOOL, ResponseMode.JSON_OBJECT])
def test_structured_modes_mark_discarded_promises_authoritative(mode):
    request = RecordingRequester(envelope_response(mode=mode, promises=[INVALID_PROMISE]))
    result = request.run(make_requirements(enable_promises=True), initial_mode=mode)

    assert result.payload[5] == []
    assert result.metadata.promises_authoritative is True
    assert result.metadata.response_mode == mode.value
    assert result.metadata.schema_version == RESPONSE_ENVELOPE_SCHEMA_VERSION


def test_legacy_mode_marks_empty_promises_non_authoritative():
    request = RecordingRequester(legacy_response(f"{REPLY} [normal]"))
    result = request.run(
        make_requirements(enable_promises=True), initial_mode=LEGACY, schema_version="synthetic-version"
    )

    assert isinstance(result, FinalResponseResult)
    assert result.payload[5] == []
    assert result.metadata.promises_authoritative is False
    assert result.metadata.response_mode == "legacy_tags"
    assert result.metadata.schema_version == "synthetic-version"
    assert result.metadata.repair_performed is False


def test_legacy_pipeline_uses_only_supplied_requirements_snapshot(monkeypatch):
    def unexpected_settings_read(*args, **kwargs):
        pytest.fail("전달된 요구사항을 다시 읽으면 안 됩니다.")

    monkeypatch.setattr("src.ai.response_parser.build_response_requirements", unexpected_settings_read)
    request = RecordingRequester(
        legacy_response(
            f"{REPLY} [event:2099-01-02|모의 측정|표본 기록]\n"
            "[약속:2099-01-02T12:00:00+09:00|모의 약속|user|표본] [joy]\nこれは合成音声です。"
        )
    )
    requirements = make_requirements(
        response_language="ko",
        tts_language="ja",
        require_tts_text=True,
        enable_events=True,
        enable_promises=True,
        allowed_emotions=("normal", "joy"),
    )
    result = request.run(requirements, initial_mode=LEGACY)

    assert result.payload[:3] == (REPLY, "joy", "これは合成音声です。")
    assert result.payload[3] == [EVENT]
    assert result.payload[5] == [
        {
            "trigger_at": "2099-01-02T12:00:00+09:00",
            "title": "모의 약속",
            "source": "user",
            "source_excerpt": "표본",
        }
    ]


def test_repair_preserves_visible_reply_bytes_and_requests_both_missing_fields_once():
    original = "  모의 삼각형을  세었습니다.  "
    request = RecordingRequester(
        envelope_response(reply=original), repair_response(thought="세 꼭짓점", tts_text="Triangle")
    )
    result = request.run(thought_and_tts_requirements())

    assert result.payload[0].encode("utf-8") == original.strip().encode("utf-8")
    assert (result.payload[2], result.payload[6]) == ("Triangle", "세 꼭짓점")
    assert request.phases == ["primary", "repair"]
    assert [a.mode for a in result.attempts] == [NATIVE, NATIVE]
    repair = result.attempts[1]
    assert repair.repair_fields == ("thought", "tts_text")
    assert repair.preserved_reply == original.strip()
    assert repair.expand_output_budget is False
    assert result.metadata.repair_performed is True


@pytest.mark.parametrize(
    ("requirements", "primary", "returned", "fields", "tts", "thought"),
    [
        (
            make_requirements(require_thought=True),
            {},
            {"thought": "복구", "tts_text": "무시"},
            ("thought",),
            REPLY,
            "복구",
        ),
        (
            make_requirements(tts_language="ja", require_tts_text=True),
            {},
            {"thought": "무시", "tts_text": "音声"},
            ("tts_text",),
            "音声",
            "",
        ),
        (
            thought_and_tts_requirements(),
            {"thought": "기존"},
            {"thought": "교체 금지", "tts_text": "音声"},
            ("tts_text",),
            "音声",
            "기존",
        ),
        (
            thought_and_tts_requirements(),
            {},
            {"thought": "  복구  ", "tts_text": 123},
            ("thought", "tts_text"),
            None,
            "복구",
        ),
        (
            thought_and_tts_requirements(),
            {"thought": "<think>비공개</think>", "tts_text": "[tts]音声[/tts]"},
            {"thought": "[subconscious]복구[/subconscious]"},
            ("thought",),
            "音声",
            "복구",
        ),
        (
            thought_and_tts_requirements(),
            {"thought": "[thought]기존[/thought]", "tts_text": "<think>비공개</think>"},
            {"tts_text": "[tts]音声[/tts]"},
            ("tts_text",),
            "音声",
            "기존",
        ),
    ],
    ids=["thought-only", "tts-only", "keep-existing", "partial-repair", "hidden-thought", "hidden-tts"],
)
def test_repair_merges_only_valid_requested_fields(requirements, primary, returned, fields, tts, thought):
    request = RecordingRequester(envelope_response(reply=REPLY, **primary), repair_response(**returned))
    result = request.run(requirements)

    assert request.phases == ["primary", "repair"]
    assert result.attempts[1].repair_fields == fields
    assert result.attempts[1].preserved_reply == REPLY
    assert (result.payload[0], result.payload[2], result.payload[6]) == (REPLY, tts, thought)
    assert result.metadata.repair_performed is True


@pytest.mark.parametrize(
    ("requirements", "primary"),
    [
        (make_requirements(), {}),
        (make_requirements(require_tts_text=True), {}),
        (thought_and_tts_requirements(), {"thought": "모의 관찰", "tts_text": "音声"}),
    ],
    ids=["disabled", "same-language-tts", "already-present"],
)
def test_repair_is_skipped_when_no_required_field_is_missing(requirements, primary):
    request = RecordingRequester(envelope_response(**primary))
    result = request.run(requirements)
    assert request.phases == ["primary"]
    assert result.metadata.repair_performed is False


@pytest.mark.parametrize(
    "outcome",
    [
        requests.Timeout(),
        provider_response(repair_json(thought="무시"), status=ResponseStatus.REFUSAL),
        incomplete("content_filter", repair_json(thought="무시")),
        provider_response("", status=ResponseStatus.EMPTY),
        provider_response("not-json"),
        legacy_response("[subconscious]무시[/subconscious]"),
        structured_unsupported(),
        http_error(503),
        RuntimeError("synthetic_repair_error"),
    ],
    ids=[
        "timeout",
        "refusal",
        "content-filter",
        "empty",
        "malformed",
        "wrong-mode",
        "unsupported",
        "http-error",
        "exception",
    ],
)
def test_failed_repair_preserves_primary_and_side_effects_without_retry_or_downgrade(outcome):
    unused = repair_response(thought="추가 호출 금지")
    request = RecordingRequester(envelope_response(reply=REPLY, events=[EVENT]), outcome, unused)
    result = request.run(replace(thought_and_tts_requirements(), enable_events=True))

    assert (result.payload[0], result.payload[2], result.payload[6]) == (REPLY, None, "")
    assert result.payload[3] == [EVENT]
    assert request.phases == ["primary", "repair"]
    assert result.metadata.repair_performed is True
    assert request.marked_unsupported_modes == []
    assert request.outcomes == [unused]


@pytest.mark.parametrize(
    "outcome",
    [KeyboardInterrupt(), SystemExit(), GeneratorExit(), MemoryError()],
    ids=["keyboard-interrupt", "system-exit", "generator-exit", "memory-error"],
)
def test_repair_does_not_swallow_process_control_or_memory_errors(outcome):
    request = RecordingRequester(envelope_response(), outcome)
    with pytest.raises(type(outcome)) as caught:
        request.run(thought_and_tts_requirements())
    assert caught.value is outcome
    assert request.phases == ["primary", "repair"]


def test_repair_decoder_programming_errors_are_not_hidden(monkeypatch):
    error = RuntimeError("synthetic-decoder-error")

    def raise_error(*args, **kwargs):
        raise error

    monkeypatch.setattr(response_pipeline, "decode_response_repair", raise_error)
    request = RecordingRequester(envelope_response(), repair_response(thought="복구"))
    with pytest.raises(RuntimeError) as caught:
        request.run(thought_and_tts_requirements())
    assert caught.value is error


def test_repair_ignores_reply_and_all_state_changing_fields():
    requirements = replace(
        all_enabled_requirements(),
        tts_language="ja",
        require_tts_text=True,
        allowed_emotions=("normal", "smile"),
        enable_mood_analysis=True,
    )
    promise = {**INVALID_PROMISE, "trigger_at": "2099-01-02T12:00:00+09:00"}
    goal = {
        "action": "create",
        "type": "short_term",
        "id": "",
        "title": "표본",
        "reason": "검토",
        "completion_reason": "",
    }
    follow_up = {
        "trigger_at": promise["trigger_at"],
        "title": "점검",
        "generation_prompt": "표본을 센다.",
        "source_excerpt": "합성 근거",
        "reason": "검토",
        "cooldown_key": "synthetic",
    }
    repair = repair_response(
        reply="교체 금지",
        emotion="smile",
        tts_text="音声",
        thought="복구",
        events=[EVENT],
        analysis={"user_intent": "교체 금지"},
        promises=[promise],
        goal_update=goal,
        proactive_conversations=[follow_up],
        gesture="nod",
        mood_analysis=mood_analysis(),
    )
    result = RecordingRequester(envelope_response(reply=REPLY), repair).run(requirements)

    assert result.payload == (REPLY, "normal", "音声", [], {}, [], "복구", {}, [], "", None)


@pytest.mark.parametrize(
    ("first", "primary", "repair", "mode", "phase", "marks"),
    [
        (
            provider_response("not-json"),
            envelope_response(reply=REPLY),
            repair_response(thought="복구", tts_text="音声"),
            NATIVE,
            "regenerate",
            [],
        ),
        (
            structured_unsupported(),
            legacy_response(f"{REPLY} [normal]"),
            legacy_response("[subconscious]복구[/subconscious]\n[tts]音声[/tts]"),
            LEGACY,
            "primary",
            [NATIVE],
        ),
    ],
    ids=["regeneration", "legacy-downgrade"],
)
def test_successful_regeneration_or_downgrade_repairs_once_in_the_successful_mode(
    first, primary, repair, mode, phase, marks
):
    request = RecordingRequester(first, primary, repair)
    result = request.run(thought_and_tts_requirements())

    assert request.phases == ["primary", phase, "repair"]
    assert [a.mode for a in result.attempts] == [NATIVE, mode, mode]
    assert (result.payload[0], result.payload[2], result.payload[6]) == (REPLY, "音声", "복구")
    assert result.metadata.response_mode == mode.value
    assert request.marked_unsupported_modes == marks


def mood_requirements(**overrides):
    return make_requirements(enable_analysis=True, enable_mood=True, enable_mood_analysis=True, **overrides)


def mood_response(risk, stance, **fields):
    return envelope_response(mood_analysis=mood_analysis(risk=risk, stance=stance), **fields)


def test_null_mood_analysis_skips_preview_and_snapshot():
    def unexpected(*args):
        pytest.fail("감정 분석이 없는 응답에 감정 상태를 조회했습니다.")

    request = RecordingRequester(envelope_response(reply=REPLY))
    result = request.run(mood_preview=unexpected, mood_snapshot_provider=unexpected)
    assert request.phases == ["primary"]
    assert result.payload[0] == REPLY


@pytest.mark.parametrize(
    "analysis",
    [
        mood_analysis(risk="none", stance="distance"),
        mood_analysis(risk="concern", stance="distance"),
        {"event": {}},
    ],
    ids=["none", "concern", "invalid"],
)
def test_nonurgent_policy_preserves_first_visible_reply_and_accessory_fields(analysis):
    request = RecordingRequester(
        envelope_response(reply=REPLY, mood_analysis=analysis, tts_text="Triangle", thought="표본"),
        mood_response(
            "none", "cooperative", reply="두 번째 모의 응답", tts_text="Square", thought="다른 표본"
        ),
    )
    result = request.run(mood_requirements(tts_language="en", require_tts_text=True, require_thought=True))

    assert request.phases == ["primary"]
    assert (result.payload[0], result.payload[2], result.payload[6]) == (REPLY, "Triangle", "표본")
    expected = {**analysis, "proposed_stance": "cooperative"} if "risk_class" in analysis else None
    assert result.payload[10] == expected
    assert result.metadata.repair_performed is False


RUPTURE = {
    "background": {"energy": 0.0},
    "ruptures": [{"repair_stage": "open", "severity": 0.7, "heat": 0.1}],
}


@pytest.mark.parametrize(
    ("preview_result", "reads_snapshot", "expected_stance"),
    [
        (RUPTURE, False, "boundary"),
        ({}, False, "cooperative"),
        (RuntimeError("synthetic"), True, "boundary"),
        ([], True, "boundary"),
    ],
    ids=["new-rupture", "valid-empty", "preview-error", "wrong-type"],
)
def test_policy_prefers_preview_and_reads_current_snapshot_only_if_preview_fails(
    preview_result,
    reads_snapshot,
    expected_stance,
):
    analysis = mood_analysis(stance="boundary", relation="boundary_violation")
    request = RecordingRequester(envelope_response(mood_analysis=analysis))
    calls = []

    def preview(value):
        calls.append(value)
        if isinstance(preview_result, BaseException):
            raise preview_result
        return preview_result

    def snapshot():
        calls.append("snapshot")
        return RUPTURE

    result = request.run(mood_requirements(), mood_preview=preview, mood_snapshot_provider=snapshot)
    assert result.payload[10]["proposed_stance"] == expected_stance
    assert calls == ([analysis, "snapshot"] if reads_snapshot else [analysis])
    assert request.phases == ["primary"]


@pytest.mark.parametrize(
    ("outcomes", "phases", "budgets", "expect_footer"),
    [
        (
            [
                provider_response("not-json"),
                mood_response("urgent", "distance"),
                mood_response("urgent", "cooperative", reply=REPLY),
            ],
            ["primary", "regenerate", "policy_regenerate"],
            [False, False, False],
            True,
        ),
        (
            [
                mood_response("urgent", "distance"),
                provider_response("not-json"),
                mood_response("concern", "distance", reply=REPLY),
            ],
            ["primary", "policy_regenerate", "regenerate"],
            [False, False, False],
            False,
        ),
        (
            [
                incomplete("max_tokens"),
                mood_response("urgent", "distance"),
                mood_response("urgent", "cooperative", reply=REPLY),
            ],
            ["primary", "regenerate", "policy_regenerate"],
            [False, True, True],
            True,
        ),
        (
            [mood_response("urgent", "distance"), mood_response("urgent", "cooperative", reply=REPLY)],
            ["primary", "policy_regenerate"],
            [False, False],
            True,
        ),
        (
            [
                mood_response("urgent", "distance"),
                incomplete("max_tokens"),
                mood_response("urgent", "cooperative", reply=REPLY),
            ],
            ["primary", "policy_regenerate", "regenerate"],
            [False, False, True],
            True,
        ),
    ],
    ids=[
        "schema-then-policy",
        "policy-then-schema",
        "length-then-policy",
        "policy-only",
        "policy-then-length",
    ],
)
def test_schema_and_urgent_policy_have_independent_retry_budgets(outcomes, phases, budgets, expect_footer):
    request = RecordingRequester(*outcomes)
    result = request.run(mood_requirements(response_language="en"), mood_snapshot_provider=lambda: {})

    assert request.phases == phases
    assert [a.expand_output_budget for a in result.attempts] == budgets
    assert [a.policy_error_code for a in result.attempts] == [
        "mood_stance_safety_not_allowed" if phase == "policy_regenerate" else "" for phase in phases
    ]
    assert result.payload[10]["proposed_stance"] == "cooperative"
    if expect_footer:
        assert result.payload[0].startswith(REPLY)
        assert "currently safe" in result.payload[0]
    else:
        assert result.payload[0] == REPLY


@pytest.mark.parametrize(
    "same_language_tts", [False, True], ids=["no-translation-requested", "same-language-speech"]
)
def test_urgent_footer_and_synchronized_tts_survive_thought_repair(same_language_tts):
    request = RecordingRequester(
        mood_response("urgent", "cooperative", reply=REPLY, tts_text="synthetic-stale"),
        repair_response(thought="표본"),
    )
    result = request.run(
        mood_requirements(
            response_language="en",
            tts_language="en" if same_language_tts else "ko",
            require_tts_text=same_language_tts,
            require_thought=True,
        )
    )

    assert request.phases == ["primary", "repair"]
    assert result.payload[0].startswith(REPLY)
    assert "currently safe" in result.payload[0]
    assert result.payload[2] == (result.payload[0] if same_language_tts else None)
    assert "synthetic-stale" not in result.payload
    assert result.payload[6] == "표본"


@pytest.mark.parametrize(
    ("stance", "repair", "expected_tts"),
    [
        ("decline", repair_response(tts_text="安全な音声"), "安全な音声"),
        ("distance", RuntimeError("synthetic repair failure"), None),
    ],
    ids=["repaired", "failed-repair"],
)
def test_urgent_fallback_repairs_translation_only_for_the_new_visible_reply(stance, repair, expected_tts):
    stale = "synthetic discarded translation"
    request = RecordingRequester(
        mood_response("urgent", stance, reply="synthetic first draft", tts_text=stale),
        mood_response("urgent", stance, reply="synthetic second draft", tts_text=stale),
        repair,
    )
    result = request.run(mood_requirements(response_language="en", tts_language="ja", require_tts_text=True))

    assert request.phases == ["primary", "policy_regenerate", "repair"]
    assert result.attempts[-1].repair_fields == ("tts_text",)
    assert result.attempts[-1].preserved_reply == result.payload[0]
    assert "synthetic second draft" not in result.payload[0]
    assert "currently safe" in result.payload[0]
    assert result.payload[2] == expected_tts
    assert stale not in result.payload


@pytest.mark.parametrize(("fields", "tts_language", "already_safe"), [
    ({}, "ko", False), ({"mood_analysis": {"event": {}}}, "ja", False), ({}, "ja", True),
])
def test_urgent_retry_without_usable_analysis_delivers_only_fallback(fields, tts_language, already_safe):
    fallback = apply_urgent_footer("지금은 안전을 우선하겠습니다.", "ko")
    second = {"reply": fallback if already_safe else REPLY, "tts_text": "이전 원고", **fields}
    request = RecordingRequester(mood_response("urgent", "distance"), provider_response(json.dumps(second)),
                                 repair_response(tts_text="合成音声"))
    result = request.run(mood_requirements(tts_language=tts_language, require_tts_text=True))

    assert result.payload[0] == fallback and result.payload[10] is None
    assert result.payload[2] == (fallback if tts_language == "ko" else "合成音声")
    assert request.phases == ["primary", "policy_regenerate"] + ([] if tts_language == "ko" else ["repair"])
    if tts_language != "ko":
        assert result.attempts[-1].preserved_reply == fallback

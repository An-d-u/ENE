from dataclasses import FrozenInstanceError
import json

import pytest

from src.ai.response_envelope import (
    ANALYSIS_FIELDS,
    RESPONSE_ENVELOPE_SCHEMA_NAME,
    RESPONSE_ENVELOPE_V1_SCHEMA,
    RESPONSE_REPAIR_SCHEMA_NAME,
    TOP_LEVEL_FIELDS,
    build_response_requirements,
    decode_response_envelope,
    decode_response_repair,
    get_missing_response_repair_fields,
    get_response_envelope_v1_schema,
    get_response_repair_schema,
    normalize_response_tuple,
)
from src.ai.response_parser import parse_llm_response
from src.ai.response_protocol import ResponseMode
from tests.structured_response_fixtures import (
    all_enabled_requirements,
    make_requirements,
    make_valid_envelope,
    repair_json,
    thought_and_tts_requirements,
    thought_enabled_requirements,
    valid_envelope_json,
)


EVENT = {"date": "2099-08-01", "title": "모의 측정", "description": "표본 설명"}
PROMISE = {
    "trigger_at": "2099-08-01T12:00:00+09:00",
    "title": "모의 약속",
    "source": "user",
    "source_excerpt": "표본 근거",
}
PROACTIVE = {
    "trigger_at": "2099-08-01T12:10:00+09:00",
    "title": "모의 후속 대화",
    "generation_prompt": "도형의 개수를 묻는다.",
    "source_excerpt": "표본 근거",
    "reason": "모의 점검",
    "cooldown_key": "synthetic",
}
GOAL_FIELDS = ("action", "type", "id", "title", "reason", "completion_reason")


def goal(action="none", **fields):
    return {**dict.fromkeys(GOAL_FIELDS, ""), "action": action, **fields}


def decode_fields(requirements=None, **fields):
    return decode_response_envelope(
        valid_envelope_json(**fields), requirements=requirements or make_requirements()
    )


def _schema_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _schema_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _schema_nodes(child)


def test_response_schema_requires_every_object_property_recursively():
    assert RESPONSE_ENVELOPE_SCHEMA_NAME == "ene_response_envelope_v1"
    for node in _schema_nodes(RESPONSE_ENVELOPE_V1_SCHEMA):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
        assert not {"oneOf", "pattern", "minLength"}.intersection(node)
        if isinstance(node.get("type"), list):
            assert "null" not in node["type"]


def test_response_schema_getter_returns_recursively_independent_runtime_copies():
    first = get_response_envelope_v1_schema()
    second = get_response_envelope_v1_schema()
    assert first == second == RESPONSE_ENVELOPE_V1_SCHEMA
    assert first is not second and first["properties"] is not second["properties"]
    assert first["properties"]["analysis"]["properties"] is not second["properties"]["analysis"]["properties"]

    first["required"].pop()
    first["properties"]["analysis"]["properties"]["confidence"]["type"] = "number"
    for unchanged in (second, RESPONSE_ENVELOPE_V1_SCHEMA):
        assert tuple(unchanged["required"]) == TOP_LEVEL_FIELDS
        assert unchanged["properties"]["analysis"]["properties"]["confidence"]["type"] == "string"


def test_response_schema_has_exact_canonical_fields_in_tuple_order():
    properties = RESPONSE_ENVELOPE_V1_SCHEMA["properties"]
    assert tuple(properties) == tuple(RESPONSE_ENVELOPE_V1_SCHEMA["required"]) == TOP_LEVEL_FIELDS
    assert {name: schema.get("type", "anyOf") for name, schema in properties.items()} == {
        "reply": "string",
        "emotion": "string",
        "tts_text": "string",
        "events": "array",
        "analysis": "object",
        "promises": "array",
        "thought": "string",
        "goal_update": "object",
        "proactive_conversations": "array",
        "gesture": "string",
        "mood_analysis": "anyOf",
    }


def test_response_schema_mood_analysis_is_strict_nullable_domain_object():
    mood_schema = RESPONSE_ENVELOPE_V1_SCHEMA["properties"]["mood_analysis"]
    assert mood_schema["anyOf"][1] == {"type": "null"}
    object_schema = mood_schema["anyOf"][0]
    assert tuple(object_schema["properties"]) == ("event", "risk_class", "proposed_stance")
    assert tuple(object_schema["properties"]["event"]["properties"]) == (
        "kind",
        "target_scope",
        "relation_category",
        "intensity",
        "clarity",
        "certainty",
        "controllability",
        "repair_signal",
    )
    assert object_schema["properties"]["event"]["properties"]["intensity"] == {
        "type": "integer",
        "enum": [0, 1, 2, 3],
    }


@pytest.mark.parametrize(
    ("enable_mood_system", "enable_response_analysis", "expected_mood", "expected_analysis"),
    [
        (False, False, False, False),
        (False, True, False, False),
        (True, False, True, False),
        (True, True, True, True),
    ],
)
def test_response_requirements_map_mood_toggle_combinations(
    enable_mood_system, enable_response_analysis, expected_mood, expected_analysis
):
    requirements = build_response_requirements(
        {
            "enable_mood_system": enable_mood_system,
            "enable_response_analysis": enable_response_analysis,
        }
    )
    assert requirements.enable_mood is expected_mood
    assert requirements.enable_mood_analysis is expected_analysis


def _mood_analysis(intensity=2):
    return {
        "event": {
            "kind": "connection",
            "target_scope": "relationship",
            "relation_category": "none",
            "intensity": intensity,
            "clarity": "explicit",
            "certainty": "high",
            "controllability": "medium",
            "repair_signal": "none",
        },
        "risk_class": "none",
        "proposed_stance": "cooperative",
    }


@pytest.mark.parametrize(("enabled", "value"), [(True, _mood_analysis()), (False, None)])
def test_decoder_accepts_mood_analysis_for_current_setting(enabled, value):
    decoded = decode_response_envelope(
        valid_envelope_json(mood_analysis=value),
        requirements=make_requirements(enable_mood=enabled, enable_mood_analysis=enabled),
    )
    assert decoded.payload is not None
    assert decoded.payload[10] == value
    assert decoded.invalid_paths == ()


@pytest.mark.parametrize(
    ("enabled", "mood_fields"),
    [
        (True, {}),
        (True, {"mood_analysis": None}),
        (True, {"mood_analysis": {"event": {}}}),
        (True, {"mood_analysis": {"reason": "금지된 합성 설명"}}),
        (True, {"mood_analysis": {**_mood_analysis(), "event_id": "synthetic-event"}}),
        (True, {"mood_analysis": _mood_analysis(intensity=True)}),
        (False, {"mood_analysis": _mood_analysis()}),
    ],
    ids=("missing", "null", "empty-event", "unknown-field", "extra-field", "bool-intensity", "disabled"),
)
def test_decoder_keeps_reply_and_other_fields_when_mood_analysis_is_unusable(enabled, mood_fields):
    envelope = make_valid_envelope(thought="종이 표본의 각을 세었다.", tts_text="Four paper corners.")
    del envelope["mood_analysis"]
    envelope.update(mood_fields)
    decoded = decode_response_envelope(
        json.dumps(envelope, ensure_ascii=False),
        requirements=make_requirements(
            enable_mood=enabled,
            enable_mood_analysis=enabled,
            require_thought=True,
            tts_language="en",
            require_tts_text=True,
        ),
    )
    assert decoded.payload is not None
    assert decoded.payload[0] == envelope["reply"]
    assert decoded.payload[2] == envelope["tts_text"]
    assert decoded.payload[6] == envelope["thought"]
    assert decoded.payload[10] is None
    assert decoded.invalid_paths == ("mood_analysis",)
    assert decoded.missing_required_fields == ()
    assert decoded.root_error == ""


@pytest.mark.parametrize(
    ("field", "keys"),
    [
        ("events", ("date", "title", "description")),
        ("promises", ("trigger_at", "title", "source", "source_excerpt")),
        (
            "proactive_conversations",
            ("trigger_at", "title", "generation_prompt", "source_excerpt", "reason", "cooldown_key"),
        ),
        ("analysis", ANALYSIS_FIELDS),
        ("goal_update", GOAL_FIELDS),
    ],
)
def test_nested_items_have_exact_ordered_string_fields(field, keys):
    schema = RESPONSE_ENVELOPE_V1_SCHEMA["properties"][field]
    properties = schema.get("items", schema)["properties"]
    assert tuple(properties) == keys
    assert all(item["type"] == "string" for item in properties.values())
    if field == "analysis":
        assert {"confidence", "flags"}.issubset(properties)


def test_response_requirements_are_a_request_scoped_snapshot():
    cooldown_keys = ["quiet-checkin", "task-momentum"]
    settings = {
        "enable_ene_thoughts": True,
        "ui_language": "ko",
        "tts_language": "ja",
        "proactive_available_cooldown_keys": cooldown_keys,
    }
    emotions = ["normal", "smile"]

    requirements = build_response_requirements(settings, available_emotions=emotions)
    settings["enable_ene_thoughts"] = False
    settings["tts_language"] = "ko"
    emotions.append("surprise")
    cooldown_keys.clear()

    assert requirements.require_thought is True
    assert requirements.require_tts_text is True
    assert requirements.allowed_emotions == ("normal", "smile")
    assert requirements.allowed_proactive_cooldown_keys == (
        "quiet-checkin",
        "task-momentum",
    )


@pytest.mark.parametrize("enabled", [False, True], ids=["disabled", "enabled"])
def test_response_requirements_map_all_feature_toggles_and_tts_language(enabled):
    toggles = {
        "enable_ene_thoughts": "require_thought",
        "enable_response_analysis": "enable_analysis",
        "enable_schedule_recognition": "enable_events",
        "enable_conversation_promises": "enable_promises",
        "enable_ene_goals": "enable_goal_update",
        "enable_proactive_conversation": "enable_proactive_conversations",
        "enable_synthetic_gestures": "enable_gesture",
    }
    settings = dict.fromkeys(toggles, enabled)
    settings.update(
        ui_language="ko" if enabled else "en",
        tts_language="ja" if enabled else "same_as_response",
        proactive_available_cooldown_keys=["task-momentum", "quiet-checkin"],
    )
    requirements = build_response_requirements(settings)

    assert requirements.response_language == settings["ui_language"]
    assert requirements.tts_language == ("ja" if enabled else "en")
    assert requirements.require_tts_text is enabled
    for field in toggles.values():
        assert getattr(requirements, field) is enabled, field
    assert requirements.allowed_proactive_cooldown_keys == ("quiet-checkin", "task-momentum")


def test_response_requirements_disable_proactive_when_no_cooldown_key_is_usable():
    requirements = build_response_requirements(
        {
            "enable_proactive_conversation": True,
            "proactive_available_cooldown_keys": ["unknown-key"],
        }
    )

    assert requirements.allowed_proactive_cooldown_keys == ()
    assert requirements.enable_proactive_conversations is False


def test_response_requirements_are_frozen():
    requirements = build_response_requirements({})

    with pytest.raises(FrozenInstanceError):
        requirements.require_thought = False


class _GetSettings:
    def __init__(self, values):
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)


class _ConfigSettings:
    def __init__(self, values):
        self.config = values


class _RaisingGetSettings:
    def __init__(self, values):
        self.config = values

    def get(self, key, default=None):
        raise RuntimeError("합성 설정 저장소 오류")


@pytest.mark.parametrize(
    ("source", "ui", "tts", "key", "settings", "expected"),
    [
        (
            _GetSettings,
            "en",
            "same_as_response",
            "quiet-checkin",
            {"enable_ene_thoughts": False},
            {
                "tts_language": "en",
                "require_tts_text": False,
                "require_thought": False,
                "enable_proactive_conversations": True,
            },
        ),
        (
            _ConfigSettings,
            "ja",
            "ko",
            "task-momentum",
            {"enable_response_analysis": False, "enable_synthetic_gestures": False},
            {
                "tts_language": "ko",
                "require_tts_text": True,
                "enable_analysis": False,
                "enable_gesture": False,
            },
        ),
        (
            _RaisingGetSettings,
            "en",
            "ja",
            "quiet-checkin",
            {"enable_ene_goals": False, "enable_proactive_conversation": False},
            {
                "tts_language": "ja",
                "require_tts_text": True,
                "enable_goal_update": False,
                "enable_proactive_conversations": False,
            },
        ),
    ],
    ids=["get", "config", "config-after-get-error"],
)
def test_response_requirements_accept_supported_settings_sources(source, ui, tts, key, settings, expected):
    requirements = build_response_requirements(
        source(
            {
                **settings,
                "ui_language": ui,
                "tts_language": tts,
                "proactive_available_cooldown_keys": [key],
            }
        )
    )
    assert requirements.response_language == ui
    assert requirements.allowed_proactive_cooldown_keys == (key,)
    for field, value in expected.items():
        assert getattr(requirements, field) == value, field


def test_synthetic_fixture_returns_independent_exact_envelopes():
    first = make_valid_envelope()
    second = make_valid_envelope()

    first["analysis"]["confidence"] = "high"

    assert tuple(first) == TOP_LEVEL_FIELDS
    assert tuple(second) == TOP_LEVEL_FIELDS
    assert second["analysis"]["confidence"] == ""


def test_valid_envelope_maps_to_existing_tuple_order():
    decoded = decode_fields(
        thought_enabled_requirements(), reply="모의 답변", emotion="unknown", thought="표본"
    )
    assert (decoded.payload[0], decoded.payload[1], decoded.payload[6]) == ("모의 답변", "normal", "표본")
    assert len(decoded.payload) == 11
    assert decoded.present_fields == frozenset(TOP_LEVEL_FIELDS)
    assert decoded.has_valid_reply is True


def test_decoder_preserves_reply_and_reports_all_discarded_side_effects():
    decoded = decode_fields(
        all_enabled_requirements(),
        reply="모의 답변",
        thought="표본",
        events=[{**EVENT, "date": "", "extra": "x"}],
        promises=[{**PROMISE, "trigger_at": ""}],
        unknown_root="ignored",
    )
    assert (decoded.payload[0], decoded.payload[3], decoded.payload[5]) == ("모의 답변", [], [])
    assert decoded.invalid_paths == (
        "events[0].<extra>",
        "events[0].date",
        "promises[0].trigger_at",
        "root.<extra>",
    )


@pytest.mark.parametrize(
    ("carrier", "error"),
    [
        ("not-json", "invalid_json"),
        (json.dumps(["합성 값"]), "root_not_object"),
        (valid_envelope_json(reply="   "), "reply_missing_or_invalid"),
        (valid_envelope_json(reply="<think>모의 비공개 값</think>"), "reply_missing_or_invalid"),
    ],
    ids=["invalid-json", "array-root", "blank", "hidden-only"],
)
def test_decoder_rejects_invalid_root_or_invisible_reply(carrier, error):
    decoded = decode_response_envelope(carrier, requirements=make_requirements())
    assert decoded.payload is None and decoded.has_valid_reply is False
    assert decoded.root_error == error
    assert carrier not in decoded.root_error
    if error == "reply_missing_or_invalid":
        assert "reply" in decoded.invalid_paths


def test_decoder_normalizes_disabled_features_and_same_language_tts():
    decoded = decode_fields(
        reply="모의 답변",
        tts_text="무시",
        events=[EVENT],
        analysis={"user_intent": "sample"},
        promises=[PROMISE],
        thought="무시",
        goal_update=goal("create", type="short_term", title="표본", reason="점검"),
        proactive_conversations=[PROACTIVE],
        gesture="nod",
    )
    assert decoded.payload == ("모의 답변", "normal", "모의 답변", [], {}, [], "", {}, [], "", None)
    assert decoded.missing_required_fields == ()


def test_decoder_limits_valid_proactive_items_to_one_even_with_invalid_goal():
    decoded = decode_fields(
        all_enabled_requirements(),
        goal_update=goal("update", type="short_term", title="합성 목표"),
        proactive_conversations=[PROACTIVE, {**PROACTIVE, "title": "두 번째 표본"}],
    )
    assert decoded.payload[7] == {}
    assert decoded.payload[8] == [PROACTIVE]
    assert "goal_update.id" in decoded.invalid_paths
    assert "proactive_conversations[1]" in decoded.invalid_paths


def test_decoder_normalizes_invalid_emotion_and_gesture():
    decoded = decode_fields(
        make_requirements(enable_gesture=True, allowed_emotions=("normal", "smile")),
        emotion="unknown",
        gesture="moonwalk",
    )
    assert (decoded.payload[1], decoded.payload[9]) == ("normal", "")
    assert decoded.invalid_paths == ("emotion", "gesture")


def test_legacy_tuple_uses_the_same_domain_normalizer():
    parsed = parse_llm_response(
        """[ene_goal_update]
action=create
type=short_term
id=
title=합성 목표
reason=
completion_reason=
[/ene_goal_update]
합성 답변 [event:|합성 일정|설명] [gesture:moonwalk]""",
        settings_source={
            "enable_ene_thoughts": False,
            "tts_language": "same_as_response",
        },
        available_emotions={"normal"},
    )

    assert parsed[0] == "합성 답변"
    assert parsed[2] == "합성 답변"
    assert parsed[3] == []
    assert parsed[7] == {}
    assert parsed[9] == ""


def test_decoder_recovers_second_valid_proactive_after_invalid_first():
    decoded = decode_fields(
        all_enabled_requirements(), proactive_conversations=[{**PROACTIVE, "trigger_at": ""}, PROACTIVE]
    )
    assert decoded.payload[8] == [PROACTIVE]
    assert "proactive_conversations[0].trigger_at" in decoded.invalid_paths
    assert "proactive_conversations[1]" not in decoded.invalid_paths


def test_decoder_diagnoses_disabled_field_structure_before_empty_normalization():
    decoded = decode_fields(
        reply="모의 답변",
        tts_text=123,
        events=[{"date": EVENT["date"], "title": EVENT["title"], "extra": "x"}],
        analysis=[],
        promises="invalid",
        thought=["invalid"],
        goal_update=[],
        proactive_conversations={},
        gesture=123,
    )
    assert decoded.payload == ("모의 답변", "normal", "모의 답변", [], {}, [], "", {}, [], "", None)
    assert {
        "analysis",
        "events[0].description",
        "events[0].<extra>",
        "gesture",
        "goal_update",
        "promises",
        "proactive_conversations",
        "thought",
        "tts_text",
    }.issubset(decoded.invalid_paths)


def test_decoder_diagnoses_root_shape_even_when_reply_is_invalid():
    decoded = decode_response_envelope(
        '{"reply":" ","unknown_root":"ignored"}', requirements=make_requirements()
    )
    assert decoded.payload is None
    assert decoded.present_fields == frozenset({"reply"})
    assert decoded.root_error == "reply_missing_or_invalid"
    assert decoded.invalid_paths == tuple(sorted((*TOP_LEVEL_FIELDS, "root.<extra>")))


@pytest.mark.parametrize("constant", ("NaN", "Infinity", "-Infinity"))
def test_decoder_rejects_nonstandard_json_constants(constant):
    carrier = f'{{"reply":"합성 답변","emotion":{constant}}}'

    decoded = decode_response_envelope(carrier, requirements=make_requirements())

    assert decoded.payload is None
    assert decoded.present_fields == frozenset()
    assert decoded.invalid_paths == ()
    assert decoded.root_error == "invalid_json"
    assert constant not in decoded.root_error


def test_decoder_salvages_valid_analysis_values_from_malformed_object():
    analysis = make_valid_envelope()["analysis"]
    analysis["user_emotion"] = 123
    analysis["user_intent"] = " synthetic_valid "
    analysis["flags"] = "   "
    analysis.pop("confidence")
    analysis["unknown"] = "ignored"

    decoded = decode_response_envelope(
        json.dumps(make_valid_envelope(analysis=analysis), ensure_ascii=False),
        requirements=make_requirements(enable_analysis=True),
    )

    assert decoded.payload is not None
    assert decoded.payload[4] == {"user_intent": "synthetic_valid"}
    assert decoded.invalid_paths == (
        "analysis.<extra>",
        "analysis.confidence",
        "analysis.user_emotion",
    )


@pytest.mark.parametrize("error_kind", ["wrong-type", "missing-key", "extra-key"])
@pytest.mark.parametrize(
    ("field", "index", "item", "wrong_key", "optional_key"),
    [
        ("events", 3, EVENT, "date", "description"),
        ("promises", 5, PROMISE, "trigger_at", "source_excerpt"),
        ("proactive_conversations", 8, PROACTIVE, "generation_prompt", "source_excerpt"),
    ],
)
def test_decoder_drops_only_malformed_structured_side_effect_item(
    error_kind, field, index, item, wrong_key, optional_key
):
    invalid = dict(item)
    if error_kind == "wrong-type":
        invalid[wrong_key] = 123
        path = wrong_key
    elif error_kind == "missing-key":
        del invalid[optional_key]
        path = optional_key
    else:
        invalid["extra"] = "ignored"
        path = "<extra>"

    decoded = decode_fields(make_requirements(**{f"enable_{field}": True}), **{field: [invalid, item]})
    assert decoded.payload[index] == [item]
    assert f"{field}[0].{path}" in decoded.invalid_paths


@pytest.mark.parametrize(
    ("candidate", "kept_fields"),
    [
        (goal(), ()),
        (goal("create", type="short_term", title="모의 목표", reason="점검"), GOAL_FIELDS),
        (goal("update", id="synthetic-goal", title="새 표본"), ("action", "id", "title")),
        (goal("update", id="synthetic-goal", reason="새 근거"), ("action", "id", "reason")),
        (goal("complete", id="synthetic-goal", completion_reason="모의 완료"), GOAL_FIELDS),
        (goal("cancel", id="synthetic-goal", completion_reason="모의 취소"), GOAL_FIELDS),
    ],
    ids=["none", "create", "update-title", "update-reason", "complete", "cancel"],
)
def test_decoder_keeps_only_fields_supported_by_each_goal_action(candidate, kept_fields):
    decoded = decode_fields(make_requirements(enable_goal_update=True), goal_update=candidate)
    assert decoded.payload[7] == {key: candidate[key] for key in kept_fields}


@pytest.mark.parametrize(
    ("candidate", "invalid_fields"),
    [
        (goal("create", title="목표", reason="점검"), ("type",)),
        (goal("create", type="short_term", reason="점검"), ("title",)),
        (goal("create", type="short_term", title="목표"), ("reason",)),
        (goal("update", title="새 목표"), ("id",)),
        (goal("update", id="synthetic-goal"), ("title", "reason")),
        (goal("complete", completion_reason="완료"), ("id",)),
        (goal("cancel", completion_reason="취소"), ("id",)),
        (goal("create", type="unsupported", title="목표", reason="점검"), ("type",)),
        (goal("unsupported"), ("action",)),
    ],
    ids=[
        "create-type",
        "create-title",
        "create-reason",
        "update-id",
        "update-empty",
        "complete-id",
        "cancel-id",
        "unknown-type",
        "unknown-action",
    ],
)
def test_decoder_rejects_invalid_goal_actions(candidate, invalid_fields):
    decoded = decode_fields(make_requirements(enable_goal_update=True), goal_update=candidate)
    assert decoded.payload[7] == {}
    assert {f"goal_update.{field}" for field in invalid_fields}.issubset(decoded.invalid_paths)


def test_decoder_rejects_proactive_item_with_unavailable_cooldown_key():
    decoded = decode_fields(
        make_requirements(enable_proactive_conversations=True),
        proactive_conversations=[{**PROACTIVE, "cooldown_key": "unavailable"}],
    )
    assert decoded.payload[8] == []
    assert decoded.invalid_paths == ("proactive_conversations[0].cooldown_key",)


def test_structured_and_legacy_events_treat_missing_optional_key_differently():
    item = {"date": EVENT["date"], "title": EVENT["title"]}
    requirements = make_requirements(enable_events=True)
    structured = decode_fields(requirements, events=[item])
    legacy = normalize_response_tuple(
        ("답변", "normal", "", [item], {}, [], "", {}, [], "", None), requirements=requirements
    )

    assert structured.payload[3] == []
    assert structured.invalid_paths == ("events[0].description",)
    assert legacy[3] == [{**item, "description": ""}]


def test_structured_and_legacy_none_goal_keep_compatibility_forms():
    structured = decode_response_envelope(
        json.dumps(make_valid_envelope(), ensure_ascii=False),
        requirements=make_requirements(enable_goal_update=True),
    )
    legacy = parse_llm_response(
        """[ene_goal_update]
action=none
[/ene_goal_update]
합성 답변""",
        settings_source={
            "enable_ene_goals": True,
            "enable_ene_thoughts": False,
            "tts_language": "same_as_response",
        },
        available_emotions={"normal"},
    )

    assert structured.payload is not None
    assert structured.payload[7] == {}
    assert legacy[7] == {"action": "none"}


def test_decoder_redacts_unknown_key_names_from_all_result_diagnostics():
    root_key, item_key, analysis_key = "synthetic-root", "synthetic-item", "synthetic-analysis"
    analysis = {**make_valid_envelope()["analysis"], analysis_key: "ignored"}
    decoded = decode_fields(
        all_enabled_requirements(),
        events=[{**EVENT, item_key: "ignored"}],
        analysis=analysis,
        **{root_key: "ignored"},
    )

    for unknown in (root_key, item_key, analysis_key):
        assert all(unknown not in path for path in decoded.invalid_paths)
        assert unknown not in decoded.root_error
        assert unknown not in repr(decoded)
    assert {"root.<extra>", "events[0].<extra>", "analysis.<extra>"}.issubset(decoded.invalid_paths)


def test_legacy_parser_recovers_second_valid_proactive_after_invalid_cooldown():
    def block(item):
        body = "\n".join(f"{key}={value}" for key, value in item.items())
        return f"[proactive_conversation]\n{body}\n[/proactive_conversation]"

    final = {**PROACTIVE, "cooldown_key": "short-followup"}
    discarded = {**PROACTIVE, "cooldown_key": "unavailable", "title": "폐기할 모의 대화"}
    parsed = parse_llm_response(
        f"모의 답변\n{block(discarded)}\n{block(final)}",
        settings_source={
            "enable_proactive_conversation": True,
            "proactive_available_cooldown_keys": ["short-followup"],
        },
        available_emotions={"normal"},
    )
    assert parsed[8] == [final]


def test_decoder_maps_recursion_error_to_content_free_invalid_json(monkeypatch):
    carrier = "synthetic-deep-carrier"
    exception_detail = "synthetic-recursion-detail"

    def raise_recursion_error(*_args, **_kwargs):
        raise RecursionError(exception_detail)

    monkeypatch.setattr("src.ai.response_envelope.json.loads", raise_recursion_error)

    decoded = decode_response_envelope(carrier, requirements=make_requirements())

    assert decoded.payload is None
    assert decoded.present_fields == frozenset()
    assert decoded.missing_required_fields == ()
    assert decoded.invalid_paths == ()
    assert decoded.root_error == "invalid_json"
    assert carrier not in repr(decoded)
    assert exception_detail not in repr(decoded)


def test_repair_schema_canonicalizes_requested_fields_and_rejects_unknowns():
    schema = get_response_repair_schema(("tts_text", "thought", "tts_text"))
    assert RESPONSE_REPAIR_SCHEMA_NAME == "ene_response_repair_v1"
    assert schema["required"] == list(schema["properties"]) == ["thought", "tts_text"]
    assert schema["additionalProperties"] is False
    for invalid_fields in ((), ("unknown",), ("",), "thought", (None,)):
        with pytest.raises(ValueError, match="repair fields"):
            get_response_repair_schema(invalid_fields)


def test_enabled_missing_thought_and_translation_are_the_only_repair_fields():
    requirements = thought_and_tts_requirements()
    decoded = decode_fields(requirements, thought="", tts_text="")
    assert decoded.missing_required_fields == ("thought", "tts_text")
    assert get_missing_response_repair_fields(decoded.payload, requirements=requirements) == (
        "thought",
        "tts_text",
    )
    assert get_missing_response_repair_fields(decoded.payload, requirements=make_requirements()) == ()


def test_structured_repair_decoder_salvages_requested_nonempty_strings_only():
    carrier = repair_json(thought="  표본  ", tts_text=123, reply="무시", events=[EVENT])
    decoded = decode_response_repair(carrier, mode=ResponseMode.JSON_SCHEMA, fields=("thought", "tts_text"))
    assert decoded == {"thought": "표본"}


@pytest.mark.parametrize("carrier", ["synthetic-not-json", "[]", "null", '{"thought":"  "}', None])
def test_structured_repair_decoder_rejects_malformed_carriers(carrier):
    assert decode_response_repair(carrier, mode=ResponseMode.JSON_OBJECT, fields=("thought",)) == {}


def legacy_repair(carrier, fields=("thought", "tts_text")):
    return decode_response_repair(carrier, mode=ResponseMode.LEGACY_TAGS, fields=fields)


def test_legacy_repair_decoder_extracts_only_requested_closed_blocks():
    carrier = (
        "[thought]  표본  [/thought]\n[tts]Speech[/tts]\n"
        "[event:2099-01-01|모의 일정|]\n[ene_goal_update]\naction=create\n[/ene_goal_update]"
    )
    assert legacy_repair(carrier) == {"thought": "표본", "tts_text": "Speech"}
    assert legacy_repair(carrier, ("thought",)) == {"thought": "표본"}


@pytest.mark.parametrize(
    ("mode", "fields", "message"),
    [
        ("synthetic-mode", ("thought",), "response mode"),
        (ResponseMode.JSON_SCHEMA, ("reply",), "repair fields"),
    ],
)
def test_repair_decoder_rejects_unknown_mode_and_field_contracts(mode, fields, message):
    with pytest.raises(ValueError, match=message):
        decode_response_repair("{}", mode=mode, fields=fields)


@pytest.mark.parametrize(
    "carrier",
    [
        "[thought]닫히지 않은 생각\n[tts]음성[/tts]",
        "thought: 라벨로 위장한 합성 생각\n나머지 합성 텍스트",
        "[thought]바깥 합성 생각 [tts]중첩 음성[/tts][/thought]",
        "[thought]교차 합성 생각[/tts]",
        "<think>[thought]숨겨진 합성 생각[/thought]</think>",
        '<think data-synthetic="1">\n[thought]숨겨진 합성 생각[/thought]\n[tts]Hidden synthetic speech[/tts]',
    ],
    ids=["unclosed", "plain-label", "nested", "cross-family", "think-block", "unclosed-think-tail"],
)
def test_legacy_repair_rejects_hidden_and_malformed_blocks(carrier):
    assert legacy_repair(carrier) == {}


@pytest.mark.parametrize(
    ("opening", "closing", "valid"),
    [
        ("thought", "subconscious", False),
        ("ene_thought", "inner_thought", False),
        ("생각", "속마음", False),
        ("에네생각", "에네 생각", False),
        ("subconscious", "SUBCONSCIOUS", True),
        (" thought ", " THOUGHT ", True),
        ("ene_thought", "ENE_THOUGHT", True),
        ("inner_thought", "INNER_THOUGHT", True),
        ("생각", "생각", True),
        ("속마음", "속마음", True),
        ("에네생각", "에네생각", True),
        ("에네   생각", "에네 생각", True),
    ],
)
def test_legacy_thought_block_requires_matching_alias(opening, closing, valid):
    result = legacy_repair(f"[{opening}]표본[/{closing}]", ("thought",))
    assert result == ({"thought": "표본"} if valid else {})


@pytest.mark.parametrize(
    "carrier",
    [
        "<think>[thought]비공개[/thought]</think>\n[thought]첫 유효 반응[/thought]",
        (
            "[thought]무시[/subconscious]\n[ene_thought]첫 유효 반응[/ene_thought]\n[thought]두 번째 반응[/thought]"
        ),
    ],
    ids=["closed-think", "mismatched-then-repeated"],
)
def test_legacy_repair_uses_first_visible_valid_block(carrier):
    assert legacy_repair(carrier, ("thought",)) == {"thought": "첫 유효 반응"}


def test_native_envelope_sanitizes_legacy_wrapped_accessory_text():
    decoded = decode_response_envelope(
        valid_envelope_json(
            reply="[normal] Visible synthetic reply",
            thought="[subconscious] Public synthetic reaction [/subconscious]",
            tts_text="[tts]Synthetic translated speech[/tts]",
        ),
        requirements=thought_and_tts_requirements(),
    )

    assert decoded.payload is not None
    assert decoded.payload[0] == "Visible synthetic reply"
    assert decoded.payload[2] == "Synthetic translated speech"
    assert decoded.payload[6] == "Public synthetic reaction"
    assert decoded.missing_required_fields == ()


def test_native_same_language_tts_reuses_the_sanitized_visible_reply():
    visible = "도면 [12]와 [normal](#model)을 함께 표시합니다."
    decoded = decode_response_envelope(
        valid_envelope_json(
            reply=f"[CALM.V2+] {visible} [normal]",
            tts_text="[tts]Unused synthetic speech[/tts]",
        ),
        requirements=make_requirements(allowed_emotions=("normal", "calm.v2+")),
    )

    assert decoded.payload is not None
    assert decoded.payload[0] == visible
    assert decoded.payload[2] == visible


def test_native_tts_preserves_legitimate_bracketed_plain_content():
    spoken_text = "Press [Enter] to continue the synthetic flow."
    decoded = decode_response_envelope(
        valid_envelope_json(tts_text=spoken_text),
        requirements=make_requirements(
            tts_language="en",
            require_tts_text=True,
        ),
    )

    assert decoded.payload is not None
    assert decoded.payload[2] == spoken_text

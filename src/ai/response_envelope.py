"""공급자 중립 구조화 응답 스키마와 요청 시점 요구사항."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from .analysis_prompt import (
    is_conversation_promise_enabled,
    is_response_analysis_enabled,
    is_schedule_recognition_enabled,
)
from .goal_prompt import is_goal_prompt_enabled
from .mood_engine import (
    CERTAINTIES,
    CLARITIES,
    CONTROLLABILITIES,
    EVENT_KINDS,
    RELATION_CATEGORIES,
    REPAIR_SIGNALS,
    TARGET_SCOPES,
)
from .prompt_language import resolve_prompt_language, resolve_tts_language
from .response_cleanup import (
    THOUGHT_TAG_ALIASES,
    extract_tts_metadata,
    sanitize_reserved_control_blocks,
    sanitize_spoken_response_text,
    sanitize_visible_response_text,
    sanitize_visible_thought_text,
)
from .response_contract import (
    canonicalize_response_repair_fields,
    get_available_proactive_cooldown_keys,
    is_proactive_conversation_enabled,
    is_synthetic_gesture_enabled,
)
from .response_protocol import ResponseMode
from .thought_prompt import is_thought_prompt_enabled


RESPONSE_ENVELOPE_SCHEMA_NAME = "ene_response_envelope_v1"
TOP_LEVEL_FIELDS = (
    "reply",
    "emotion",
    "tts_text",
    "events",
    "analysis",
    "promises",
    "thought",
    "goal_update",
    "proactive_conversations",
    "gesture",
    "mood_analysis",
)
ANALYSIS_FIELDS = (
    "user_emotion",
    "user_intent",
    "interaction_effect",
    "bond_delta_hint",
    "stress_delta_hint",
    "energy_delta_hint",
    "valence_delta_hint",
    "confidence",
    "flags",
)
MOOD_EVENT_FIELDS = (
    "kind", "target_scope", "relation_category", "intensity", "clarity",
    "certainty", "controllability", "repair_signal",
)
RISK_CLASSES = ("none", "concern", "urgent")
PROPOSED_STANCES = (
    "proactive", "cooperative", "brief", "limited", "distance", "decline", "boundary",
)


def _string_fields(field_names: Iterable[str]) -> dict[str, dict[str, str]]:
    return {field_name: {"type": "string"} for field_name in field_names}


def _strict_object(properties: dict[str, dict]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_RESPONSE_ENVELOPE_V1_SCHEMA_TEMPLATE = _strict_object(
    {
        "reply": {"type": "string"},
        "emotion": {"type": "string"},
        "tts_text": {"type": "string"},
        "events": {
            "type": "array",
            "items": _strict_object(_string_fields(("date", "title", "description"))),
        },
        "analysis": _strict_object(_string_fields(ANALYSIS_FIELDS)),
        "promises": {
            "type": "array",
            "items": _strict_object(
                _string_fields(("trigger_at", "title", "source", "source_excerpt"))
            ),
        },
        "thought": {"type": "string"},
        "goal_update": _strict_object(
            _string_fields(
                ("action", "type", "id", "title", "reason", "completion_reason")
            )
        ),
        "proactive_conversations": {
            "type": "array",
            "items": _strict_object(
                _string_fields(
                    (
                        "trigger_at",
                        "title",
                        "generation_prompt",
                        "source_excerpt",
                        "reason",
                        "cooldown_key",
                    )
                )
            ),
        },
        "gesture": {"type": "string"},
        "mood_analysis": {
            "anyOf": [
                _strict_object(
                    {
                        "event": _strict_object(
                            {
                                "kind": {"type": "string", "enum": list(EVENT_KINDS)},
                                "target_scope": {"type": "string", "enum": list(TARGET_SCOPES)},
                                "relation_category": {"type": "string", "enum": list(RELATION_CATEGORIES)},
                                "intensity": {"type": "integer", "enum": [0, 1, 2, 3]},
                                "clarity": {"type": "string", "enum": list(CLARITIES)},
                                "certainty": {"type": "string", "enum": list(CERTAINTIES)},
                                "controllability": {"type": "string", "enum": list(CONTROLLABILITIES)},
                                "repair_signal": {"type": "string", "enum": list(REPAIR_SIGNALS)},
                            }
                        ),
                        "risk_class": {"type": "string", "enum": list(RISK_CLASSES)},
                        "proposed_stance": {"type": "string", "enum": list(PROPOSED_STANCES)},
                    }
                ),
                {"type": "null"},
            ]
        },
    }
)

RESPONSE_ENVELOPE_V1_SCHEMA = deepcopy(_RESPONSE_ENVELOPE_V1_SCHEMA_TEMPLATE)


def get_response_envelope_v1_schema() -> dict:
    """런타임 어댑터가 공유 상태를 오염시키지 않도록 새 스키마 복사본을 반환한다."""
    return deepcopy(_RESPONSE_ENVELOPE_V1_SCHEMA_TEMPLATE)


@dataclass(frozen=True)
class ResponseRequirements:
    response_language: str
    tts_language: str
    require_thought: bool
    require_tts_text: bool
    enable_analysis: bool
    enable_mood: bool
    enable_mood_analysis: bool
    enable_events: bool
    enable_promises: bool
    enable_goal_update: bool
    enable_proactive_conversations: bool
    enable_gesture: bool
    allowed_emotions: tuple[str, ...]
    allowed_proactive_cooldown_keys: tuple[str, ...]


def _normalize_emotions(available_emotions: Iterable[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for emotion in available_emotions:
        value = str(emotion or "").strip().lower()
        if value and value not in seen:
            normalized.append(value)
            seen.add(value)
    return tuple(normalized or ("normal",))


def build_response_requirements(
    settings_source: object | None,
    available_emotions: Iterable[str] = ("normal",),
) -> ResponseRequirements:
    """현재 요청에 사용할 응답 요구사항을 불변 값으로 고정한다."""
    response_language = resolve_prompt_language(settings_source=settings_source)
    tts_language = resolve_tts_language(
        settings_source=settings_source,
        response_language=response_language,
    )
    cooldown_keys = tuple(get_available_proactive_cooldown_keys(settings_source))

    enable_analysis = is_response_analysis_enabled(settings_source)
    enable_mood = _read_mood_setting(settings_source)
    return ResponseRequirements(
        response_language=response_language,
        tts_language=tts_language,
        require_thought=is_thought_prompt_enabled(settings_source),
        require_tts_text=tts_language != response_language,
        enable_analysis=enable_analysis,
        enable_mood=enable_mood,
        enable_mood_analysis=enable_mood and enable_analysis,
        enable_events=is_schedule_recognition_enabled(settings_source),
        enable_promises=is_conversation_promise_enabled(settings_source),
        enable_goal_update=is_goal_prompt_enabled(settings_source),
        enable_proactive_conversations=(
            is_proactive_conversation_enabled(settings_source) and bool(cooldown_keys)
        ),
        enable_gesture=is_synthetic_gesture_enabled(settings_source),
        allowed_emotions=_normalize_emotions(available_emotions),
        allowed_proactive_cooldown_keys=cooldown_keys,
    )

EVENT_FIELDS = ("date", "title", "description")
PROMISE_FIELDS = ("trigger_at", "title", "source", "source_excerpt")
GOAL_UPDATE_FIELDS = (
    "action",
    "type",
    "id",
    "title",
    "reason",
    "completion_reason",
)
PROACTIVE_CONVERSATION_FIELDS = (
    "trigger_at",
    "title",
    "generation_prompt",
    "source_excerpt",
    "reason",
    "cooldown_key",
)
ALLOWED_GESTURES = ("nod", "bow", "shake", "surprise", "tilt", "sway")


def _read_mood_setting(settings_source: object | None) -> bool:
    getter = getattr(settings_source, "get", None)
    if callable(getter):
        try:
            return bool(getter("enable_mood_system", True))
        except Exception:
            pass
    config = getattr(settings_source, "config", None)
    return bool(config.get("enable_mood_system", True)) if isinstance(config, dict) else True


LLM_RESPONSE_TUPLE = tuple[
    str,
    str,
    str | None,
    list[dict],
    dict[str, str],
    list[dict],
    str,
    dict[str, str],
    list[dict],
    str,
    dict[str, object] | None,
]


def neutral_mood_analysis() -> dict[str, object]:
    return {
        "event": {
            "kind": "neutral", "target_scope": "unknown", "relation_category": "none",
            "intensity": 0, "clarity": "ambiguous", "certainty": "low",
            "controllability": "low", "repair_signal": "none",
        },
        "risk_class": "none",
        "proposed_stance": "cooperative",
    }


def _normalize_mood_analysis(
    value: object,
    requirements: ResponseRequirements,
) -> tuple[dict[str, object] | None, bool]:
    if not requirements.enable_mood_analysis:
        return (None, value is not None)
    if not isinstance(value, dict) or set(value) != {"event", "risk_class", "proposed_stance"}:
        return None, True
    event = value.get("event")
    if not isinstance(event, dict) or set(event) != set(MOOD_EVENT_FIELDS):
        return None, True
    intensity = event.get("intensity")
    valid = (
        event.get("kind") in EVENT_KINDS
        and event.get("target_scope") in TARGET_SCOPES
        and event.get("relation_category") in RELATION_CATEGORIES
        and type(intensity) is int and intensity in (0, 1, 2, 3)
        and event.get("clarity") in CLARITIES
        and event.get("certainty") in CERTAINTIES
        and event.get("controllability") in CONTROLLABILITIES
        and event.get("repair_signal") in REPAIR_SIGNALS
        and value.get("risk_class") in RISK_CLASSES
        and value.get("proposed_stance") in PROPOSED_STANCES
    )
    if not valid:
        return None, True
    return {
        "event": {field: event[field] for field in MOOD_EVENT_FIELDS},
        "risk_class": value["risk_class"],
        "proposed_stance": value["proposed_stance"],
    }, False


def has_valid_response_payload(payload: LLM_RESPONSE_TUPLE | None) -> bool:
    """응답 튜플에 사용자에게 표시할 유효한 답변이 있는지 확인한다."""
    return payload is not None and bool(payload[0].strip())


@dataclass(frozen=True)
class ResponseEnvelopeDecodeResult:
    payload: LLM_RESPONSE_TUPLE | None
    present_fields: frozenset[str]
    missing_required_fields: tuple[str, ...]
    invalid_paths: tuple[str, ...]
    root_error: str = ""

    @property
    def has_valid_reply(self) -> bool:
        return has_valid_response_payload(self.payload)


def _add_invalid(invalid_paths: list[str], path: str) -> None:
    invalid_paths.append(path)


def _normalize_string(value: object, path: str, invalid_paths: list[str]) -> str:
    if not isinstance(value, str):
        _add_invalid(invalid_paths, path)
        return ""
    return value.strip()


def _normalize_object_item(
    value: object,
    *,
    path: str,
    field_names: tuple[str, ...],
    invalid_paths: list[str],
    exact: bool,
) -> tuple[dict[str, str], bool] | None:
    if not isinstance(value, dict):
        _add_invalid(invalid_paths, path)
        return None

    structural_error = False
    allowed = set(field_names)
    if exact:
        for field_name in field_names:
            if field_name not in value:
                _add_invalid(invalid_paths, f"{path}.{field_name}")
                structural_error = True
        if set(value) - allowed:
            _add_invalid(invalid_paths, f"{path}.<extra>")
            structural_error = True

    cleaned: dict[str, str] = {}
    for field_name in field_names:
        if field_name not in value:
            cleaned[field_name] = ""
            continue
        field_value = value[field_name]
        if not isinstance(field_value, str):
            _add_invalid(invalid_paths, f"{path}.{field_name}")
            cleaned[field_name] = ""
            structural_error = True
            continue
        cleaned[field_name] = field_value.strip()
    return cleaned, structural_error


def _normalize_side_effect_items(
    value: object,
    *,
    path: str,
    field_names: tuple[str, ...],
    required_nonempty: tuple[str, ...],
    invalid_paths: list[str],
    exact: bool,
) -> list[tuple[int, dict[str, str]]]:
    if not isinstance(value, list):
        _add_invalid(invalid_paths, path)
        return []

    normalized: list[tuple[int, dict[str, str]]] = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        result = _normalize_object_item(
            item,
            path=item_path,
            field_names=field_names,
            invalid_paths=invalid_paths,
            exact=exact,
        )
        if result is None:
            continue
        cleaned, structural_error = result
        missing = [field_name for field_name in required_nonempty if not cleaned[field_name]]
        for field_name in missing:
            _add_invalid(invalid_paths, f"{item_path}.{field_name}")
        if not structural_error and not missing:
            normalized.append((index, cleaned))
    return normalized


def _normalize_analysis(
    value: object,
    invalid_paths: list[str],
    *,
    exact: bool,
) -> dict[str, str]:
    if not isinstance(value, dict):
        _add_invalid(invalid_paths, "analysis")
        return {}

    normalized: dict[str, str] = {}
    allowed = set(ANALYSIS_FIELDS)
    if exact:
        for field_name in ANALYSIS_FIELDS:
            if field_name not in value:
                _add_invalid(invalid_paths, f"analysis.{field_name}")
        if set(value) - allowed:
            _add_invalid(invalid_paths, "analysis.<extra>")

    for field_name in ANALYSIS_FIELDS:
        if field_name not in value:
            continue
        field_value = value[field_name]
        if not isinstance(field_value, str):
            _add_invalid(invalid_paths, f"analysis.{field_name}")
            continue
        cleaned = field_value.strip()
        if cleaned:
            normalized[field_name] = cleaned
    return normalized


def _normalize_goal_update(
    value: object,
    invalid_paths: list[str],
    *,
    preserve_none: bool,
    exact: bool,
) -> dict[str, str]:
    if value in ({}, None) and not exact:
        return {}
    result = _normalize_object_item(
        value,
        path="goal_update",
        field_names=GOAL_UPDATE_FIELDS,
        invalid_paths=invalid_paths,
        exact=exact,
    )
    if result is None:
        return {}
    cleaned, structural_error = result
    if structural_error:
        return {}

    action = cleaned["action"].lower()
    cleaned["action"] = action
    if action not in {"none", "create", "update", "complete", "cancel"}:
        _add_invalid(invalid_paths, "goal_update.action")
        return {}

    goal_type = cleaned["type"].lower()
    cleaned["type"] = goal_type
    if goal_type not in {"", "short_term", "long_term"}:
        _add_invalid(invalid_paths, "goal_update.type")
        return {}

    if action == "none":
        return {"action": "none"} if preserve_none else {}
    if action == "create":
        missing = [name for name in ("type", "title", "reason") if not cleaned[name]]
    elif action == "update":
        missing = [] if cleaned["id"] else ["id"]
        if not cleaned["title"] and not cleaned["reason"]:
            missing.extend(("title", "reason"))
    else:
        missing = [] if cleaned["id"] else ["id"]

    for field_name in missing:
        _add_invalid(invalid_paths, f"goal_update.{field_name}")
    if missing:
        return {}
    if action == "update":
        normalized_update = {"action": action, "id": cleaned["id"]}
        normalized_update.update(
            {
                field_name: cleaned[field_name]
                for field_name in ("title", "reason")
                if cleaned[field_name]
            }
        )
        return normalized_update
    return cleaned


def _normalize_proactive_items(
    value: object,
    invalid_paths: list[str],
    allowed_cooldown_keys: tuple[str, ...],
    *,
    exact: bool,
) -> list[dict[str, str]]:
    candidates = _normalize_side_effect_items(
        value,
        path="proactive_conversations",
        field_names=PROACTIVE_CONVERSATION_FIELDS,
        required_nonempty=("trigger_at", "title", "generation_prompt", "cooldown_key"),
        invalid_paths=invalid_paths,
        exact=exact,
    )
    normalized: list[dict[str, str]] = []
    allowed = set(allowed_cooldown_keys)
    for index, item in candidates:
        item_path = f"proactive_conversations[{index}]"
        if item["cooldown_key"] not in allowed:
            _add_invalid(invalid_paths, f"{item_path}.cooldown_key")
            continue
        if normalized:
            _add_invalid(invalid_paths, item_path)
            continue
        normalized.append(item)
    return normalized


def _normalize_response_tuple(
    payload: Sequence[object],
    requirements: ResponseRequirements,
    invalid_paths: list[str],
    *,
    preserve_none_goal: bool,
    exact_objects: bool,
) -> LLM_RESPONSE_TUPLE:
    if len(payload) != 11:
        raise ValueError("invalid_response_tuple")

    normalized_reply = _normalize_string(payload[0], "reply", invalid_paths)
    reply = (
        sanitize_visible_response_text(normalized_reply, requirements.allowed_emotions)
        if exact_objects
        else normalized_reply
    )
    emotion = _normalize_string(payload[1], "emotion", invalid_paths).lower()
    allowed_emotions = {item.lower() for item in requirements.allowed_emotions}
    if not emotion or emotion not in allowed_emotions:
        _add_invalid(invalid_paths, "emotion")
        emotion = "normal"

    raw_tts_text = payload[2]
    normalized_tts = (
        _normalize_string(raw_tts_text, "tts_text", invalid_paths)
        if exact_objects or requirements.tts_language != requirements.response_language
        else ""
    )
    if exact_objects:
        normalized_tts = sanitize_spoken_response_text(normalized_tts)
    tts_text: str | None = (
        reply
        if requirements.tts_language == requirements.response_language
        else normalized_tts or None
    )

    event_candidates = (
        _normalize_side_effect_items(
            payload[3],
            path="events",
            field_names=EVENT_FIELDS,
            required_nonempty=("date", "title"),
            invalid_paths=invalid_paths,
            exact=exact_objects,
        )
        if exact_objects or requirements.enable_events
        else []
    )
    events = [item for _index, item in event_candidates] if requirements.enable_events else []

    normalized_analysis = (
        _normalize_analysis(payload[4], invalid_paths, exact=exact_objects)
        if exact_objects or requirements.enable_analysis
        else {}
    )
    analysis = normalized_analysis if requirements.enable_analysis else {}

    promise_candidates = (
        _normalize_side_effect_items(
            payload[5],
            path="promises",
            field_names=PROMISE_FIELDS,
            required_nonempty=("trigger_at", "title"),
            invalid_paths=invalid_paths,
            exact=exact_objects,
        )
        if exact_objects or requirements.enable_promises
        else []
    )
    promises = (
        [item for _index, item in promise_candidates]
        if requirements.enable_promises
        else []
    )

    normalized_thought = (
        _normalize_string(payload[6], "thought", invalid_paths)
        if exact_objects or requirements.require_thought
        else ""
    )
    if exact_objects:
        normalized_thought = sanitize_visible_thought_text(normalized_thought)
    thought = normalized_thought if requirements.require_thought else ""

    normalized_goal_update = (
        _normalize_goal_update(
            payload[7],
            invalid_paths,
            preserve_none=preserve_none_goal,
            exact=exact_objects,
        )
        if exact_objects or requirements.enable_goal_update
        else {}
    )
    goal_update = normalized_goal_update if requirements.enable_goal_update else {}

    normalized_proactive = (
        _normalize_proactive_items(
            payload[8],
            invalid_paths,
            requirements.allowed_proactive_cooldown_keys,
            exact=exact_objects,
        )
        if exact_objects or requirements.enable_proactive_conversations
        else []
    )
    proactive_conversations = (
        normalized_proactive if requirements.enable_proactive_conversations else []
    )

    gesture_candidate = (
        _normalize_string(payload[9], "gesture", invalid_paths).lower()
        if exact_objects or requirements.enable_gesture
        else ""
    )
    if gesture_candidate and gesture_candidate not in ALLOWED_GESTURES:
        _add_invalid(invalid_paths, "gesture")
    gesture = (
        gesture_candidate
        if requirements.enable_gesture and gesture_candidate in ALLOWED_GESTURES
        else ""
    )
    mood_analysis, mood_fatal = _normalize_mood_analysis(payload[10], requirements)
    if mood_fatal:
        _add_invalid(invalid_paths, "mood_analysis")
    return (
        reply,
        emotion,
        tts_text,
        events,
        analysis,
        promises,
        thought,
        goal_update,
        proactive_conversations,
        gesture,
        mood_analysis,
    )


def normalize_response_tuple(
    payload: Sequence[object],
    *,
    requirements: ResponseRequirements,
    preserve_none_goal: bool = False,
) -> LLM_RESPONSE_TUPLE:
    """구조화·레거시 응답에 동일한 도메인 정규화 규칙을 적용한다."""
    return _normalize_response_tuple(
        payload,
        requirements,
        [],
        preserve_none_goal=preserve_none_goal,
        exact_objects=False,
    )


def _reject_nonstandard_json_constant(_value: str) -> None:
    raise ValueError("invalid_json_constant")


def decode_response_envelope(
    carrier: str,
    *,
    requirements: ResponseRequirements,
) -> ResponseEnvelopeDecodeResult:
    """JSON envelope에서 유효한 필드만 회수해 기존 응답 튜플로 변환한다."""
    try:
        root = json.loads(carrier, parse_constant=_reject_nonstandard_json_constant)
    except (RecursionError, TypeError, ValueError):
        return ResponseEnvelopeDecodeResult(
            payload=None,
            present_fields=frozenset(),
            missing_required_fields=(),
            invalid_paths=(),
            root_error="invalid_json",
        )

    if not isinstance(root, dict):
        return ResponseEnvelopeDecodeResult(
            payload=None,
            present_fields=frozenset(),
            missing_required_fields=(),
            invalid_paths=(),
            root_error="root_not_object",
        )

    present_fields = frozenset(set(root) & set(TOP_LEVEL_FIELDS))
    invalid_paths: list[str] = []
    for field_name in TOP_LEVEL_FIELDS:
        if field_name not in root:
            _add_invalid(invalid_paths, field_name)
    if set(root) - set(TOP_LEVEL_FIELDS):
        _add_invalid(invalid_paths, "root.<extra>")

    reply_value = root.get("reply")
    if not isinstance(reply_value, str) or not reply_value.strip():
        _add_invalid(invalid_paths, "reply")
        return ResponseEnvelopeDecodeResult(
            payload=None,
            present_fields=present_fields,
            missing_required_fields=(),
            invalid_paths=tuple(sorted(set(invalid_paths))),
            root_error="reply_missing_or_invalid",
        )

    payload = _normalize_response_tuple(
        tuple(root.get(field_name) for field_name in TOP_LEVEL_FIELDS),
        requirements,
        invalid_paths,
        preserve_none_goal=False,
        exact_objects=True,
    )
    if "mood_analysis" in invalid_paths:
        return ResponseEnvelopeDecodeResult(
            payload=None,
            present_fields=present_fields,
            missing_required_fields=(),
            invalid_paths=tuple(sorted(set(invalid_paths))),
            root_error="mood_analysis_invalid",
        )
    if not payload[0]:
        _add_invalid(invalid_paths, "reply")
        return ResponseEnvelopeDecodeResult(
            payload=None,
            present_fields=present_fields,
            missing_required_fields=(),
            invalid_paths=tuple(sorted(set(invalid_paths))),
            root_error="reply_missing_or_invalid",
        )

    missing_required_fields: list[str] = []
    if requirements.require_thought and not payload[6]:
        missing_required_fields.append("thought")
    translation_tts_required = (
        requirements.require_tts_text
        and requirements.tts_language != requirements.response_language
    )
    if translation_tts_required and not payload[2]:
        missing_required_fields.append("tts_text")

    return ResponseEnvelopeDecodeResult(
        payload=payload,
        present_fields=present_fields,
        missing_required_fields=tuple(missing_required_fields),
        invalid_paths=tuple(sorted(set(invalid_paths))),
    )


RESPONSE_REPAIR_SCHEMA_NAME = "ene_response_repair_v1"
_REPAIR_THOUGHT_TAG_PATTERNS = tuple(
    re.escape(alias).replace("\\ ", r"\s+")
    for alias in THOUGHT_TAG_ALIASES
)
_REPAIR_THOUGHT_ALIAS_PATTERNS = tuple(
    (
        re.compile(rf"\[\s*{tag_pattern}\s*\]", re.IGNORECASE),
        re.compile(rf"\[\s*/\s*{tag_pattern}\s*\]", re.IGNORECASE),
    )
    for tag_pattern in _REPAIR_THOUGHT_TAG_PATTERNS
)
_REPAIR_ANY_THOUGHT_MARKER_PATTERN = re.compile(
    rf"\[\s*/?\s*(?:{'|'.join(_REPAIR_THOUGHT_TAG_PATTERNS)})\s*\]",
    re.IGNORECASE,
)
_THINK_MARKER_PATTERN = re.compile(
    r"</?think\b[^>]*>",
    re.IGNORECASE,
)


def _strip_repair_thinking_regions(source: str) -> str:
    """완결 think 영역을 제거하고 열린 think 뒤의 숨은 꼬리를 버린다."""
    cleaned_parts: list[str] = []
    cursor = 0
    depth = 0

    for marker in _THINK_MARKER_PATTERN.finditer(source):
        marker_text = marker.group(0)
        is_closing = marker_text.startswith("</")
        if is_closing:
            if depth:
                depth -= 1
                if not depth:
                    cursor = marker.end()
            else:
                cleaned_parts.append(source[cursor:marker.start()])
                cursor = marker.end()
            continue

        if not depth:
            cleaned_parts.append(source[cursor:marker.start()])
        depth += 1

    if not depth:
        cleaned_parts.append(source[cursor:])
    return "".join(cleaned_parts).strip()


def _extract_exact_repair_thought(source: str) -> str:
    """시작과 종료 alias가 같은 가장 이른 thought 블록만 추출한다."""
    earliest: tuple[int, str] | None = None
    for start_pattern, end_pattern in _REPAIR_THOUGHT_ALIAS_PATTERNS:
        cursor = 0
        while True:
            start = start_pattern.search(source, cursor)
            if start is None:
                break
            marker = _REPAIR_ANY_THOUGHT_MARKER_PATTERN.search(source, start.end())
            if marker is None:
                break
            cursor = marker.end()
            if end_pattern.fullmatch(marker.group(0)) is None:
                continue
            thought = re.sub(r"\s+", " ", source[start.end():marker.start()]).strip()
            if not thought:
                continue
            candidate = (start.start(), thought)
            if earliest is None or candidate[0] < earliest[0]:
                earliest = candidate
            break

    return earliest[1] if earliest is not None else ""


def get_response_repair_schema(fields: Iterable[str]) -> dict:
    """요청한 복구 필드만 가진 strict schema의 새 복사본을 반환한다."""
    canonical_fields = canonicalize_response_repair_fields(fields)
    return _strict_object(_string_fields(canonical_fields))


def get_missing_response_repair_fields(
    payload: LLM_RESPONSE_TUPLE,
    *,
    requirements: ResponseRequirements,
) -> tuple[str, ...]:
    """검증된 응답에서 원격 제한 복구가 필요한 필드만 찾는다."""
    missing: list[str] = []
    if requirements.require_thought and not payload[6]:
        missing.append("thought")
    translation_tts_required = (
        requirements.require_tts_text
        and requirements.tts_language != requirements.response_language
    )
    if translation_tts_required and not payload[2]:
        missing.append("tts_text")
    return tuple(missing)


def decode_response_repair(
    carrier: str,
    *,
    mode: ResponseMode,
    fields: Iterable[str],
) -> dict[str, str]:
    """복구 carrier에서 요청한 nonempty thought/TTS 값만 회수한다."""
    canonical_fields = canonicalize_response_repair_fields(fields)
    try:
        normalized_mode = mode if isinstance(mode, ResponseMode) else ResponseMode(mode)
    except (TypeError, ValueError):
        raise ValueError("invalid response mode") from None

    if normalized_mode is ResponseMode.LEGACY_TAGS:
        source = carrier if isinstance(carrier, str) else ""
        source = _strip_repair_thinking_regions(source)
        source = sanitize_reserved_control_blocks(source)
        repaired: dict[str, str] = {}
        if "thought" in canonical_fields:
            thought = _extract_exact_repair_thought(source)
            if thought:
                repaired["thought"] = thought
        if "tts_text" in canonical_fields:
            _cleaned, tts_text = extract_tts_metadata(source)
            if tts_text:
                repaired["tts_text"] = tts_text
        return repaired

    try:
        root = json.loads(carrier, parse_constant=_reject_nonstandard_json_constant)
    except (RecursionError, TypeError, ValueError):
        return {}
    if not isinstance(root, dict):
        return {}

    repaired = {}
    for field_name in canonical_fields:
        value = root.get(field_name)
        if not isinstance(value, str):
            continue
        normalized_value = (
            sanitize_visible_thought_text(value)
            if field_name == "thought"
            else sanitize_spoken_response_text(value)
        )
        if normalized_value:
            repaired[field_name] = normalized_value
    return repaired

"""
Gemini 외 공급자용 HTTP 기반 LLM 클라이언트.
OpenAI 호환, Anthropic, Ollama 경로를 제공한다.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import copy
from datetime import datetime
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
from types import MappingProxyType
from typing import Callable, Dict, List, Mapping, Tuple
from urllib.parse import urlsplit
from uuid import UUID

import requests

from ..core.debug_logging import (
    debug_request, debug_logging_enabled, http_error_text_redactor, record_debug_error, redact_http_error_body,
)

from ..conversation_format import prepend_message_time
from .http_web_search import declare_search_tool, has_search_call, prepend_search_context, search_continuation
from .llm_provider import CUSTOM_RESPONSE_WIRE_FORMATS
from .memory_context_builder import build_memory_context as build_common_memory_context
from .openai_model_policy import normalize_reasoning_effort
from .persona_names import resolve_prompt_persona_names
from .prompt import (
    build_life_record_system_instruction,
    build_runtime_system_prompt,
    get_parseable_emotions,
)
from .prompt_language import resolve_prompt_language
from .response_contract import build_response_repair_prompt
from .response_envelope import (
    RESPONSE_ENVELOPE_SCHEMA_NAME,
    RESPONSE_REPAIR_SCHEMA_NAME,
    build_response_requirements,
    get_response_envelope_v1_schema,
    get_response_repair_schema,
)
from .mood_policy import build_mood_policy_retry_appendix
from .response_pipeline import ResponseAttempt, execute_final_response
from .response_protocol import (
    ChatRequestHTTPError,
    ImageRequestHTTPError,
    InvalidFinalResponseError,
    LIFE_RECORD_SCHEMA_ID,
    LIFE_RECORD_SCHEMA_VERSION,
    OneShotGenerationResult,
    OneShotTokenUsage,
    RESPONSE_ENVELOPE_SCHEMA_ID,
    RESPONSE_ENVELOPE_SCHEMA_VERSION,
    LLMRequestKind,
    ProviderResponse,
    ProviderProfile,
    ResponseCapabilityKey,
    ResponseDeliveryMetadata,
    ResponseMode,
    ResponseStatus,
    StructuredOutputUnsupported,
    TurnTokenUsageAccumulator,
    get_life_record_output_schema,
    is_valid_token_count,
)
from .response_cleanup import extract_goal_update_metadata, extract_thought_metadata
from .response_parser import (
    extract_analysis_block,
    extract_legacy_japanese_tts_lines,
    extract_tts_text,
    is_japanese,
    parse_analysis_lines,
    parse_llm_response,
)
from .summary_parser import (
    is_complete_summary_response,
    missing_summary_response_sections,
    parse_summary_memory_meta,
    parse_summary_response,
    parse_summary_response_with_topic_memory,
)
from .markdown_document_prompt import build_markdown_document_prompt
from .runtime_prompt_settings import (
    _settings_to_dict,
    build_runtime_prompt_settings_source,
)
from .summary_prompt import build_summary_prompt, build_summary_prompt_from_text
from .tool_calling import (
    WEB_SEARCH_DECISION_SYSTEM_PROMPT,
    WebSearchTurn,
    _is_manual_search_command,
    is_web_search_combination_unsupported,
    prepare_web_search,
    compose_contextual_message,
    create_web_search_decision_provider,
)
DEFAULT_GENERATION_PARAMS = {
    "temperature": 0.9,
    "top_p": 1.0,
    "max_tokens": 2048,
}
SUMMARY_MIN_OUTPUT_TOKENS = 4096

LLM_RESPONSE_TUPLE = Tuple[str, str, str | None, List[Dict], Dict[str, str], List[Dict], str, Dict[str, str], List[Dict], str, Dict[str, object] | None]
_CONTEXT_FINGERPRINT_KEY = secrets.token_bytes(32)


def _mood_policy_callbacks(
    client,
    *,
    enabled: bool,
    mood_event_context: Mapping[str, str] | None = None,
):
    if not enabled:
        return None, None
    try:
        mood_manager = getattr(client, "mood_manager", None)
    except Exception:
        mood_manager = None
    try:
        peek_snapshot = getattr(mood_manager, "peek_snapshot", None)
    except Exception:
        peek_snapshot = None
    try:
        preview_event = getattr(mood_manager, "preview_event", None)
    except Exception:
        preview_event = None

    snapshot_provider = peek_snapshot if callable(peek_snapshot) else None
    if not callable(preview_event):
        return snapshot_provider, None
    try:
        if not isinstance(mood_event_context, Mapping):
            return snapshot_provider, None
        if set(mood_event_context) != {"event_id", "occurred_at_utc"}:
            return snapshot_provider, None
        preview_event_id = mood_event_context.get("event_id")
        occurred_at_utc = mood_event_context.get("occurred_at_utc")
        if type(preview_event_id) is not str or type(occurred_at_utc) is not str:
            return snapshot_provider, None
        parsed_event_id = UUID(preview_event_id)
        parsed_time = datetime.fromisoformat(occurred_at_utc)
        if (
            parsed_event_id.version != 4
            or str(parsed_event_id) != preview_event_id
            or len(occurred_at_utc) != 25
            or not occurred_at_utc.endswith("+00:00")
            or parsed_time.utcoffset() is None
            or parsed_time.utcoffset().total_seconds() != 0
            or parsed_time.microsecond != 0
            or parsed_time.isoformat(timespec="seconds") != occurred_at_utc
        ):
            return snapshot_provider, None
    except Exception:
        return snapshot_provider, None

    def preview(analysis):
        return preview_event(preview_event_id, analysis, occurred_at_utc)

    return snapshot_provider, preview


def _fingerprint_payload(value) -> str:
    """원문을 남기지 않고 컨텍스트 동일성만 비교하기 위한 process-local HMAC을 만든다."""
    try:
        serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except TypeError:
        serialized = str(value)
    return hmac.new(_CONTEXT_FINGERPRINT_KEY, serialized.encode("utf-8"), hashlib.sha256).hexdigest()


def _payload_length(value) -> int:
    if isinstance(value, str):
        return len(value)
    try:
        return len(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))
    except TypeError:
        return len(str(value))


_CAPABILITY_ENDPOINT_FINGERPRINT_KEY = secrets.token_bytes(32)

_NAMED_PROVIDER_DEFAULT_MODES = {
    ("gemini", "gemini"): ResponseMode.JSON_SCHEMA,
    ("openai", "openai_responses"): ResponseMode.JSON_SCHEMA,
    ("openrouter", "openai_chat"): ResponseMode.JSON_SCHEMA,
    ("deepseek", "openai_chat"): ResponseMode.JSON_OBJECT,
    ("anthropic", "anthropic"): ResponseMode.JSON_SCHEMA,
}

_OFFICIAL_RESPONSE_ENDPOINTS = {
    (
        "openai_responses",
        "https",
        "api.openai.com",
        None,
        "/v1/responses",
    ): ("openai", ResponseMode.JSON_SCHEMA),
    (
        "openai_chat",
        "https",
        "api.openai.com",
        None,
        "/v1/chat/completions",
    ): ("openai", ResponseMode.JSON_SCHEMA),
    (
        "openai_chat",
        "https",
        "openrouter.ai",
        None,
        "/api/v1/chat/completions",
    ): ("openrouter", ResponseMode.JSON_SCHEMA),
    (
        "openai_chat",
        "https",
        "api.deepseek.com",
        None,
        "/chat/completions",
    ): ("deepseek", ResponseMode.JSON_OBJECT),
    (
        "openai_chat",
        "https",
        "api.deepseek.com",
        None,
        "/v1/chat/completions",
    ): ("deepseek", ResponseMode.JSON_OBJECT),
    (
        "openai_chat",
        "https",
        "api.deepseek.com",
        None,
        "/beta/chat/completions",
    ): ("deepseek", ResponseMode.STRICT_TOOL),
    (
        "anthropic",
        "https",
        "api.anthropic.com",
        None,
        "/v1/messages",
    ): ("anthropic", ResponseMode.JSON_SCHEMA),
    (
        "mistral",
        "https",
        "api.mistral.ai",
        None,
        "/v1/chat/completions",
    ): ("mistral", ResponseMode.JSON_SCHEMA),
    (
        "google_cloud",
        "https",
        "generativelanguage.googleapis.com",
        None,
        "/v1beta/models/{model}:generateContent",
    ): ("google_cloud", ResponseMode.JSON_SCHEMA),
    (
        "cohere",
        "https",
        "api.cohere.com",
        None,
        "/v1/chat",
    ): ("cohere", ResponseMode.JSON_SCHEMA),
    (
        "cohere",
        "https",
        "api.cohere.ai",
        None,
        "/v1/chat",
    ): ("cohere", ResponseMode.JSON_SCHEMA),
}

_UNAMBIGUOUS_STRUCTURED_OUTPUT_PARAMETER_NAME = (
    r"(?:response_format(?:\.type|\.json_schema"
    r"(?:\.(?:strict|schema|name))?)?|"
    r"text\.format(?:\.(?:type|strict|schema|name))?|"
    r"output_config(?:\.format(?:\.(?:schema|type))?)?|"
    r"json_schema|response_mime_type|response_schema|"
    r"response_json_schema|responseFormat|responseMimeType|"
    r"responseSchema|responseJsonSchema|generationConfig\.responseFormat)"
)
_OLLAMA_FORMAT_PARAMETER_NAME = r"(?:format)"
_OLLAMA_STRING_FORMAT_ERROR = re.compile(
    r"json: cannot unmarshal object into Go struct field (?:ChatRequest|GenerateRequest)\.format of type string",
    re.IGNORECASE,
)
_STRICT_TOOL_PARAMETER_NAME = r"(?:tool_choice|tools|strict)"
_PARAMETER_SEPARATOR = r"\W{0,24}"
_EXPLICIT_MODEL_IDENTIFIER = (
    r"(?:\"[^\"\r\n]{1,128}\"|'[^'\r\n]{1,128}'|"
    r"`[^`\r\n]{1,128}`|"
    r"(?=[\w./:@+\-]*[0-9./:_@+\-])[\w./:@+\-]+)"
)
_NATURAL_ASSERTION_START = r"\A\s*"
_SCHEMA_TOKEN = (
    r"(?<![A-Za-z0-9_-])"
    r"(?:schema|response_schema|json_schema|output_schema)"
    r"(?![A-Za-z0-9_-])"
)
_SCHEMA_VALIDATION_MARKER = (
    r"(?<![A-Za-z0-9_-])"
    r"(?:invalid|malformed|validate|validating|validation|"
    r"failed|mismatch|rejected)"
    r"(?![A-Za-z0-9_-])"
)
_SCHEMA_VALIDATION_IDENTIFIER = (
    r"(?<![A-Za-z0-9_-])(?:invalid|malformed)_schema"
    r"(?![A-Za-z0-9_-])"
)
_SCHEMA_PARSE_FAILURE_MARKER = (
    r"(?<![A-Za-z0-9_-])"
    r"(?:unable|cannot|could\s+not|failed)"
    r"(?:\s+(?:to|be))?\s+(?:parse|parsed|parsing)"
    r"(?![A-Za-z0-9_-])"
)
_SCHEMA_EXPLICIT_ERROR_PATTERN = re.compile(
    rf"(?:{_SCHEMA_TOKEN}\s+is\s+not\s+valid\b|"
    rf"(?:\bthe\s+)?{_SCHEMA_TOKEN}\s+has\s+an\s+error\b|"
    rf"{_SCHEMA_TOKEN}\s+error\b|"
    rf"\berror\s+in\s+(?:the\s+)?{_SCHEMA_TOKEN}|"
    rf"{_SCHEMA_VALIDATION_IDENTIFIER})",
    re.IGNORECASE,
)
_SCHEMA_TOKEN_PATTERN = re.compile(_SCHEMA_TOKEN, re.IGNORECASE)
_SCHEMA_VALIDATION_MARKER_PATTERN = re.compile(
    _SCHEMA_VALIDATION_MARKER,
    re.IGNORECASE,
)
_SCHEMA_PARSE_FAILURE_MARKER_PATTERN = re.compile(
    _SCHEMA_PARSE_FAILURE_MARKER,
    re.IGNORECASE,
)
_UNSUPPORTED_MARKER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])unsupported(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_SCHEMA_FEATURE_MARKER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:keyword|property|feature)"
    r"(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_SCHEMA_VIOLATION_MARKER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])violat(?:e|es|ed|ing)"
    r"(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_SCHEMA_CONSTRAINT_MARKER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])constraint(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_ERROR_PREFIX_PATTERN = re.compile(
    r"\A\s*(?:(?:api|request)\s+error|error|bad\s+request)\s*:\s*",
    re.IGNORECASE,
)
_GUIDANCE_PREFIX_PATTERN = re.compile(
    r"\A\s*(?:"
    r"if\b|"
    r"check\s+(?:whether|if|for)\b|"
    r"(?:it|this|there)\s+(?:may|might|could)\b|"
    r"it\s+is\s+possible\b|"
    r"this\s+(?:is\s+not|isn't)\b|"
    r"(?:not|no|possibly|probably|perhaps|maybe)\b|"
    r"(?:for\s+)?example\b|"
    r"(?:the\s+)?(?:api\s+)?documentation\b|"
    r"docs?\s+example\b"
    r")",
    re.IGNORECASE,
)

_OPENROUTER_STRUCTURED_ROUTE_ABSENCE_PATTERN = re.compile(
    r"\Ano endpoints found that support the requested parameters\.?\Z",
    re.IGNORECASE,
)

def _compile_explicit_unsupported_pattern(
    parameter_name_pattern: str,
) -> re.Pattern[str]:
    parameter = (
        rf"(?<![\w./\[\]\-]){parameter_name_pattern}"
        rf"(?![\w/\[\]\-]|\.(?!\s|$))"
    )
    quoted_parameter = rf"(?:[\"'`]{parameter}[\"'`]|{parameter})"
    asserted_parameter = (
        rf"(?:\(\s*{quoted_parameter}\s*\)|{quoted_parameter})"
    )
    assertion_separator = r"(?:\s+(?:parameter\s+)?(?:is\s+)?|\s*:\s*)"
    bounded_response_type = r"(?:json_schema|json_object)"
    bounded_response_type_value = (
        rf"(?:{bounded_response_type}|'{bounded_response_type}'|"
        rf'"{bounded_response_type}"|`{bounded_response_type}`)'
    )
    response_type_modifier = rf"(?:\s+of\s+type\s+{bounded_response_type_value})?"
    return re.compile(
        rf"(?:"
        rf"\b(?:unknown|unsupported)\s+(?:parameter|field|name)\b"
        rf"{_PARAMETER_SEPARATOR}{quoted_parameter}"
        rf"|{_NATURAL_ASSERTION_START}(?:the\s+)?(?:"
        rf"{asserted_parameter}{assertion_separator}"
        rf"(?:unsupported|not\s+supported)\b"
        rf"|\binvalid\s+(?:parameter|field)\b"
        rf"{_PARAMETER_SEPARATOR}{asserted_parameter}{response_type_modifier}"
        rf"{_PARAMETER_SEPARATOR}(?:is\s+)?"
        rf"(?:unsupported|not\s+supported)\b"
        rf"|\binvalid\s+(?:parameter|field)\b"
        rf"{_PARAMETER_SEPARATOR}{asserted_parameter}"
        rf"\s*\.\s*this\s+(?:parameter|field)\s+is\s+"
        rf"(?:unsupported|not\s+supported)\b"
        rf"|\b(?:parameter|field)\b{_PARAMETER_SEPARATOR}"
        rf"{asserted_parameter}{_PARAMETER_SEPARATOR}"
        rf"(?:is\s+)?(?:unsupported|not\s+supported)\b"
        rf"|\b(?:this\s+|the\s+)?(?:model|provider|endpoint|api)"
        rf"(?:\s+{_EXPLICIT_MODEL_IDENTIFIER})?\s+"
        rf"does\s+not\s+support\b{_PARAMETER_SEPARATOR}"
        rf"(?:the\s+)?{asserted_parameter}"
        rf"(?:\s+(?:parameter|field))?\b"
        rf")"
        rf")",
        re.IGNORECASE,
    )


_EXPLICIT_UNAMBIGUOUS_UNSUPPORTED_PATTERN = _compile_explicit_unsupported_pattern(
    _UNAMBIGUOUS_STRUCTURED_OUTPUT_PARAMETER_NAME
)
_EXPLICIT_OLLAMA_FORMAT_UNSUPPORTED_PATTERN = _compile_explicit_unsupported_pattern(
    _OLLAMA_FORMAT_PARAMETER_NAME
)
_EXPLICIT_STRICT_TOOL_UNSUPPORTED_PATTERN = _compile_explicit_unsupported_pattern(
    _STRICT_TOOL_PARAMETER_NAME
)


def _marker_patterns_are_nearby(
    message: str,
    patterns: tuple[re.Pattern[str], ...],
    *,
    max_distance: int,
) -> bool:
    events = sorted(
        (match.start(), match.end(), pattern_index)
        for pattern_index, pattern in enumerate(patterns)
        for match in pattern.finditer(message)
    )
    counts = [0] * len(patterns)
    covered = 0
    left = 0
    for position, _, pattern_index in events:
        if counts[pattern_index] == 0:
            covered += 1
        counts[pattern_index] += 1
        while position - events[left][1] > max_distance:
            expired_index = events[left][2]
            counts[expired_index] -= 1
            if counts[expired_index] == 0:
                covered -= 1
            left += 1
        if covered == len(patterns):
            return True
    return False


def _has_schema_validation_context(message: str) -> bool:
    if _SCHEMA_EXPLICIT_ERROR_PATTERN.search(message):
        return True
    return (
        _marker_patterns_are_nearby(
            message,
            (
                _SCHEMA_TOKEN_PATTERN,
                _SCHEMA_VALIDATION_MARKER_PATTERN,
            ),
            max_distance=32,
        )
        or _marker_patterns_are_nearby(
            message,
            (
                _SCHEMA_TOKEN_PATTERN,
                _SCHEMA_PARSE_FAILURE_MARKER_PATTERN,
            ),
            max_distance=32,
        )
        or _marker_patterns_are_nearby(
            message,
            (
                _SCHEMA_TOKEN_PATTERN,
                _UNSUPPORTED_MARKER_PATTERN,
                _SCHEMA_FEATURE_MARKER_PATTERN,
            ),
            max_distance=64,
        )
        or _marker_patterns_are_nearby(
            message,
            (
                _SCHEMA_TOKEN_PATTERN,
                _SCHEMA_VIOLATION_MARKER_PATTERN,
                _SCHEMA_CONSTRAINT_MARKER_PATTERN,
            ),
            max_distance=64,
        )
    )


def _normalize_unsupported_candidate(message: str) -> str | None:
    candidate = message.strip()
    if not candidate or _GUIDANCE_PREFIX_PATTERN.search(candidate):
        return None
    candidate = _ERROR_PREFIX_PATTERN.sub("", candidate, count=1).strip()
    if not candidate or _GUIDANCE_PREFIX_PATTERN.search(candidate):
        return None
    return candidate


def _unsupported_match_messages(detail: str) -> tuple[str, ...]:
    json_detail = detail.lstrip()
    if json_detail.startswith("\ufeff"):
        json_detail = json_detail[1:].lstrip()
    json_like = json_detail.startswith(("{", "["))
    try:
        payload = json.loads(json_detail)
    except (json.JSONDecodeError, TypeError):
        return () if json_like else (json_detail,)
    if not isinstance(payload, dict):
        return ()

    messages: list[str] = []
    for key in ("message", "detail"):
        value = payload.get(key)
        if isinstance(value, str):
            messages.append(value)

    error = payload.get("error")
    if isinstance(error, str):
        messages.append(error)
    elif isinstance(error, dict):
        for key in ("message", "detail"):
            value = error.get(key)
            if isinstance(value, str):
                messages.append(value)
    return tuple(messages)


def _normalize_profile_value(value) -> str:
    return str(value or "").strip().lower()


def _parse_endpoint_identity(
    endpoint: str,
) -> tuple[str, str, int | None, str] | None:
    raw_value = str(endpoint or "")
    if any(ord(character) < 32 or ord(character) == 127 for character in raw_value):
        return None
    if raw_value != raw_value.strip():
        return None
    value = raw_value
    if not value:
        return None
    if "?" in value or "#" in value:
        return None
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
    except (TypeError, ValueError):
        return None
    if not parsed.scheme or not host:
        return None
    if parsed.netloc.endswith(":"):
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.query or parsed.fragment:
        return None
    return (
        parsed.scheme.lower(),
        host.lower(),
        port,
        parsed.path,
    )


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _official_profile_for_endpoint(
    wire_format: str,
    endpoint: str,
) -> tuple[str, ResponseMode] | None:
    identity = _parse_endpoint_identity(endpoint)
    if identity is None:
        return None
    scheme, host, port, path = identity
    canonical_wire_format = _normalize_profile_value(wire_format)
    known = _OFFICIAL_RESPONSE_ENDPOINTS.get(
        (canonical_wire_format, scheme, host, port, path)
    )
    if known is not None:
        return known
    if (
        canonical_wire_format == "google_cloud"
        and scheme == "https"
        and host == "generativelanguage.googleapis.com"
        and port is None
        and re.fullmatch(
            r"/v1beta/models/[A-Za-z0-9._-]+:generateContent",
            path,
        )
    ):
        return "google_cloud", ResponseMode.JSON_SCHEMA
    if (
        canonical_wire_format == "ollama"
        and scheme == "http"
        and path == "/api/chat"
        and _is_loopback_host(host)
    ):
        return "ollama", ResponseMode.JSON_SCHEMA
    return None


def default_response_mode(
    profile: ProviderProfile,
    configured_mode: str = "auto",
) -> ResponseMode:
    mode = _normalize_profile_value(configured_mode)
    if mode == "legacy":
        return ResponseMode.LEGACY_TAGS
    if mode != "auto":
        raise ValueError(f"invalid structured response mode: {configured_mode!r}")

    provider = _normalize_profile_value(profile.provider)
    wire_format = _normalize_profile_value(profile.wire_format)
    endpoint = str(profile.endpoint or "")
    official = _official_profile_for_endpoint(wire_format, endpoint)
    if official is not None and provider in {"custom_api", official[0]}:
        return official[1]
    if provider == "custom_api" and wire_format in CUSTOM_RESPONSE_WIRE_FORMATS.values():
        return ResponseMode.JSON_SCHEMA
    if provider == "ollama" and wire_format == "ollama":
        return ResponseMode.JSON_SCHEMA
    if not endpoint:
        return _NAMED_PROVIDER_DEFAULT_MODES.get((provider, wire_format), ResponseMode.LEGACY_TAGS)
    return ResponseMode.LEGACY_TAGS


def resolve_response_mode(
    profile: ProviderProfile,
    configured_mode: str = "auto",
) -> ResponseMode:
    return default_response_mode(profile, configured_mode)


def _endpoint_fingerprint(endpoint: str) -> str:
    value = str(endpoint or "").encode("utf-8")
    return hmac.new(
        _CAPABILITY_ENDPOINT_FINGERPRINT_KEY,
        value,
        hashlib.sha256,
    ).hexdigest()


def build_capability_key(
    profile: ProviderProfile,
    *,
    request_kind: LLMRequestKind = LLMRequestKind.FINAL_REPLY,
    schema_id: str = RESPONSE_ENVELOPE_SCHEMA_ID,
    schema_version: str = RESPONSE_ENVELOPE_SCHEMA_VERSION,
) -> ResponseCapabilityKey:
    return ResponseCapabilityKey(
        provider=_normalize_profile_value(profile.provider),
        wire_format=_normalize_profile_value(profile.wire_format),
        endpoint_fingerprint=_endpoint_fingerprint(profile.endpoint),
        model=str(profile.model or "").strip(),
        request_kind=request_kind,
        schema_id=str(schema_id),
        schema_version=str(schema_version),
    )


class ResponseCapabilityRegistry:
    def __init__(self) -> None:
        self._overrides: dict[ResponseCapabilityKey, ResponseMode] = {}
        self._verified_native: set[ResponseCapabilityKey] = set()
        self._inflight_probes: dict[ResponseCapabilityKey, Future] = {}
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return (
            f"{self.__class__.__name__}("
            f"legacy_overrides={len(self._overrides)})"
        )

    def resolve(
        self,
        profile: ProviderProfile,
        configured_mode: str = "auto",
        *,
        schema_version: str = RESPONSE_ENVELOPE_SCHEMA_VERSION,
        capability_key: ResponseCapabilityKey | None = None,
    ) -> ResponseMode:
        default_mode = default_response_mode(profile, configured_mode)
        if default_mode is ResponseMode.LEGACY_TAGS:
            return default_mode
        key = capability_key or build_capability_key(
            profile,
            schema_version=schema_version,
        )
        with self._lock:
            return self._overrides.get(key, default_mode)

    def mark_legacy(self, key: ResponseCapabilityKey) -> None:
        with self._lock:
            self._overrides[key] = ResponseMode.LEGACY_TAGS
            self._verified_native.discard(key)

    def reserve_native_probe(
        self,
        key: ResponseCapabilityKey,
    ) -> tuple[bool, Future]:
        """capability별 최초 native probe의 단일 소유권을 예약한다."""
        with self._lock:
            resolved = self._overrides.get(key)
            if resolved is ResponseMode.LEGACY_TAGS:
                completed = Future()
                completed.set_result(ResponseMode.LEGACY_TAGS)
                return False, completed
            if key in self._verified_native:
                completed = Future()
                completed.set_result(ResponseMode.JSON_SCHEMA)
                return False, completed
            existing = self._inflight_probes.get(key)
            if existing is not None:
                return False, existing
            probe = Future()
            self._inflight_probes[key] = probe
            return True, probe

    def complete_native_probe(
        self,
        key: ResponseCapabilityKey,
        probe: Future,
        response_mode: ResponseMode,
    ) -> None:
        """현재 probe 결과만 cache에 반영하고 모든 waiter를 해제한다."""
        should_complete = False
        with self._lock:
            if self._inflight_probes.get(key) is not probe:
                return
            del self._inflight_probes[key]
            if response_mode is ResponseMode.LEGACY_TAGS:
                self._overrides[key] = ResponseMode.LEGACY_TAGS
                self._verified_native.discard(key)
            else:
                self._verified_native.add(key)
            should_complete = True
        if should_complete and not probe.done():
            probe.set_result(response_mode)

    def abandon_native_probe(
        self,
        key: ResponseCapabilityKey,
        probe: Future,
    ) -> None:
        """실패·취소된 probe를 cache 변경 없이 포기하고 waiter를 해제한다."""
        should_complete = False
        with self._lock:
            if self._inflight_probes.get(key) is not probe:
                return
            del self._inflight_probes[key]
            should_complete = True
        if should_complete and not probe.done():
            probe.set_result(None)

    def clear(self) -> None:
        with self._lock:
            probes = tuple(self._inflight_probes.values())
            self._overrides.clear()
            self._verified_native.clear()
            self._inflight_probes.clear()
        for probe in probes:
            if not probe.done():
                probe.set_result(None)


_HTTP_RESPONSE_CAPABILITY_REGISTRY = ResponseCapabilityRegistry()


def clear_http_response_capability_cache() -> None:
    """테스트와 런타임 재설정을 위해 HTTP 구조화 출력 capability 캐시를 비운다."""
    _HTTP_RESPONSE_CAPABILITY_REGISTRY.clear()


def is_explicit_structured_output_unsupported(
    failure: BaseException,
    *,
    profile: ProviderProfile | None = None,
    response_mode: ResponseMode | None = None,
) -> bool:
    if not isinstance(failure, requests.HTTPError):
        return False
    response = getattr(failure, "response", None)
    if response is None:
        return False
    try:
        status_code = int(getattr(response, "status_code", 0))
    except (TypeError, ValueError):
        return False
    if status_code not in {400, 404, 422}:
        return False
    detail = getattr(response, "text", "")
    if not isinstance(detail, str) or not detail.strip():
        return False
    raw_match_messages = _unsupported_match_messages(detail)
    match_messages = tuple(
        candidate
        for message in raw_match_messages
        if (candidate := _normalize_unsupported_candidate(message)) is not None
    )
    if (
        status_code == 404
        and response_mode is ResponseMode.JSON_SCHEMA
        and profile is not None
        and _normalize_profile_value(profile.provider)
        in {"openrouter", "custom_api"}
        and _official_profile_for_endpoint(profile.wire_format, profile.endpoint)
        == ("openrouter", ResponseMode.JSON_SCHEMA)
        and any(
            _OPENROUTER_STRUCTURED_ROUTE_ABSENCE_PATTERN.fullmatch(message.strip())
            for message in raw_match_messages
        )
    ):
        return True
    if any(
        _EXPLICIT_UNAMBIGUOUS_UNSUPPORTED_PATTERN.search(message)
        for message in match_messages
    ):
        return True
    if response_mode is ResponseMode.STRICT_TOOL:
        return any(
            _EXPLICIT_STRICT_TOOL_UNSUPPORTED_PATTERN.search(message)
            and not _has_schema_validation_context(message)
            for message in match_messages
        )
    if (
        response_mode is ResponseMode.JSON_SCHEMA
        and profile is not None
        and _normalize_profile_value(profile.provider)
        in {"ollama", "custom_api"}
        and _normalize_profile_value(profile.wire_format) == "ollama"
    ):
        return any(
            _OLLAMA_STRING_FORMAT_ERROR.fullmatch(message)
            or (
                _EXPLICIT_OLLAMA_FORMAT_UNSUPPORTED_PATTERN.search(message)
                and not _has_schema_validation_context(message)
            )
            for message in match_messages
        )
    return False

@dataclass(frozen=True)
class LLMRequestContext:
    """공급자별 payload로 변환되기 전의 공통 요청 컨텍스트."""

    provider_format: str
    request_kind: LLMRequestKind
    response_mode: ResponseMode
    schema_version: str
    system_prompt: str
    user_content: object
    history: list[dict] = field(default_factory=list)
    attachments_metadata: list[dict] = field(default_factory=list)
    include_sub_prompt: bool = True
    generation_params: dict = field(default_factory=dict)

    def fingerprint(self) -> dict:
        return {
            "provider_format": self.provider_format,
            "request_kind": self.request_kind.value,
            "response_mode": self.response_mode.value,
            "schema_version": self.schema_version,
            "include_sub_prompt": self.include_sub_prompt,
            "system_prompt_sha256": _fingerprint_payload(self.system_prompt),
            "system_prompt_chars": len(self.system_prompt),
            "user_content_sha256": _fingerprint_payload(self.user_content),
            "user_content_chars": _payload_length(self.user_content),
            "history_sha256": _fingerprint_payload(self.history),
            "history_turns": len(self.history),
            "attachments_sha256": _fingerprint_payload(self.attachments_metadata),
            "attachment_count": len(self.attachments_metadata),
            "generation_params": dict(self.generation_params),
        }


def _parse_summary_memory_meta_lines(meta_lines: list[str]) -> dict:
    """요약 응답의 MEMORY_META 줄을 정규화된 딕셔너리로 변환한다."""
    return parse_summary_memory_meta(meta_lines)

@dataclass(frozen=True, repr=False)
class _HTTPWebSearch:
    turn: WebSearchTurn | None
    usage: TurnTokenUsageAccumulator
    screen_context: str = ""


@dataclass(frozen=True)
class HTTPFinalRequestDescriptor:
    """한 번의 최종 응답 시도에 고정된 HTTP 요청 정보."""

    context: LLMRequestContext
    attempt: ResponseAttempt
    schema_name: str = ""
    schema: dict | None = None
    timeout_seconds: float = 60.0
    prepare_screen_payload: Callable[[dict, dict | None], None] | None = field(default=None, repr=False)
    screen_available: Callable[[], bool] | None = field(default=None, repr=False)
    web_search: WebSearchTurn | None = field(default=None, repr=False)
    screen_search_context: str = field(default="", repr=False)
    offer_web_search: bool = False
    mark_search_unsupported: Callable[[], None] | None = field(default=None, repr=False)
    search_usage: TurnTokenUsageAccumulator | None = field(default=None, repr=False)


@dataclass(frozen=True)
class StructuredOneShotRequest:
    """민감한 원문을 repr에 노출하지 않는 구조화 one-shot 요청."""

    kind: LLMRequestKind
    prompt: str = field(repr=False)
    system_instruction: str = field(repr=False)
    schema: Mapping[str, object] = field(repr=False)
    schema_id: str = LIFE_RECORD_SCHEMA_ID
    schema_version: str = LIFE_RECORD_SCHEMA_VERSION
    generation_params: Mapping[str, object] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema", _freeze_transport_value(self.schema))
        object.__setattr__(
            self,
            "generation_params",
            _freeze_transport_value(self.generation_params),
        )


@dataclass(frozen=True)
class HTTPStructuredOneShotRequestDescriptor:
    """공급자 transport에 전달하는 단일 구조화 요청 정보."""

    request: StructuredOneShotRequest = field(repr=False)
    profile: ProviderProfile
    capability_key: ResponseCapabilityKey
    headers: Mapping[str, object] = field(default_factory=dict, repr=False)
    response_mode: ResponseMode = ResponseMode.JSON_SCHEMA
    timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", _freeze_transport_value(self.headers))


@dataclass(frozen=True)
class HTTPStructuredOneShotResponse:
    """공급자 원문을 숨긴 HTTP one-shot 정규화 결과."""

    text: str = field(repr=False)
    status: ResponseStatus
    finish_reason: str = field(default="", repr=False)
    usage: Mapping[str, int | None] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "usage", _freeze_transport_value(self.usage))

    def as_provider_response(self, mode: ResponseMode) -> ProviderResponse:
        return ProviderResponse(
            carrier=self.text, status=self.status, mode=mode,
            finish_reason=self.finish_reason, usage=dict(self.usage),
        )


def _freeze_transport_value(value: object) -> object:
    """HTTP 경계 데이터를 깊게 복사한 재귀 불변 값으로 고정한다."""
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                copy.deepcopy(key): _freeze_transport_value(nested)
                for key, nested in value.items()
            }
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_transport_value(nested) for nested in value)
    return copy.deepcopy(value)


def _thaw_transport_value(value: object) -> object:
    """불변 HTTP 스냅샷에서 공급자 wire 전용 새 가변 복사본을 만든다."""
    if isinstance(value, Mapping):
        return {
            copy.deepcopy(key): _thaw_transport_value(nested)
            for key, nested in value.items()
        }
    if isinstance(value, tuple):
        return [_thaw_transport_value(nested) for nested in value]
    return copy.deepcopy(value)


def normalize_one_shot_usage(
    usage: object,
    *,
    input_key: str,
    output_key: str,
    total_key: str = "total_tokens",
) -> dict[str, int | None]:
    """공급자가 실제로 제공한 안전한 정수 토큰 수만 보존한다."""

    source = usage if isinstance(usage, dict) else {}

    def read(key: str) -> int | None:
        value = source.get(key)
        return value if is_valid_token_count(value) else None

    return {
        "input_tokens": read(input_key),
        "output_tokens": read(output_key),
        "total_tokens": read(total_key),
    }


def _normalize_capability_failure_usage(
    failure: BaseException,
    descriptor: HTTPStructuredOneShotRequestDescriptor,
) -> dict[str, int | None]:
    """미지원 응답이 실제 제공한 usage만 원문 없이 정규화한다."""
    response = getattr(failure, "response", None)
    if response is None:
        return normalize_one_shot_usage(
            None,
            input_key="input_tokens",
            output_key="output_tokens",
        )
    try:
        data = response.json()
    except Exception:
        data = None
    return _http_response_usage(data, descriptor.profile.wire_format)


def _http_response_usage(data, wire: str, *, derive_total: bool = False) -> dict[str, int | None]:
    data = data if isinstance(data, dict) else {}
    source = data.get("usage")
    input_key, output_key, total_key = "input_tokens", "output_tokens", "total_tokens"
    if wire in {"openai_chat", "mistral"}:
        input_key, output_key = "prompt_tokens", "completion_tokens"
    elif wire == "ollama":
        source = data
        input_key, output_key = "prompt_eval_count", "eval_count"
        total_key = "total_tokens" if "total_tokens" in data else "total"
    elif wire == "google_cloud":
        source = data.get("usageMetadata")
        input_key, output_key, total_key = "promptTokenCount", "candidatesTokenCount", "totalTokenCount"
    elif wire == "cohere":
        meta = data.get("meta")
        source = meta.get("billed_units") if isinstance(meta, dict) else None
    elif wire not in {"openai_responses", "anthropic"}:
        source = None
    usage = normalize_one_shot_usage(source, input_key=input_key, output_key=output_key, total_key=total_key)
    if (derive_total and wire != "google_cloud" and isinstance(source, dict) and total_key not in source
            and usage["input_tokens"] is not None and usage["output_tokens"] is not None):
        total = usage["input_tokens"] + usage["output_tokens"]
        usage["total_tokens"] = total if is_valid_token_count(total) else None
    return usage


def _safe_life_record_transport_failure(
    failure: Exception,
    descriptor: HTTPStructuredOneShotRequestDescriptor,
) -> Exception:
    """raw transport 예외를 worker thread 안에서 안전한 신호로 바꾼다."""
    if (
        descriptor.response_mode is not ResponseMode.LEGACY_TAGS
        and is_explicit_structured_output_unsupported(
            failure,
            profile=descriptor.profile,
            response_mode=descriptor.response_mode,
        )
    ):
        safe_failure = StructuredOutputUnsupported(
            descriptor.response_mode,
            provider=_safe_error_provider(descriptor.profile.provider),
        )
        safe_failure.usage = MappingProxyType(
            _normalize_capability_failure_usage(failure, descriptor)
        )
        return safe_failure
    return RuntimeError("life_record_transport_failed")


def _request_life_record_in_transport(
    requester: Callable[
        [HTTPStructuredOneShotRequestDescriptor],
        HTTPStructuredOneShotResponse,
    ],
    descriptor: HTTPStructuredOneShotRequestDescriptor,
) -> HTTPStructuredOneShotResponse:
    """요청과 raw HTTP 분류를 같은 transport thread 안에서 끝낸다."""
    safe_failure = None
    try:
        return requester(descriptor)
    except Exception as failure:
        safe_failure = _safe_life_record_transport_failure(
            failure,
            descriptor,
        )
    raise safe_failure


async def _await_life_record_transport(
    requester: Callable[
        [HTTPStructuredOneShotRequestDescriptor],
        HTTPStructuredOneShotResponse,
    ],
    descriptor: HTTPStructuredOneShotRequestDescriptor,
) -> HTTPStructuredOneShotResponse:
    """취소 시에도 실행 중인 transport thread를 고아로 남기지 않는다."""
    worker = asyncio.create_task(
        asyncio.to_thread(
            _request_life_record_in_transport,
            requester,
            descriptor,
        )
    )
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        if worker.done() and not worker.cancelled():
            try:
                worker.result()
            except BaseException:
                pass
        raise


async def _await_life_record_native_probe(probe: Future) -> ResponseMode | None:
    """waiter 취소가 공유 probe 결과를 취소하지 않게 기다린다."""
    return await asyncio.shield(asyncio.wrap_future(probe))


def _life_record_descriptor_with_mode(
    descriptor: HTTPStructuredOneShotRequestDescriptor,
    response_mode: ResponseMode,
) -> HTTPStructuredOneShotRequestDescriptor:
    return HTTPStructuredOneShotRequestDescriptor(
        request=descriptor.request,
        profile=descriptor.profile,
        capability_key=descriptor.capability_key,
        headers=descriptor.headers,
        response_mode=response_mode,
        timeout_seconds=descriptor.timeout_seconds,
    )


def _one_shot_result_from_response(
    response: HTTPStructuredOneShotResponse,
    *usages: Mapping[str, int | None],
) -> OneShotGenerationResult:
    accumulator = TurnTokenUsageAccumulator()
    for usage in usages:
        accumulator.record(dict(usage))
    normalized_usage = accumulator.snapshot()
    return OneShotGenerationResult(
        text=response.text,
        status=response.status,
        finish_reason=response.finish_reason,
        token_usage=OneShotTokenUsage(
            input_tokens=normalized_usage["input_tokens"],
            output_tokens=normalized_usage["output_tokens"],
            total_tokens=normalized_usage["total_tokens"],
        ),
    )


def _build_summary_prompt(conversation_text: str) -> str:
    """HTTP 공급자 공통 요약 프롬프트를 생성한다."""
    return build_summary_prompt_from_text(conversation_text).prompt


def _extract_error_detail(response, *, allow_raw_body: bool = True) -> str:
    try:
        data = response.json()
    except Exception:
        data = None

    if isinstance(data, dict):
        error = data.get("error")
        nested = error.get("message") if isinstance(error, dict) else error
        detail = data.get("detail")
        for message in (nested, data.get("message"), detail):
            if isinstance(message, str) and message.strip():
                return message.strip()
        if not allow_raw_body and isinstance(detail, list):
            for entry in detail:
                message = entry.get("msg") if isinstance(entry, dict) else None
                if isinstance(message, str) and message.strip():
                    return message.strip()
    elif not allow_raw_body and isinstance(data, str):
        return data.strip()

    text = getattr(response, "text", "")
    if isinstance(text, str) and text.strip():
        if allow_raw_body:
            return text.strip()
        content_type = (getattr(response, "headers", None) or {}).get("Content-Type") or ""
        if content_type.partition(";")[0].strip().lower() == "text/plain":
            return text.strip().splitlines()[0]
    return ""


def _safe_error_provider(provider_name: object) -> str:
    if type(provider_name) is not str:
        return "unknown"
    provider = re.sub(
        r"[^a-z0-9_.-]+",
        "_",
        provider_name.strip().lower(),
    )[:64]
    return provider or "unknown"


def _safe_error_status(response) -> str:
    try:
        status_code = getattr(response, "status_code", None)
    except Exception:
        return "unknown"
    if type(status_code) is int:
        return str(status_code) if 100 <= status_code <= 599 else "unknown"
    if type(status_code) is str:
        candidate = status_code.strip()
        if candidate.isascii() and candidate.isdigit():
            parsed = int(candidate)
            if 100 <= parsed <= 599:
                return str(parsed)
    return "unknown"


def _raise_for_status_with_detail(response, provider_name: str) -> None:
    try:
        response.raise_for_status()
        return
    except requests.HTTPError:
        pass
    provider = _safe_error_provider(provider_name)
    status = _safe_error_status(response)
    raise requests.HTTPError(
        f"provider={provider} status={status} category=http_error",
        response=response,
    ) from None


def _attachment_parts(value):
    """HTTP 대화 본문에서 공급자별 이미지 데이터와 미디어 유형을 꺼낸다."""
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _attachment_parts(item)
        return
    if not isinstance(value, dict):
        return

    image_url = value.get("image_url")
    if isinstance(image_url, dict):
        image_url = image_url.get("url")
    if isinstance(image_url, str) and image_url:
        header, comma, encoded = image_url.partition(",")
        mime = header.split(":", 1)[1].split(";", 1)[0] if comma and ":" in header and ";" in header else ""
        yield encoded if comma else image_url, mime
        return
    for field, mime_field in (("inlineData", "mimeType"), ("source", "media_type")):
        block = value.get(field)
        if isinstance(block, dict) and block.get("data"):
            yield str(block["data"]), str(block.get(mime_field, ""))
            return
    if isinstance(value.get("images"), list):
        for image in value["images"]:
            if image:
                yield str(image), ""
        return
    for nested in value.values():
        yield from _attachment_parts(nested)


class _ChatResponseHTTPError(requests.HTTPError):
    """구조화 미지원 판별용 응답과 PC에 전달할 정제된 오류를 함께 보관한다."""

    def __init__(self, response, public_error):
        super().__init__("chat_request_error", response=response)
        self.public_error = public_error


def _handle_http_error_response(response, url, headers, payload, request_descriptor):
    messages = payload.get("messages", payload.get("input", payload.get("contents", ())))
    images = tuple(image for image, _ in _attachment_parts(messages) if image)
    redact = http_error_text_redactor(url, headers, images, getattr(response, "request", None))
    if debug_logging_enabled():
        try:
            body = response.text
            record_debug_error(
                status_code=response.status_code,
                error_body=redact_http_error_body(body, redact),
            )
        except Exception:
            # 진단 본문을 읽지 못해도 실제 HTTP 오류 상태는 기록한다.
            record_debug_error(status_code=response.status_code)
    if request_descriptor is None:
        return None
    has_manual_image = bool(request_descriptor.context.attachments_metadata and images)
    error_type = ImageRequestHTTPError if has_manual_image else ChatRequestHTTPError
    detail = _extract_error_detail(response, allow_raw_body=False)
    return _ChatResponseHTTPError(response, error_type(_safe_error_status(response), redact(detail)))


def _post_once_with_safe_errors(
    provider_name: str,
    url: str,
    post_request: Callable[..., object],
    debug_model: str | None = None,
    request_descriptor: HTTPFinalRequestDescriptor | None = None,
    *,
    unsearched_payload: dict | None = None,
    **kwargs,
):
    try:
        payload = kwargs.get("json", {})
        if request_descriptor is not None and request_descriptor.prepare_screen_payload is not None:
            # 리디렉션 재전송과 서버가 화면을 반사한 오류 본문의 디버그 저장을 막는다.
            kwargs["allow_redirects"] = False
            request_descriptor.prepare_screen_payload(payload, unsearched_payload)
            return post_request(url, **kwargs)
        model = debug_model or (payload.get("model") if isinstance(payload, dict) else None)
        chat_error = None
        with debug_request("llm", provider_name, model, payload):
            response = post_request(url, **kwargs)
            if request_descriptor is not None or debug_logging_enabled():
                status = getattr(response, "status_code", None)
                if isinstance(status, int) and 400 <= status < 600:
                    chat_error = _handle_http_error_response(
                        response, url, kwargs.get("headers", {}), payload, request_descriptor,
                    )
    except requests.RequestException as failure:
        if isinstance(failure, requests.Timeout):
            error_type = requests.Timeout
        elif isinstance(failure, requests.ConnectionError):
            error_type = requests.ConnectionError
        else:
            error_type = requests.RequestException
    else:
        if chat_error is not None:
            raise chat_error
        return response

    provider = _safe_error_provider(provider_name)
    raise error_type(
        f"provider={provider} status=unknown category=network_error"
    ) from None


def _post_with_safe_errors(
    provider_name: str, url: str, post_request: Callable[..., object],
    debug_model: str | None = None, request_descriptor: HTTPFinalRequestDescriptor | None = None, **kwargs,
):
    descriptor = request_descriptor
    if descriptor is None or descriptor.web_search is None:
        response = _post_once_with_safe_errors(provider_name, url, post_request, debug_model, descriptor, **kwargs)
        if descriptor is not None and descriptor.search_usage is not None and getattr(response, "status_code", 200) < 400:
            descriptor.search_usage.record(_http_response_usage(response.json(), descriptor.context.provider_format, derive_total=True))
        return response

    turn = descriptor.web_search
    wire = descriptor.context.provider_format
    original = kwargs.pop("json")
    can_send = descriptor.screen_available

    def send(payload, *, after_search=False):
        return _post_once_with_safe_errors(
            provider_name, url, post_request, debug_model, descriptor, json=payload,
            unsearched_payload=original if after_search else None, **kwargs,
        )

    def record_usage(response):
        if getattr(response, "status_code", 200) >= 400:
            return None
        data = response.json()
        if descriptor.search_usage is not None:
            descriptor.search_usage.record(_http_response_usage(data, wire, derive_total=True))
        return data

    def record_rejected_usage(response):
        if descriptor.search_usage is not None:
            try:
                usage = _http_response_usage(response.json(), wire, derive_total=True)
            except (ValueError, TypeError):
                return
            if any(value is not None for value in usage.values()):
                descriptor.search_usage.record(usage)

    def send_final(payload):
        response = send(payload, after_search=True)
        record_usage(response)
        return response

    if not descriptor.offer_web_search:
        payload = copy.deepcopy(original)
        if descriptor.attempt.phase != "repair" and turn.result_context and (not can_send or can_send()):
            prepend_search_context(payload, wire, turn.result_context)
        return send_final(payload)

    primary = copy.deepcopy(original)
    declare_search_tool(primary, wire)
    try:
        response = send(primary)
    except _ChatResponseHTTPError as failure:
        response = failure.response
        record_rejected_usage(response)
        if not is_web_search_combination_unsupported(response.status_code, _extract_error_detail(response)):
            raise
    else:
        status = getattr(response, "status_code", 200)
        if status < 400:
            data = record_usage(response)
            if not has_search_call(data, wire):
                return response
            if can_send and not can_send():
                return send_final(copy.deepcopy(original))
            continuation = search_continuation(original, data, wire, turn, can_search=can_send)
            return send_final(continuation) if continuation is not None else response
        record_rejected_usage(response)
        if not is_web_search_combination_unsupported(status, _extract_error_detail(response)):
            return response

    # 구조화 출력 자체는 유지하고 명시적으로 거절된 도구 조합만 직렬 판단으로 돌린다.
    if descriptor.mark_search_unsupported:
        descriptor.mark_search_unsupported()
    fallback = copy.deepcopy(original)
    if not can_send or can_send():
        prepend_search_context(fallback, wire, turn.fallback_context(can_search=can_send))
    return send_final(fallback)


def _normalize_generation_params(params: dict | None) -> dict:
    normalized = dict(DEFAULT_GENERATION_PARAMS)
    if not isinstance(params, dict):
        return normalized

    try:
        normalized["temperature"] = max(0.0, min(2.0, float(params.get("temperature", normalized["temperature"]))))
    except (TypeError, ValueError):
        pass

    try:
        normalized["top_p"] = max(0.0, min(1.0, float(params.get("top_p", normalized["top_p"]))))
    except (TypeError, ValueError):
        pass

    try:
        normalized["max_tokens"] = max(0, int(params.get("max_tokens", normalized["max_tokens"])))
    except (TypeError, ValueError):
        pass

    if "reasoning_effort" in params:
        normalized["reasoning_effort"] = normalize_reasoning_effort(params.get("reasoning_effort"))

    return normalized


class _CommonMixin:
    def _response_output_token_cap(self) -> int:
        return 8192

    def _expanded_output_token_budget(self, current: object) -> int:
        try:
            current_tokens = max(0, int(current or 0))
        except (TypeError, ValueError):
            current_tokens = 0
        cap = self._response_output_token_cap()
        if current_tokens <= 0:
            return cap
        if current_tokens >= cap:
            return current_tokens
        return min(
            cap,
            max(current_tokens + 512, current_tokens * 2),
        )

    def _chat_generation_params(self, params: dict, descriptor: HTTPFinalRequestDescriptor | None) -> dict:
        if descriptor is not None and descriptor.attempt.expand_output_budget:
            return {**params, "max_tokens": self._expanded_output_token_budget(params.get("max_tokens"))}
        return params

    def _summary_output_token_budget(self) -> int:
        """요약은 메타 섹션까지 필요하므로 일반 답변보다 큰 최소 출력 예산을 쓴다."""
        current = 0
        try:
            current = int((getattr(self, "generation_params", {}) or {}).get("max_tokens") or 0)
        except (TypeError, ValueError):
            current = 0
        return max(SUMMARY_MIN_OUTPUT_TOKENS, current)

    @contextmanager
    def _temporary_summary_generation_budget(self):
        original = dict(getattr(self, "generation_params", {}) or {})
        updated = dict(original)
        updated["max_tokens"] = self._summary_output_token_budget()
        self.generation_params = updated
        try:
            yield
        finally:
            self.generation_params = original

    def _summary_retry_prompt(self, prompt: str, missing_sections: list[str]) -> str:
        missing = ", ".join(missing_sections) if missing_sections else "필수 섹션"
        return (
            f"{prompt}\n\n"
            "이전 요약 응답이 중간에 끊겼거나 형식이 불완전했습니다. "
            f"빠진 부분: {missing}. "
            "[SUMMARY], [MASTER_INFO], [ENE_INFO], [MEMORY_META] 네 섹션을 모두 포함해서 처음부터 다시 작성하세요."
        )

    def _request_summary_text(self, prompt: str) -> str:
        with self._temporary_summary_generation_budget():
            response_text = self._request_one_shot_raw(
                prompt,
                request_kind=LLMRequestKind.SUMMARY,
                include_sub_prompt=False,
            )
            if is_complete_summary_response(response_text):
                return response_text

            missing_sections = missing_summary_response_sections(response_text)
            print(f"[LLM] 요약 응답이 불완전해 재시도합니다. missing={missing_sections}")
            return self._request_one_shot_raw(
                self._summary_retry_prompt(prompt, missing_sections),
                request_kind=LLMRequestKind.SUMMARY,
                include_sub_prompt=False,
            )

    def _setting_enabled(self, key: str, default: bool = False) -> bool:
        settings = getattr(self, "settings", None)
        if settings is None:
            return default
        getter = getattr(settings, "get", None)
        if callable(getter):
            try:
                return bool(getter(key, default))
            except Exception:
                return default
        if isinstance(settings, dict):
            return bool(settings.get(key, default))
        return bool(getattr(settings, key, default))

    def _runtime_prompt_settings_source(self):
        """현재 선제 대화 쿨다운 상태를 반영한 프롬프트 설정을 반환한다."""
        return build_runtime_prompt_settings_source(
            getattr(self, "settings", None),
            proactive_manager=getattr(self, "proactive_manager", None),
        )

    def _build_request_context(
        self,
        user_content,
        *,
        provider_format: str,
        request_kind: LLMRequestKind,
        response_mode: ResponseMode = ResponseMode.LEGACY_TAGS,
        schema_version: str = RESPONSE_ENVELOPE_SCHEMA_VERSION,
        include_sub_prompt: bool = True,
        include_history: bool = True,
        attachments_metadata: list[dict] | None = None,
        settings_source: object | None = None,
        history_snapshot: list[dict] | None = None,
        generation_params_snapshot: dict | None = None,
        web_search_decision: bool = False,
    ) -> LLMRequestContext:
        normalized_request_kind = LLMRequestKind(request_kind)
        normalized_response_mode = ResponseMode(response_mode)
        prompt_settings = (
            settings_source
            if settings_source is not None
            else self._runtime_prompt_settings_source()
        )
        history_source = (
            history_snapshot
            if history_snapshot is not None
            else list(getattr(self, "_history", []) or [])
        )
        generation_source = (
            generation_params_snapshot
            if generation_params_snapshot is not None
            else dict(getattr(self, "generation_params", {}) or {})
        )
        attachments = (
            copy.deepcopy(list(attachments_metadata))
            if attachments_metadata is not None
            else self._attachment_metadata_from_content(user_content)
        )
        context = LLMRequestContext(
            provider_format=provider_format,
            request_kind=normalized_request_kind,
            response_mode=normalized_response_mode,
            schema_version=str(schema_version),
            system_prompt=WEB_SEARCH_DECISION_SYSTEM_PROMPT if web_search_decision else build_runtime_system_prompt(
                include_sub_prompt=include_sub_prompt,
                include_analysis_appendix=True,
                settings_source=prompt_settings,
                request_kind=normalized_request_kind,
                response_mode=normalized_response_mode,
            ),
            user_content=user_content,
            history=copy.deepcopy(history_source) if include_history else [],
            attachments_metadata=attachments,
            include_sub_prompt=include_sub_prompt,
            generation_params={**generation_source, "temperature": 0.0} if web_search_decision else dict(generation_source),
        )
        fingerprint = context.fingerprint()
        self._last_request_context_fingerprint = fingerprint
        debug_enabled = (
            bool(prompt_settings.get("debug_llm_context_parity", False))
            if isinstance(prompt_settings, dict)
            else self._setting_enabled("debug_llm_context_parity", False)
        )
        if debug_enabled:
            print(f"[LLM] request context fingerprint: {fingerprint}")
        return context

    def get_last_request_context_fingerprint(self) -> dict:
        """최근 요청 컨텍스트의 privacy-safe fingerprint를 반환한다."""
        return dict(getattr(self, "_last_request_context_fingerprint", {}) or {})

    def _image_context_metadata(self, images_data: list | None) -> list[dict]:
        """이미지 원문 없이 parity 확인에 필요한 최소 메타데이터를 만든다."""
        metadata = []
        for index, image in enumerate(images_data or []):
            if not isinstance(image, dict):
                continue
            data_url = str(image.get("dataUrl", "") or "")
            mime_type = ""
            payload = data_url
            if data_url and "," in data_url:
                header, payload = data_url.split(",", 1)
                if ":" in header and ";" in header:
                    mime_type = header.split(":", 1)[1].split(";", 1)[0]
            byte_count = 0
            digest_source = payload
            if payload:
                try:
                    raw_bytes = base64.b64decode(payload, validate=True)
                    byte_count = len(raw_bytes)
                    digest_source = raw_bytes.hex()
                except (binascii.Error, ValueError):
                    byte_count = len(payload)
            metadata.append(
                {
                    "index": index,
                    "mime_type": mime_type,
                    "byte_count": byte_count,
                    "digest": _fingerprint_payload(digest_source),
                }
            )
        return metadata

    def _image_payload_metadata(self, *, index: int, payload: str, mime_type: str = "") -> dict:
        byte_count = 0
        digest_source = payload
        if payload:
            try:
                raw_bytes = base64.b64decode(payload, validate=True)
                byte_count = len(raw_bytes)
                digest_source = raw_bytes.hex()
            except (binascii.Error, ValueError):
                byte_count = len(payload)
        return {
            "index": index,
            "mime_type": mime_type,
            "byte_count": byte_count,
            "digest": _fingerprint_payload(digest_source),
        }

    def _attachment_metadata_from_content(self, content) -> list[dict]:
        """provider user content 안에 포함된 이미지 첨부를 원문 없이 요약한다."""
        return [
            self._image_payload_metadata(index=index, payload=payload, mime_type=mime_type)
            for index, (payload, mime_type) in enumerate(_attachment_parts(content))
        ]

    def _empty_text_fallback_response(self) -> LLM_RESPONSE_TUPLE:
        return "음... 무슨 일이 있었나봐요.", "confused", None, [], {}, [], "", {}, [], "", None

    def _parse_response_with_empty_fallback(self, response_text: str) -> LLM_RESPONSE_TUPLE:
        if not str(response_text or "").strip():
            return self._empty_text_fallback_response()
        return self._parse_response(response_text)

    def _execute_final_response(
        self,
        requester: Callable[[HTTPFinalRequestDescriptor], str | ProviderResponse],
        *,
        user_content,
        history_user_content,
        provider_format: str,
        attachments_metadata: list[dict] | None = None,
        mood_event_context: Mapping[str, str] | None = None,
        web_search: _HTTPWebSearch | None = None,
    ) -> LLM_RESPONSE_TUPLE:
        """최종 응답을 검증한 뒤 사용자에게 보이는 텍스트만 대화 기록에 저장한다."""
        self._last_response_delivery_metadata = ResponseDeliveryMetadata.empty()
        settings_snapshot = copy.deepcopy(
            _settings_to_dict(self._runtime_prompt_settings_source())
        )
        history_snapshot = copy.deepcopy(list(getattr(self, "_history", []) or []))
        generation_params_snapshot = dict(
            getattr(self, "generation_params", {}) or {}
        )
        attachment_snapshot = (
            copy.deepcopy(list(attachments_metadata))
            if attachments_metadata is not None
            else self._attachment_metadata_from_content(user_content)
        )
        requirements = build_response_requirements(
            settings_snapshot,
            get_parseable_emotions(settings_snapshot),
        )
        profile = ProviderProfile(
            provider=str(
                getattr(self, "provider_name", "custom_api") or "custom_api"
            ),
            wire_format=str(
                getattr(self, "wire_format", provider_format) or provider_format
            ),
            endpoint=str(getattr(self, "endpoint", "") or ""),
            model=str(getattr(self, "model_name", "") or ""),
        )
        capability_key = build_capability_key(profile)
        initial_mode = _HTTP_RESPONSE_CAPABILITY_REGISTRY.resolve(
            profile,
            str(settings_snapshot.get("structured_response_mode", "auto") or "auto"),
            capability_key=capability_key,
        )
        mood_snapshot_provider, mood_preview = _mood_policy_callbacks(
            self,
            enabled=requirements.enable_mood_analysis,
            mood_event_context=mood_event_context,
        )

        turn = web_search.turn if web_search else None
        search_offered = False
        self._last_http_token_usage = web_search.usage if web_search else None

        def mark_search_unsupported():
            self.__dict__.setdefault("_unsupported_web_search", set()).add((capability_key, initial_mode))

        def request_attempt(attempt: ResponseAttempt) -> ProviderResponse:
            nonlocal search_offered
            offer = turn is not None and not search_offered and attempt.phase == "primary"
            search_offered |= offer
            is_repair = attempt.phase == "repair"
            if is_repair:
                request_user_content = build_response_repair_prompt(
                    attempt.preserved_reply,
                    requirements.response_language,
                    requirements.tts_language,
                    attempt.repair_fields,
                    attempt.mode,
                )
                context = LLMRequestContext(
                    provider_format=provider_format,
                    request_kind=LLMRequestKind.FINAL_REPLY,
                    response_mode=attempt.mode,
                    schema_version=RESPONSE_ENVELOPE_SCHEMA_VERSION,
                    system_prompt="",
                    user_content=request_user_content,
                    history=[],
                    attachments_metadata=[],
                    include_sub_prompt=False,
                    generation_params=dict(generation_params_snapshot),
                )
            else:
                context = self._build_request_context(
                    user_content,
                    provider_format=provider_format,
                    request_kind=LLMRequestKind.FINAL_REPLY,
                    response_mode=attempt.mode,
                    attachments_metadata=attachment_snapshot,
                    settings_source=settings_snapshot,
                    history_snapshot=history_snapshot,
                    generation_params_snapshot=generation_params_snapshot,
                )
                if attempt.phase == "policy_regenerate":
                    appendix = build_mood_policy_retry_appendix(
                        attempt.policy_error_code,
                        requirements.response_language,
                    )
                    context = replace(
                        context,
                        system_prompt=f"{context.system_prompt}{appendix}",
                    )
                    self._last_request_context_fingerprint = context.fingerprint()

            schema_name = ""
            schema = None
            if attempt.mode is not ResponseMode.LEGACY_TAGS:
                if is_repair:
                    schema_name = RESPONSE_REPAIR_SCHEMA_NAME
                    schema = get_response_repair_schema(attempt.repair_fields)
                else:
                    schema_name = RESPONSE_ENVELOPE_SCHEMA_NAME
                    schema = get_response_envelope_v1_schema()
            descriptor = HTTPFinalRequestDescriptor(
                context=context,
                attempt=attempt,
                schema_name=schema_name,
                schema=schema,
                timeout_seconds=20.0 if is_repair else 60.0,
                web_search=turn, offer_web_search=offer, mark_search_unsupported=mark_search_unsupported,
                search_usage=web_search.usage if web_search else None,
                screen_search_context=web_search.screen_context if web_search else "",
            )
            public_error = None
            try:
                raw_response = requester(descriptor)
            except requests.HTTPError as failure:
                if (
                    attempt.mode is not ResponseMode.LEGACY_TAGS
                    and is_explicit_structured_output_unsupported(
                        failure,
                        profile=profile,
                        response_mode=attempt.mode,
                    )
                ):
                    raise StructuredOutputUnsupported(
                        attempt.mode,
                        provider=profile.provider,
                    ) from failure
                if not isinstance(failure, _ChatResponseHTTPError):
                    raise
                public_error = failure.public_error
            if public_error is not None:
                raise public_error

            if isinstance(raw_response, str):
                status = (
                    ResponseStatus.COMPLETE
                    if raw_response.strip()
                    else ResponseStatus.EMPTY
                )
                return ProviderResponse(
                    carrier=raw_response,
                    status=status,
                    mode=attempt.mode,
                )
            return raw_response

        def commit_payload(payload: LLM_RESPONSE_TUPLE) -> None:
            self._history = copy.deepcopy(history_snapshot)
            self._remember_turn(
                copy.deepcopy(history_user_content),
                self._assistant_history_content_for_response("", payload),
            )

        try:
            result = execute_final_response(
                request_attempt,
                requirements=requirements,
                initial_mode=initial_mode,
                mark_unsupported=(
                    lambda _mode: _HTTP_RESPONSE_CAPABILITY_REGISTRY.mark_legacy(
                        capability_key
                    )
                ),
                mood_snapshot_provider=mood_snapshot_provider,
                mood_preview=mood_preview,
            )
        except InvalidFinalResponseError:
            fallback = self._empty_text_fallback_response()
            commit_payload(fallback)
            return fallback

        commit_payload(result.payload)
        self._last_response_delivery_metadata = result.metadata
        return result.payload

    def _assistant_history_content_for_response(self, response_text: str, parsed_payload: LLM_RESPONSE_TUPLE) -> str:
        return str(parsed_payload[0] or "")

    def get_last_response_delivery_metadata(self) -> ResponseDeliveryMetadata:
        """마지막으로 검증 완료된 최종 응답의 전달 메타데이터를 반환한다."""
        return getattr(
            self,
            "_last_response_delivery_metadata",
            ResponseDeliveryMetadata.empty(),
        )

    def get_last_token_usage(self) -> dict[str, int | None]:
        """검색 도구를 쓴 턴에 실제로 반환된 사용량만 합산한다."""
        usage = getattr(self, "_last_http_token_usage", None)
        return (usage or TurnTokenUsageAccumulator()).snapshot()

    def _build_life_record_request_descriptor(
        self,
        prompt: str,
    ) -> HTTPStructuredOneShotRequestDescriptor:
        """현재 설정과 fresh schema로 capability별 생활 기록 요청을 고정한다."""
        settings = self._runtime_prompt_settings_source()
        profile = ProviderProfile(
            provider=str(getattr(self, "provider_name", "") or ""),
            wire_format=str(getattr(self, "wire_format", "") or ""),
            endpoint=str(getattr(self, "endpoint", "") or ""),
            model=str(getattr(self, "model_name", "") or ""),
        )
        request = StructuredOneShotRequest(
            kind=LLMRequestKind.LIFE_RECORD,
            prompt=prompt,
            system_instruction=build_life_record_system_instruction(settings),
            schema=get_life_record_output_schema(),
            schema_id=LIFE_RECORD_SCHEMA_ID,
            schema_version=LIFE_RECORD_SCHEMA_VERSION,
            generation_params=dict(getattr(self, "generation_params", {}) or {}),
        )
        capability_key = build_capability_key(
            profile,
            request_kind=request.kind,
            schema_id=request.schema_id,
            schema_version=request.schema_version,
        )
        resolved_mode = _HTTP_RESPONSE_CAPABILITY_REGISTRY.resolve(
            profile,
            str(_settings_to_dict(settings).get("structured_response_mode", "auto") or "auto"),
            schema_version=request.schema_version,
            capability_key=capability_key,
        )
        response_mode = (
            ResponseMode.JSON_SCHEMA
            if resolved_mode is ResponseMode.JSON_SCHEMA
            else ResponseMode.LEGACY_TAGS
        )
        life_record_headers = getattr(self, "_life_record_headers", None)
        headers = (
            life_record_headers()
            if callable(life_record_headers)
            else self._headers()
        )
        return HTTPStructuredOneShotRequestDescriptor(
            request=request,
            profile=profile,
            capability_key=capability_key,
            headers=headers,
            response_mode=response_mode,
        )

    async def _generate_life_record_once(
        self,
        prompt: str,
        requester: Callable[
            [HTTPStructuredOneShotRequestDescriptor],
            HTTPStructuredOneShotResponse,
        ],
    ) -> OneShotGenerationResult:
        """동기 HTTP transport를 capability에 맞춰 최대 두 번 실행한다."""
        setup_failed = False
        descriptor = None
        try:
            descriptor = self._build_life_record_request_descriptor(prompt)
        except Exception:
            setup_failed = True
        if setup_failed or descriptor is None:
            raise RuntimeError("life_record_generation_failed")

        probe_owner = False
        probe = None
        if descriptor.response_mode is not ResponseMode.LEGACY_TAGS:
            while True:
                probe_owner, probe = (
                    _HTTP_RESPONSE_CAPABILITY_REGISTRY.reserve_native_probe(
                        descriptor.capability_key
                    )
                )
                if probe_owner:
                    break
                resolved_mode = await _await_life_record_native_probe(probe)
                if resolved_mode is None:
                    continue
                descriptor = _life_record_descriptor_with_mode(
                    descriptor,
                    resolved_mode,
                )
                break

        capability_failure = None
        response = None
        transport_failed = False
        try:
            response = await _await_life_record_transport(
                requester,
                descriptor,
            )
        except StructuredOutputUnsupported as failure:
            capability_failure = failure
        except asyncio.CancelledError:
            if probe_owner and probe is not None:
                _HTTP_RESPONSE_CAPABILITY_REGISTRY.abandon_native_probe(
                    descriptor.capability_key,
                    probe,
                )
            raise
        except Exception:
            transport_failed = True
        if transport_failed:
            if probe_owner and probe is not None:
                _HTTP_RESPONSE_CAPABILITY_REGISTRY.abandon_native_probe(
                    descriptor.capability_key,
                    probe,
                )
            raise RuntimeError("life_record_generation_failed")

        attempt_usages: list[Mapping[str, int | None]] = []
        if capability_failure is not None:
            if descriptor.response_mode is ResponseMode.LEGACY_TAGS:
                if probe_owner and probe is not None:
                    _HTTP_RESPONSE_CAPABILITY_REGISTRY.abandon_native_probe(
                        descriptor.capability_key,
                        probe,
                    )
                raise RuntimeError("life_record_generation_failed")
            failure_usage = getattr(capability_failure, "usage", {})
            attempt_usages.append(
                failure_usage if isinstance(failure_usage, Mapping) else {}
            )
            if probe_owner and probe is not None:
                _HTTP_RESPONSE_CAPABILITY_REGISTRY.complete_native_probe(
                    descriptor.capability_key,
                    probe,
                    ResponseMode.LEGACY_TAGS,
                )
            else:
                _HTTP_RESPONSE_CAPABILITY_REGISTRY.mark_legacy(
                    descriptor.capability_key
                )
            fallback_descriptor = _life_record_descriptor_with_mode(
                descriptor,
                ResponseMode.LEGACY_TAGS,
            )
            fallback_failed = False
            try:
                response = await _await_life_record_transport(
                    requester,
                    fallback_descriptor,
                )
            except Exception:
                fallback_failed = True
            if fallback_failed:
                raise RuntimeError("life_record_generation_failed")
        elif probe_owner and probe is not None:
            _HTTP_RESPONSE_CAPABILITY_REGISTRY.complete_native_probe(
                descriptor.capability_key,
                probe,
                descriptor.response_mode,
            )

        if response is None:
            raise RuntimeError("life_record_generation_failed")
        attempt_usages.append(response.usage)
        normalization_failed = False
        result = None
        try:
            result = _one_shot_result_from_response(response, *attempt_usages)
        except Exception:
            normalization_failed = True
        if normalization_failed or result is None:
            raise RuntimeError("life_record_generation_failed")
        return result

    def _prompt_language(self) -> str:
        return resolve_prompt_language(settings_source=getattr(self, "settings", None))

    def _build_summary_prompt_for_messages(
        self,
        messages: list,
        loaded_topic_memory_context: str = "",
    ) -> str:
        language = self._prompt_language()
        names = resolve_prompt_persona_names(settings_source=getattr(self, "settings", None), language=language)
        return build_summary_prompt(
            messages,
            user_profile=getattr(self, "user_profile", None),
            language=language,
            assistant_name=names.assistant,
            user_name=names.user,
            loaded_topic_memory_context=loaded_topic_memory_context,
        ).prompt

    def _empty_summary_fallback_response(self) -> tuple[str, list[str], list[str], dict, list]:
        """LLM이 빈 요약을 돌려준 경우 topic 힌트 없이 안전한 fallback을 반환한다."""
        return (
            "대화 내용을 요약하지 못했어요.",
            [],
            [],
            {
                "memory_type": "general",
                "importance_reason": "empty_llm_response",
                "confidence": 0.0,
                "entity_names": [],
            },
            [],
        )

    def _summarize_conversation_from_messages(
        self,
        messages: list,
        loaded_topic_memory_context: str = "",
    ) -> tuple[str, list[str], list[str], dict, list]:
        prompt = self._build_summary_prompt_for_messages(
            messages,
            loaded_topic_memory_context=loaded_topic_memory_context,
        )
        response_text = self._request_summary_text(prompt)
        if not str(response_text or "").strip():
            return self._empty_summary_fallback_response()
        return self._parse_summary_response_with_topic_memory(response_text)

    def _remember_turn(self, user_content, assistant_content) -> None:
        self._history.append({"role": "user", "content": user_content})
        self._history.append({"role": "assistant", "content": assistant_content})

    def _create_web_search_decision_provider(self, usage=None):
        usage = usage or TurnTokenUsageAccumulator()

        def generate(prompt):
            before = usage.attempt_count
            try:
                return self._request_one_shot_raw(
                    prompt, request_kind=LLMRequestKind.DECISION, include_sub_prompt=False,
                    search_decision_usage=usage,
                )
            finally:
                if before == usage.attempt_count:
                    usage.record(None)
        return create_web_search_decision_provider(generate)

    def _one_shot_response_data(self, response, search_decision_usage):
        data = response.json()
        if search_decision_usage is not None:
            search_decision_usage.record(_http_response_usage(data, self.wire_format, derive_total=True))
        return data

    def _to_openai_input_content(self, content) -> list[dict]:
        items = []
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    items.append({"type": "input_text", "text": str(part.get("text", ""))})
                elif part.get("type") == "image_url":
                    image_url = part.get("image_url", {}) or {}
                    url = image_url.get("url")
                    if url:
                        items.append({"type": "input_image", "detail": "auto", "image_url": str(url)})
        if items:
            return items
        return [{"type": "input_text", "text": str(content)}]

    def _to_google_parts_from_history(self, content) -> list[dict]:
        if isinstance(content, list):
            parts = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                text = part.get("text")
                if text is not None:
                    parts.append({"text": str(text)})
                    continue
                inline_data = part.get("inlineData")
                if isinstance(inline_data, dict) and inline_data.get("data"):
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": str(inline_data.get("mimeType", "image/png")),
                                "data": str(inline_data.get("data", "")),
                            }
                        }
                    )
            if parts:
                return parts
        return [{"text": str(content)}]

    def _to_anthropic_blocks_from_history(self, content) -> list[dict]:
        if isinstance(content, list):
            blocks = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    blocks.append({"type": "text", "text": str(block.get("text", ""))})
                    continue
                if block.get("type") == "image":
                    source = block.get("source", {}) or {}
                    if source.get("data"):
                        blocks.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": str(source.get("type", "base64")),
                                    "media_type": str(source.get("media_type", "image/png")),
                                    "data": str(source.get("data", "")),
                                },
                            }
                        )
            if blocks:
                return blocks
        return [{"type": "text", "text": str(content)}]

    def _to_ollama_message_from_history(self, item: dict) -> dict:
        role = str(item.get("role", "user"))
        content = item.get("content", "")
        if role == "user" and isinstance(content, dict):
            message = {"role": role, "content": str(content.get("content", ""))}
            images = [str(image) for image in (content.get("images") or []) if image]
            if images:
                message["images"] = images
            return message
        return {"role": role, "content": str(content)}

    def _parse_analysis_lines(self, raw_block: str) -> Dict[str, str]:
        """analysis 메타 블록의 key=value 줄을 파싱한다."""
        return parse_analysis_lines(raw_block)

    def _extract_analysis_block(self, response_text: str) -> Tuple[str, Dict[str, str]]:
        """응답의 analysis 블록 또는 상단 메타 줄을 분리한다."""
        return extract_analysis_block(response_text)

    def _extract_thought_block(self, response_text: str) -> Tuple[str, str]:
        """응답 본문에서 에네의 짧은 속마음 블록을 분리한다."""
        return extract_thought_metadata(response_text)

    def _extract_goal_update_block(self, response_text: str) -> Tuple[str, Dict[str, str]]:
        """응답 본문에서 목표 업데이트 메타데이터 블록을 분리한다."""
        return extract_goal_update_metadata(response_text)

    def _extract_legacy_japanese_tts_lines(self, text: str) -> Tuple[str, str | None]:
        """구형 일본어 TTS 줄을 표시 텍스트와 분리한다."""
        return extract_legacy_japanese_tts_lines(text)

    def _extract_tts_text(self, text: str) -> Tuple[str, str | None]:
        """명시적 TTS 블록 또는 설정 언어에 따라 TTS용 텍스트를 분리한다."""
        return extract_tts_text(text, settings_source=getattr(self, "settings", None))

    def _build_diary_markdown_prompt(self, message: str, memory_context: str) -> str:
        return build_markdown_document_prompt(
            message,
            memory_context=memory_context,
            language=self._prompt_language(),
        )

    async def generate_markdown_document(self, message: str) -> str:
        memory_context = await self._build_memory_context(message)
        diary_prompt = self._build_diary_markdown_prompt(message, memory_context)
        response_text = self._request_one_shot_raw(
            diary_prompt,
            request_kind=LLMRequestKind.MARKDOWN,
            include_sub_prompt=False,
        )
        return (response_text or "").strip()

    async def generate_diary_completion_reply(
        self,
        context_message: str,
    ) -> LLM_RESPONSE_TUPLE:
        response_text = self._request_one_shot_raw(
            context_message,
            request_kind=LLMRequestKind.PLAIN_TEXT,
            include_sub_prompt=True,
        )
        return self._parse_response(response_text)

    async def generate_note_command_plan(self, context_message: str) -> str:
        memory_context = await self._build_memory_context(context_message)
        enhanced = f"{memory_context}\n\n{context_message}" if memory_context else context_message
        response_text = self._request_one_shot_raw(
            enhanced,
            request_kind=LLMRequestKind.DECISION,
            include_sub_prompt=False,
        )
        return (response_text or "").strip()

    async def generate_note_execution_report(
        self,
        context_message: str,
    ) -> LLM_RESPONSE_TUPLE:
        response_text = self._request_one_shot_raw(
            context_message,
            request_kind=LLMRequestKind.PLAIN_TEXT,
            include_sub_prompt=True,
        )
        return self._parse_response(response_text)

    def _parse_response(self, response_text: str) -> LLM_RESPONSE_TUPLE:
        return parse_llm_response(
            response_text,
            settings_source=getattr(self, "settings", None),
            available_emotions=get_parseable_emotions(settings_source=getattr(self, "settings", None)),
        )

    def _parse_summary_response(self, response_text: str) -> tuple[str, list[str], list[str], dict]:
        return parse_summary_response(response_text)

    def _parse_summary_response_with_topic_memory(self, response_text: str) -> tuple[str, list[str], list[str], dict, list]:
        return parse_summary_response_with_topic_memory(response_text)

    def _is_japanese(self, text: str) -> bool:
        return is_japanese(text)

    async def _build_memory_context(
        self,
        query: str,
        recent_context: str = "",
        head_pat_count_before_message: int | None = None,
        include_life_record_context: bool = False,
        *,
        recent_memory_messages: list[dict] | None = None,
        memory_request_id: str | None = None,
    ) -> str:
        return await build_common_memory_context(
            self,
            query,
            recent_context=recent_context,
            recent_memory_messages=recent_memory_messages,
            memory_request_id=memory_request_id,
            head_pat_count_before_message=head_pat_count_before_message,
            include_life_record_context=include_life_record_context,
        )

    def _web_search_capability(self) -> tuple[ResponseCapabilityKey, ResponseMode] | None:
        profile = ProviderProfile(self.provider_name, self.wire_format, self.endpoint, self.model_name)
        named = profile.provider
        if named == "custom_api":
            official = _official_profile_for_endpoint(profile.wire_format, profile.endpoint)
            named = official[0] if official else ""
        if named not in {"openai", "openrouter", "anthropic"} or profile.wire_format not in {
            "openai_chat", "openai_responses", "anthropic",
        }:
            return None
        key = build_capability_key(profile)
        mode = _HTTP_RESPONSE_CAPABILITY_REGISTRY.resolve(
            profile, _settings_to_dict(getattr(self, "settings", None)).get("structured_response_mode") or "auto",
            capability_key=key,
        )
        return None if mode is ResponseMode.STRICT_TOOL else (key, mode)

    def _prepare_http_search(self, message, *, latest_user_message="", recent_context="", progress_callback=None, can_search=None):
        capability = self._web_search_capability() if self._setting_enabled("web_search_enabled") else None
        compatible = capability is not None and capability not in getattr(self, "_unsupported_web_search", ())
        usage = TurnTokenUsageAccumulator()
        context, turn = prepare_web_search(
            getattr(self, "settings", None), function_calling=compatible,
            message=message, latest_user_message=latest_user_message or "", recent_context=recent_context or "",
            progress_callback=progress_callback, decision_provider=self._create_web_search_decision_provider(usage),
            search_cache=self._get_web_search_cache(), turn_index=self._next_web_search_turn_index(), can_search=can_search,
        )
        manual = _is_manual_search_command(latest_user_message or message)
        if can_search is not None and not manual and usage.attempt_count:
            # 직렬로 받은 검색 결과도 화면을 붙일 때까지 원래 질문과 분리한다.
            return "", _HTTPWebSearch(turn, usage, context)
        return context, _HTTPWebSearch(turn, usage) if turn or usage.attempt_count or manual else None

    def _direct_search(self, message, history_user_content, turn):
        if history_user_content is None and (
            self._setting_enabled("web_search_enabled") or _is_manual_search_command(message)
        ):
            search_context, turn = self._prepare_http_search(message)
            if search_context:
                message = compose_contextual_message(message, web_search_context=search_context)
        return message, turn

    async def _build_searchable_message(
        self,
        message: str,
        *,
        memory_search_text: str | None = None,
        latest_user_message: str | None = None,
        recent_memory_context: str | None = None,
        recent_memory_messages: list[dict] | None = None,
        memory_request_id: str | None = None,
        head_pat_count_before_message: int | None = None,
        include_life_record_context: bool = False,
        progress_callback=None,
        can_search=None,
    ) -> tuple[str, _HTTPWebSearch | None]:
        search_query = str(memory_search_text or "").strip() or message
        primary_query = str(latest_user_message or "").strip() or search_query
        support_context = str(recent_memory_context or "").strip()
        memory_context_kwargs = {
            "recent_context": support_context,
            "head_pat_count_before_message": head_pat_count_before_message,
        }
        if recent_memory_messages is not None:
            memory_context_kwargs["recent_memory_messages"] = recent_memory_messages
        if memory_request_id is not None:
            memory_context_kwargs["memory_request_id"] = memory_request_id
        if include_life_record_context is True:
            memory_context_kwargs["include_life_record_context"] = True
        memory_context = await self._build_memory_context(
            primary_query,
            **memory_context_kwargs,
        )
        web_search_context, turn = self._prepare_http_search(
            message, latest_user_message=latest_user_message,
            recent_context=support_context, progress_callback=progress_callback, can_search=can_search,
        )
        return compose_contextual_message(
            message,
            memory_context=memory_context,
            web_search_context=web_search_context,
        ), turn

    def _get_web_search_cache(self) -> dict:
        cache = getattr(self, "_web_search_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._web_search_cache = cache
        return cache

    def _next_web_search_turn_index(self) -> int:
        current = getattr(self, "_web_search_turn_index", 0)
        try:
            current = int(current)
        except (TypeError, ValueError):
            current = 0
        current += 1
        self._web_search_turn_index = current
        return current

    def _messages_for_openai(
        self,
        user_content,
        include_sub_prompt: bool = True,
        provider_format: str = "openai_chat",
        request_descriptor: HTTPFinalRequestDescriptor | None = None,
    ):
        context = (
            request_descriptor.context
            if request_descriptor is not None
            else self._build_request_context(
                user_content,
                provider_format=provider_format,
                request_kind=LLMRequestKind.FINAL_REPLY,
                include_sub_prompt=include_sub_prompt,
            )
        )
        messages = [{
            "role": "system",
            "content": context.system_prompt,
        }]
        messages.extend(context.history)
        messages.append({"role": "user", "content": context.user_content})
        return messages

    def clear_context(self):
        self._history = []
        self._web_search_cache = {}
        self._web_search_turn_index = 0
        self._last_response_delivery_metadata = ResponseDeliveryMetadata.empty()

    def _get_item_role(self, item) -> str:
        if isinstance(item, dict):
            return str(item.get("role", "")).lower()
        return str(getattr(item, "role", "")).lower()

    def rollback_last_assistant_turn(self) -> bool:
        if len(self._history) < 2:
            return False
        if self._get_item_role(self._history[-1]) != "assistant":
            return False
        if self._get_item_role(self._history[-2]) != "user":
            return False
        self._history = self._history[:-2]
        return True

    def rebuild_context_from_conversation(self, conversation_buffer: list) -> bool:
        try:
            rebuilt = []
            for item in conversation_buffer or []:
                if not item or len(item) < 2:
                    continue
                role = str(item[0]).strip().lower()
                raw_content = str(item[1]) if item[1] is not None else ""
                timestamp = str(item[2]).strip() if len(item) >= 3 and item[2] else ""
                content = prepend_message_time(raw_content, timestamp)
                if role == "assistant":
                    rebuilt.append({"role": "assistant", "content": content})
                elif role == "user":
                    rebuilt.append({"role": "user", "content": content})
            self._history = rebuilt
            return True
        except Exception:
            return False

    def get_conversation_history(self):
        return list(self._history)

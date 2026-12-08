"""검증된 최종 응답을 위한 공급자 중립 오케스트레이터."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable
from uuid import UUID

from .mood_policy import validate_mood_policy
from .response_envelope import (
    LLM_RESPONSE_TUPLE,
    ResponseRequirements,
    decode_response_envelope,
    decode_response_repair,
    get_missing_response_repair_fields,
    has_valid_response_payload,
)
from .response_parser import parse_llm_response
from .response_protocol import (
    InvalidFinalResponseError,
    ProviderRefusalError,
    ProviderResponse,
    RESPONSE_ENVELOPE_SCHEMA_VERSION,
    ResponseDeliveryMetadata,
    ResponseMode,
    ResponseStatus,
    StructuredOutputUnsupported,
)


_OUTPUT_LIMIT_REASONS = frozenset({"length", "max_tokens", "max_output_tokens"})


@dataclass(frozen=True)
class ResponseAttempt:
    phase: str
    mode: ResponseMode
    repair_fields: tuple[str, ...] = ()
    preserved_reply: str = field(default="", repr=False)
    expand_output_budget: bool = False
    policy_error_code: str = ""


@dataclass(frozen=True)
class FinalResponseResult:
    payload: LLM_RESPONSE_TUPLE
    metadata: ResponseDeliveryMetadata
    attempts: tuple[ResponseAttempt, ...]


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


def _decode_provider_response(
    response: ProviderResponse,
    *,
    requirements: ResponseRequirements,
) -> LLM_RESPONSE_TUPLE | None:
    if response.status is not ResponseStatus.COMPLETE:
        return None
    if response.mode is ResponseMode.LEGACY_TAGS:
        return parse_llm_response(
            response.carrier,
            available_emotions=requirements.allowed_emotions,
            requirements=requirements,
        )
    return decode_response_envelope(
        response.carrier,
        requirements=requirements,
    ).payload


def _needs_expanded_output_budget(response: ProviderResponse) -> bool:
    return (
        response.status is ResponseStatus.INCOMPLETE
        and str(response.finish_reason or "").strip().lower() in _OUTPUT_LIMIT_REASONS
    )


def _build_final_result(
    payload: LLM_RESPONSE_TUPLE,
    *,
    mode: ResponseMode,
    schema_version: str,
    attempts: list[ResponseAttempt],
    repair_performed: bool,
) -> FinalResponseResult:
    return FinalResponseResult(
        payload=payload,
        metadata=ResponseDeliveryMetadata(
            response_mode=mode.value,
            schema_version=schema_version,
            promises_authoritative=mode is not ResponseMode.LEGACY_TAGS,
            repair_performed=repair_performed,
        ),
        attempts=tuple(attempts),
    )


def _repair_missing_response_fields(
    requester: Callable[[ResponseAttempt], ProviderResponse],
    *,
    payload: LLM_RESPONSE_TUPLE,
    requirements: ResponseRequirements,
    mode: ResponseMode,
    schema_version: str,
    attempts: list[ResponseAttempt],
) -> FinalResponseResult:
    repair_fields = get_missing_response_repair_fields(
        payload,
        requirements=requirements,
    )
    if not repair_fields:
        return _build_final_result(
            payload,
            mode=mode,
            schema_version=schema_version,
            attempts=attempts,
            repair_performed=False,
        )

    repair_attempt = ResponseAttempt(
        phase="repair",
        mode=mode,
        repair_fields=repair_fields,
        preserved_reply=payload[0],
        expand_output_budget=False,
    )
    attempts.append(repair_attempt)
    try:
        response = requester(repair_attempt)
    except MemoryError:
        raise
    except Exception:
        return _build_final_result(
            payload,
            mode=mode,
            schema_version=schema_version,
            attempts=attempts,
            repair_performed=True,
        )

    repaired_fields: dict[str, str] = {}
    if (
        isinstance(response, ProviderResponse)
        and response.mode is mode
        and response.status is ResponseStatus.COMPLETE
    ):
        repaired_fields = decode_response_repair(
            response.carrier,
            mode=mode,
            fields=repair_fields,
        )

    merged_payload = list(payload)
    if "tts_text" in repair_fields and "tts_text" in repaired_fields:
        merged_payload[2] = repaired_fields["tts_text"]
    if "thought" in repair_fields and "thought" in repaired_fields:
        merged_payload[6] = repaired_fields["thought"]
    return _build_final_result(
        tuple(merged_payload),
        mode=mode,
        schema_version=schema_version,
        attempts=attempts,
        repair_performed=True,
    )


def execute_final_response(
    requester: Callable[[ResponseAttempt], ProviderResponse],
    *,
    requirements: ResponseRequirements,
    initial_mode: ResponseMode = ResponseMode.JSON_SCHEMA,
    mark_unsupported: Callable[[ResponseMode], None] | None = None,
    schema_version: str = RESPONSE_ENVELOPE_SCHEMA_VERSION,
    mood_snapshot_provider: Callable[[], dict[str, object]] | None = None,
    mood_preview: Callable[[dict[str, object]], dict[str, object]] | None = None,
) -> FinalResponseResult:
    """최종 응답을 검증하고 명시적 미지원 또는 무효 응답만 제한 재시도한다."""
    attempts: list[ResponseAttempt] = []
    current_mode = initial_mode
    phase = "primary"
    expand_output_budget = False
    regeneration_used = False
    policy_regeneration_used = False
    policy_error_code = ""
    downgrade_used = False

    while True:
        attempt = ResponseAttempt(
            phase=phase,
            mode=current_mode,
            expand_output_budget=expand_output_budget,
            policy_error_code=policy_error_code,
        )
        attempts.append(attempt)

        try:
            response = requester(attempt)
        except StructuredOutputUnsupported as error:
            if current_mode is ResponseMode.LEGACY_TAGS or downgrade_used:
                raise
            if error.mode is not current_mode:
                raise InvalidFinalResponseError() from None
            if mark_unsupported is not None:
                mark_unsupported(current_mode)
            downgrade_used = True
            current_mode = ResponseMode.LEGACY_TAGS
            continue

        if not isinstance(response, ProviderResponse) or response.mode is not current_mode:
            raise InvalidFinalResponseError()
        finish_reason = str(response.finish_reason or "").strip().lower()
        if response.status is ResponseStatus.REFUSAL or (
            response.status is ResponseStatus.INCOMPLETE
            and finish_reason == "content_filter"
        ):
            raise ProviderRefusalError()

        payload = _decode_provider_response(response, requirements=requirements)
        if has_valid_response_payload(payload):
            assert payload is not None
            analysis = payload[10]
            snapshot: Mapping[object, object] = {}
            if analysis is not None:
                preview_available = False
                if mood_preview is not None:
                    try:
                        preview = mood_preview(analysis)
                    except Exception:
                        preview = None
                    if isinstance(preview, Mapping):
                        snapshot = preview
                        preview_available = True
                if not preview_available and mood_snapshot_provider is not None:
                    try:
                        current_snapshot = mood_snapshot_provider()
                    except Exception:
                        current_snapshot = None
                    if isinstance(current_snapshot, Mapping):
                        snapshot = current_snapshot

            if analysis is not None or policy_regeneration_used:
                decision = validate_mood_policy(
                    payload,
                    snapshot,
                    requirements.response_language,
                    retry_used=policy_regeneration_used,
                )
                if decision.action == "retry":
                    if policy_regeneration_used:
                        raise InvalidFinalResponseError()
                    policy_regeneration_used = True
                    phase = "policy_regenerate"
                    policy_error_code = decision.error_code
                    continue
                decision_payload = decision.payload
                if decision.action == "urgent_fallback" or decision_payload[0] != payload[0]:
                    synchronized_payload = list(decision_payload)
                    synchronized_payload[2] = (
                        decision_payload[0]
                        if requirements.tts_language == requirements.response_language
                        else None
                    )
                    payload = tuple(synchronized_payload)
                else:
                    payload = decision_payload
            return _repair_missing_response_fields(
                requester,
                payload=payload,
                requirements=requirements,
                mode=current_mode,
                schema_version=schema_version,
                attempts=attempts,
            )

        if regeneration_used:
            raise InvalidFinalResponseError()
        regeneration_used = True
        phase = "regenerate"
        policy_error_code = ""
        expand_output_budget = (
            expand_output_budget or _needs_expanded_output_budget(response)
        )

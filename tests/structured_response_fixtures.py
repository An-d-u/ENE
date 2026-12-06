from copy import deepcopy
import json

from src.ai.response_envelope import ResponseRequirements
from src.ai.response_pipeline import execute_final_response
from src.ai.response_protocol import ProviderResponse, ResponseMode, ResponseStatus


_BASE_ENVELOPE = {
    "reply": "중립 합성 답변",
    "emotion": "normal",
    "tts_text": "",
    "events": [],
    "analysis": {
        "user_emotion": "",
        "user_intent": "",
        "interaction_effect": "",
        "bond_delta_hint": "",
        "stress_delta_hint": "",
        "energy_delta_hint": "",
        "valence_delta_hint": "",
        "confidence": "",
        "flags": "",
    },
    "promises": [],
    "thought": "",
    "goal_update": {
        "action": "none",
        "type": "",
        "id": "",
        "title": "",
        "reason": "",
        "completion_reason": "",
    },
    "proactive_conversations": [],
    "gesture": "",
    "mood_analysis": None,
}


def make_valid_envelope(**overrides):
    payload = deepcopy(_BASE_ENVELOPE)
    payload.update(overrides)
    return payload


def valid_envelope_json(**overrides):
    return json.dumps(make_valid_envelope(**overrides), ensure_ascii=False)


def structured_settings(**overrides) -> dict:
    values = {
        "ui_language": "ko",
        "prompt_language": "ko",
        "tts_language": "ko",
        "structured_response_mode": "auto",
        "enable_response_analysis": False,
        "enable_schedule_recognition": False,
        "enable_conversation_promises": False,
        "enable_ene_goals": False,
        "enable_ene_thoughts": False,
        "enable_proactive_conversation": False,
        "enable_synthetic_gestures": False,
    }
    values.update(overrides)
    return values


def make_requirements(**overrides):
    values = {
        "response_language": "ko",
        "tts_language": "ko",
        "require_thought": False,
        "require_tts_text": False,
        "enable_analysis": False,
        "enable_mood": True,
        "enable_mood_analysis": False,
        "enable_events": False,
        "enable_promises": False,
        "enable_goal_update": False,
        "enable_proactive_conversations": False,
        "enable_gesture": False,
        "allowed_emotions": ("normal",),
        "allowed_proactive_cooldown_keys": ("synthetic",),
    }
    values.update(overrides)
    return ResponseRequirements(**values)


def no_repair_requirements():
    return make_requirements()


def thought_enabled_requirements():
    return make_requirements(require_thought=True)


def thought_and_tts_requirements():
    return make_requirements(
        tts_language="ja",
        require_thought=True,
        require_tts_text=True,
    )


def all_enabled_requirements():
    return make_requirements(
        require_thought=True,
        enable_analysis=True,
        enable_events=True,
        enable_promises=True,
        enable_goal_update=True,
        enable_proactive_conversations=True,
        enable_gesture=True,
    )


def repair_json(**fields):
    return json.dumps(fields, ensure_ascii=False)


def provider_response(
    carrier, *, mode=ResponseMode.JSON_SCHEMA, status=ResponseStatus.COMPLETE, finish_reason=""
):
    return ProviderResponse(carrier=carrier, status=status, mode=mode, finish_reason=finish_reason)


def envelope_response(*, mode=ResponseMode.JSON_SCHEMA, **fields):
    return provider_response(valid_envelope_json(**fields), mode=mode)


def repair_response(**fields):
    return provider_response(repair_json(**fields))


class RecordingRequester:
    """준비된 응답을 순서대로 돌려주고 실제 호출 및 기능 캐시 변경을 기록한다."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.attempts = []
        self.marked_unsupported_modes = []

    def __call__(self, attempt):
        self.attempts.append(attempt)
        if not self.outcomes:
            raise AssertionError(f"예정에 없는 공급자 호출이 발생했습니다 ({attempt.phase}).")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    @property
    def phases(self):
        return [attempt.phase for attempt in self.attempts]

    def run(self, requirements=None, **options):
        result = execute_final_response(
            self,
            requirements=no_repair_requirements() if requirements is None else requirements,
            mark_unsupported=self.marked_unsupported_modes.append,
            **options,
        )
        assert result.attempts == tuple(self.attempts)
        return result

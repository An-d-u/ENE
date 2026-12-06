"""HTTP와 Gemini의 기분 정책 검증에 쓰는 합성 이벤트와 관리자 대역."""

from collections.abc import Mapping
from copy import deepcopy


MOOD_SETTINGS = {"enable_response_analysis": True, "enable_mood_system": True}
MOOD_CONTEXT = {
    "event_id": "5ef84bc0-6850-41a5-8fc6-ed21c267370e",
    "occurred_at_utc": "2099-01-01T00:00:00+00:00",
}


def mood_analysis(*, risk="none", stance="cooperative", relation="none"):
    return {
        "event": {
            "kind": "neutral",
            "target_scope": "unknown",
            "relation_category": relation,
            "intensity": 0,
            "clarity": "ambiguous",
            "certainty": "low",
            "controllability": "low",
            "repair_signal": "none",
        },
        "risk_class": risk,
        "proposed_stance": stance,
    }


class _HostileMoodContext(Mapping):
    def __getitem__(self, key):
        raise RuntimeError("synthetic hostile mapping access")

    def __iter__(self):
        raise RuntimeError("synthetic hostile mapping iteration")

    def __len__(self):
        return 2


INVALID_CONTEXTS = [
    MOOD_CONTEXT | {"event_id": "not-a-uuid"},
    MOOD_CONTEXT | {"event_id": MOOD_CONTEXT["event_id"].upper()},
    MOOD_CONTEXT | {"occurred_at_utc": "2099-01-01T00:00:00Z"},
    MOOD_CONTEXT | {"occurred_at_utc": "2099-01-01T00:00:00.000000+00:00"},
    _HostileMoodContext(),
]

CALLBACK_CASES = [
    (True, False, False, "boundary", (0, 1)),
    (False, True, False, "boundary", (1, 0)),
    (False, False, True, "boundary", (1, 0)),
    (True, True, False, "cooperative", (0, 0)),
]


def break_manager_attribute(monkeypatch, client):
    def fail(_client):
        raise RuntimeError("synthetic manager property failure")

    del client.mood_manager
    monkeypatch.setattr(type(client), "mood_manager", property(fail), raising=False)


def _snapshot(*, rupture=False, energy=0.731):
    return {
        "background": {"energy": energy},
        "ruptures": [{"repair_stage": "open", "severity": 0.7, "heat": 0.2}] if rupture else [],
    }


class PreviewingMoodManager:
    def __init__(self, *, fail_preview=False, peek_rupture=False):
        self.preview_calls = []
        self.peek_calls = 0
        self.fail_preview = fail_preview
        self.peek_rupture = peek_rupture

    def preview_event(self, event_id, analysis, occurred_at_utc):
        self.preview_calls.append((event_id, deepcopy(analysis), occurred_at_utc))
        if self.fail_preview:
            raise RuntimeError("synthetic preview failure")
        return _snapshot()

    def peek_snapshot(self):
        self.peek_calls += 1
        return _snapshot(rupture=self.peek_rupture)

    @property
    def get_snapshot(self):
        raise AssertionError("기분 정책에서 get_snapshot에 접근했습니다.")


class UntouchedMoodManager:
    @property
    def preview_event(self):
        raise AssertionError("비활성 기분 정책에서 preview_event에 접근했습니다.")

    @property
    def peek_snapshot(self):
        raise AssertionError("비활성 기분 정책에서 peek_snapshot에 접근했습니다.")


class FaultyCallbackMoodManager:
    def __init__(self, *, fail_peek=False, fail_preview=False):
        self.fail_peek = fail_peek
        self.fail_preview = fail_preview
        self.peek_calls = self.preview_calls = 0

    @property
    def peek_snapshot(self):
        if self.fail_peek:
            raise RuntimeError("synthetic peek property failure")

        def peek():
            self.peek_calls += 1
            return _snapshot(rupture=True, energy=0)

        return peek

    @property
    def preview_event(self):
        if self.fail_preview:
            raise RuntimeError("synthetic preview property failure")

        def preview(_event_id, _analysis, _occurred_at_utc):
            self.preview_calls += 1
            return _snapshot(rupture=True, energy=0)

        return preview

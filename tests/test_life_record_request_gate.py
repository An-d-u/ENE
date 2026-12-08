from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from src.core.bridge_mixins import chat_flow as chat_flow_module
from src.core.bridge_mixins.away import AwayNudgeBridgeMixin
from src.core.bridge_mixins.chat_flow import ChatFlowBridgeMixin
from src.core.bridge_mixins.life_records import (
    LifeRecordBridgeMixin,
    PreparedChatRequest,
)
from src.core.bridge_mixins.promise import PromiseBridgeMixin
from src.core.bridge_mixins.proactive import ProactiveBridgeMixin
from src.core.bridge import WebBridge
from src.ai.life_record_manager import LifeRecordManager
from src.ai.life_record_types import parse_and_validate_life_record_output, stable_life_record_id
from src.core.bridge_state import LifeRecordBridgeState
from src.core.life_session_tracker import AppSessionTracker, InactiveStartCandidate
from src.core.local_time import LocalTimeContext
from tests.bridge_fixtures import FakeWorker
from tests.life_record_runtime_fixtures import LifeWorker, Signal, valid_output, worker_result


NOW = datetime(2026, 8, 7, 10, 0, tzinfo=timezone.utc)


class _Mood:
    def __init__(self) -> None:
        self.events: list[str] = []

    def get_snapshot(self):
        self.events.append("snapshot")
        return {
            "profile": "synthetic",
            "current_mood": "calm",
            "temporary_state": "steady",
            "valence": 0.1,
            "energy": 0.2,
            "bond": 0.3,
            "stress": 0.4,
            "expression_traits": {"unused": True},
            "updated_at": "2026-08-07T09:00:00+00:00",
        }

    def on_user_message(self, *_args, **_kwargs):
        self.events.append("message")
        return self.get_snapshot()


class _Calendar:
    def __init__(self) -> None:
        self.conversation_count = 0
        self.pending_head_pats = 3

    def increment_conversation_count(self) -> None:
        self.conversation_count += 1

    def get_pending_head_pat_count(self) -> int:
        return self.pending_head_pats

    def drain_pending_head_pat_count(self) -> int:
        count = self.pending_head_pats
        self.pending_head_pats = 0
        return count


class _GateBridge(LifeRecordBridgeMixin):
    def __init__(self, *, enabled: bool = True, minutes: int = 60) -> None:
        context = LocalTimeContext("UTC", ZoneInfo("UTC"), lambda: NOW)
        self.life_record_state = LifeRecordBridgeState(
            candidate=InactiveStartCandidate(
                started_at=NOW - timedelta(minutes=minutes),
                source="graceful_exit",
            ),
            life_records_writable=True,
            time_context=context,
            view_timezone="UTC",
        )
        self.settings = {
            "enable_life_records": enabled,
            "life_record_min_inactive_minutes": 60,
        }
        self.mood_manager = _Mood()
        self.life_record_notice = Signal()
        self.request_pending_stage_changed = Signal()
        self.request_pending_changed = Signal()
        self.world = "# 합성 마을\n\n광장과 공방이 있다."
        self.language_calls = 0
        self.committed: list[PreparedChatRequest] = []
        self.started: list[int] = []

    def _load_life_world_for_gate(self) -> str:
        return self.world

    def _resolve_life_prompt_language(self) -> str:
        self.language_calls += 1
        return "ko"

    def _commit_prepared_chat_request(self, request: PreparedChatRequest) -> None:
        self.committed.append(request)

    def _start_auto_life_record_generation(self, operation_id: int) -> None:
        self.started.append(operation_id)


class _ClaimTracker:
    def __init__(self, result, *, writable=True, reason=None, order=None) -> None:
        self.result = result
        self.life_records_writable = writable
        self.reason = reason
        self.order = order
        self.calls = []

    def claim_life_generation(self, summary_id, returned_at):
        self.calls.append((summary_id, returned_at))
        if self.order is not None:
            self.order.append("claim")
        return self.result


def _request(bridge, message="합성 복귀 요청", *, received_at=NOW, request_type="text", **kwargs):
    return bridge._prepare_chat_request(
        received_at=received_at, request_type=request_type, message=message, **kwargs,
    )


def _anchored_bridge(*, claim_succeeds=True, order=None):
    bridge = _GateBridge()
    candidate = InactiveStartCandidate(NOW - timedelta(hours=1), "summary_graceful_exit", "summary-anchor")
    claim = SimpleNamespace(
        summary_id=candidate.summary_id, returned_at=NOW,
        expected_record_id=stable_life_record_id(candidate.started_at, NOW),
    ) if claim_succeeds else None
    bridge.life_record_state.candidate = candidate
    bridge.life_session_tracker = _ClaimTracker(claim, order=order)
    return bridge


def test_exact_threshold_stashes_one_private_frozen_request_before_chat_commit():
    bridge = _GateBridge(minutes=60)
    attachments = [{"name": "sample.txt", "nested": {"size": 3}}]
    request = _request(
        bridge, "합성 인사", received_at=NOW.replace(microsecond=999999),
        attachments=attachments, head_pat_count_before_message=2,
    )
    bridge._dispatch_general_request(request)
    attachments[0]["nested"]["size"] = 7

    assert request.attachments[0]["nested"]["size"] == 3
    assert request.received_at == NOW
    assert request.language == "ko"
    assert set(vars(request.mood_snapshot)) == {"label", "valence", "energy", "bond", "stress", "short_term_mood"}
    assert request.message not in repr(request)
    assert bridge.language_calls == 1
    state = bridge.life_record_state
    assert state.life_gate_open is False
    assert state.pending_request is request
    assert state.phase == "auto_generating"
    assert bridge.committed == []
    assert bridge.mood_manager.events == ["snapshot"]
    assert bridge.request_pending_stage_changed.emitted == [("life_record",)]
    assert bridge.request_pending_changed.emitted == [(True,)]
    assert bridge.started == [state.operation_id]


def test_claim_is_persisted_before_worker_and_snapshotted_for_generation():
    order = []
    bridge = _anchored_bridge(order=order)
    bridge._start_auto_life_record_generation = lambda _id: order.append("worker")

    bridge._dispatch_general_request(_request(bridge))

    assert order == ["claim", "worker"]
    assert bridge.life_session_tracker.calls == [("summary-anchor", NOW)]
    assert bridge.life_record_state.generation_claim is bridge.life_session_tracker.result
    assert bridge.life_record_state.life_gate_open is False


def test_claim_failure_falls_back_without_consuming_anchor():
    bridge = _anchored_bridge(claim_succeeds=False)
    candidate = bridge.life_record_state.candidate
    request = _request(bridge)

    bridge._dispatch_general_request(request)

    assert bridge.life_session_tracker.calls == [("summary-anchor", NOW)]
    assert bridge.started == []
    assert bridge.committed == [request]
    assert bridge.life_record_state.life_gate_open is False
    assert bridge.life_record_state.candidate is candidate


@pytest.mark.parametrize("claim_required", [True, False], ids=["fallback", "normal"])
def test_commit_failure_keeps_gate_and_candidate_available(claim_required):
    bridge = _anchored_bridge(claim_succeeds=False) if claim_required else _GateBridge(minutes=59)
    candidate = bridge.life_record_state.candidate
    bridge._commit_prepared_chat_request = Mock(side_effect=RuntimeError("synthetic commit failure"))

    with pytest.raises(RuntimeError, match="synthetic commit failure"):
        bridge._dispatch_general_request(_request(bridge))

    assert bridge.started == []
    assert bridge.life_record_state.phase == "idle"
    assert bridge.life_record_state.life_gate_open is True
    assert bridge.life_record_state.candidate is candidate


def test_closed_gate_prevents_second_claim_for_same_summary():
    bridge = _anchored_bridge()
    first, second = _request(bridge, "첫 합성 요청"), _request(bridge, "둘째 합성 요청")
    bridge._dispatch_general_request(first)
    bridge.life_record_state.finish_operation(bridge.life_record_state.operation_id)
    bridge._dispatch_general_request(second)

    assert bridge.life_session_tracker.calls == [("summary-anchor", NOW)]
    assert len(bridge.started) == 1
    assert bridge.committed == [second]


def test_skip_decision_commits_once_and_does_not_rearm() -> None:
    bridge = _GateBridge(minutes=59)
    original_candidate = bridge.life_record_state.candidate
    first, second = _request(bridge, "첫 합성 문장"), _request(bridge, "둘째 합성 문장")

    bridge._dispatch_general_request(first)
    assert bridge.life_record_state.candidate is original_candidate
    bridge.life_record_state.candidate = InactiveStartCandidate(
        started_at=NOW - timedelta(hours=3),
        source="graceful_exit",
    )
    bridge._dispatch_general_request(second)

    assert bridge.life_record_state.life_gate_open is False
    assert bridge.started == []
    assert bridge.committed == [first, second]


def test_gate_starts_open_only_for_an_empty_process_buffer() -> None:
    empty_bridge = _GateBridge(minutes=90)
    assert empty_bridge._get_life_record_state().life_gate_open is True

    existing_bridge = _GateBridge(minutes=90)
    existing_bridge.conversation_buffer = [
        ("user", "기존 합성 대화", "2026-08-07 09:59")
    ]

    assert existing_bridge._get_life_record_state().life_gate_open is False


def test_existing_session_message_blocks_life_record_and_commits_normal_reply() -> None:
    bridge = _GateBridge(minutes=90)
    bridge.conversation_buffer = [
        ("user", "기존 합성 대화", "2026-08-07 09:59")
    ]
    request = _request(bridge, "새 합성 요청")

    bridge._dispatch_general_request(request)

    assert bridge.life_record_state.life_gate_open is False
    assert bridge.started == []
    assert bridge.committed == [request]


def test_summary_and_clear_close_gate_without_reopening_it() -> None:
    summary_bridge = WebBridge()
    summary_bridge.llm_client = object()
    summary_bridge.memory_manager = object()
    summary_bridge.conversation_buffer = [
        ("user", "요약할 합성 대화", "2026-08-07 09:58")
    ]
    summary_bridge._start_summary_review_worker = lambda *_args, **_kwargs: object()

    summary_bridge.summarize_now()

    assert summary_bridge.life_record_state.life_gate_open is False

    clear_bridge = WebBridge()
    clear_bridge.conversation_buffer = [
        ("user", "지울 합성 대화", "2026-08-07 09:58")
    ]
    clear_bridge.clear_conversation()

    assert clear_bridge.conversation_buffer == []
    assert clear_bridge.life_record_state.life_gate_open is False

    clear_bridge.clear_conversation()

    assert clear_bridge.life_record_state.life_gate_open is False


def test_empty_world_emits_safe_notice_and_continues_without_lock() -> None:
    bridge = _GateBridge(minutes=90)
    bridge.world = " \n"
    request = _request(bridge, "합성 질문")

    bridge._dispatch_general_request(request)

    assert bridge.life_record_notice.emitted == [("world_empty",)]
    assert bridge.life_record_state.phase == "idle"
    assert bridge.life_record_state.pending_request is None
    assert bridge.started == []
    assert bridge.committed == [request]


def test_busy_arbiter_rejects_without_consuming_pending_or_candidate() -> None:
    bridge = _GateBridge(minutes=90)
    original = _request(bridge, "보류된 합성 요청")
    operation_id = bridge.life_record_state.try_begin_operation(
        "auto_generating",
        pending_request=original,
    )

    before_candidate = bridge.life_record_state.candidate
    assert operation_id is not None
    assert bridge._life_operation_accepts_input() is False
    assert bridge.life_record_state.pending_request is original
    assert bridge.life_record_state.candidate is before_candidate
    assert bridge.life_record_state.life_gate_open is True


def test_operation_id_rejects_stale_callbacks_and_pending_is_taken_once() -> None:
    state = LifeRecordBridgeState()
    request = _request(_GateBridge(), "합성 요청")
    operation_id = state.try_begin_operation(
        "auto_generating",
        pending_request=request,
    )

    assert operation_id == 1
    assert state.matches_operation(operation_id, "auto_generating") is True
    assert state.matches_operation(operation_id + 1, "auto_generating") is False
    assert state.take_pending(operation_id + 1) is None
    assert state.take_pending(operation_id) is request
    assert state.take_pending(operation_id) is None


def test_stale_auto_finalizer_cannot_finalize_current_claim() -> None:
    claim = SimpleNamespace(
        summary_id="current-summary",
        returned_at=NOW,
        expected_record_id="current-record",
    )
    state = LifeRecordBridgeState(
        phase="auto_generating",
        operation_id=2,
        generation_claim=claim,
        generation_claim_operation_id=2,
    )
    tracker_calls = []
    tracker = SimpleNamespace(
        release_life_generation_claim=lambda *args: tracker_calls.append(
            ("release", args)
        ),
        complete_life_generation_claim=lambda *args: tracker_calls.append(
            ("complete", args)
        ),
    )
    dummy = SimpleNamespace(
        life_record_state=state,
        life_session_tracker=tracker,
        _get_life_record_state=lambda: state,
    )

    LifeRecordBridgeMixin._finalize_life_record_operation(dummy, 1)

    assert tracker_calls == []
    assert state.generation_claim is claim
    assert state.generation_claim_operation_id == 2


def test_state_rejects_unknown_read_only_reason_and_releases_finished_worker() -> None:
    with pytest.raises(ValueError, match="^invalid_life_record_read_only_reason$"):
        LifeRecordBridgeState(read_only_reason="raw-provider-error")

    state = LifeRecordBridgeState(worker=object())
    operation_id = state.try_begin_operation("manual_regenerating")
    assert operation_id is not None
    assert state.finish_operation(operation_id) is True
    assert state.worker is None


def test_state_repr_hides_pending_life_world_prompt() -> None:
    private_world = "PRIVATE-LIFE-WORLD-SENTINEL"
    private_error = "PRIVATE-WORKER-ERROR-SENTINEL"

    state = LifeRecordBridgeState(
        pending_world_markdown=private_world,
        worker_error=private_error,
    )

    assert private_world not in repr(state)
    assert private_error not in repr(state)
    assert "pending_world_markdown" not in repr(state)
    assert "worker_error" not in repr(state)


@pytest.mark.parametrize(("slot", "args"), [
    ("send_to_ai", ("/note 합성 명령",)),
    ("send_to_ai_with_attachments", ("합성 요청", "[]")),
    ("send_to_ai_with_images", ("합성 요청", "[]")),
])
def test_busy_send_slots_reject_before_any_side_effect(offline_chat_bridge, monkeypatch, slot, args):
    bridge = offline_chat_bridge
    bridge.calendar_manager = _Calendar()
    bridge.life_record_state.phase = "auto_generating"
    session = bridge.attachment_session
    parsed = Mock(return_value=[])
    worker_start = Mock()
    monkeypatch.setattr("src.core.bridge_mixins.attachments.json.loads", parsed)
    monkeypatch.setattr(bridge, "_start_ai_worker", worker_start)

    getattr(bridge, slot)(*args)

    parsed.assert_not_called()
    worker_start.assert_not_called()
    assert bridge.calendar_manager.conversation_count == 0
    assert bridge.calendar_manager.pending_head_pats == 3
    assert bridge.attachment_session is session
    assert bridge.attachment_session.pending_attachment_cache == {}
    assert bridge.attachment_session.message_attachment_records == {}
    assert bridge.conversation_buffer == []
    assert bridge.life_record_state.life_gate_open is True


def test_idle_tool_command_captures_clock_but_does_not_consume_opportunity(offline_chat_bridge) -> None:
    bridge = offline_chat_bridge
    captured: list[str] = []
    bridge._capture_life_received_at = lambda: captured.append("clock") or NOW
    bridge._handle_note_command = lambda message: message.startswith("/note")

    bridge.send_to_ai("/note 합성 명령")

    assert captured == ["clock"]
    assert bridge.life_record_state.life_gate_open is True


def test_first_general_chat_snapshots_mood_without_preapplying_user_message(offline_chat_bridge) -> None:
    bridge = offline_chat_bridge
    bridge.settings = None
    bridge.calendar_manager = _Calendar()
    bridge.mood_manager = _Mood()
    bridge.life_record_state.life_records_writable = False
    bridge._start_ai_worker = lambda *_args, **_kwargs: None

    bridge.send_to_ai("합성 인사")

    assert bridge.mood_manager.events == ["snapshot"]


def test_attachment_slot_captures_clock_once_and_commits_deep_snapshot(offline_chat_bridge) -> None:
    bridge = offline_chat_bridge
    bridge.life_record_state.life_records_writable = False
    bridge._capture_life_received_at = Mock(return_value=NOW)
    bridge._start_ai_worker = lambda *_args, **_kwargs: None
    captured: list[list[dict]] = []

    def resolve(items):
        captured.append(items)
        items[0]["nested"]["value"] = 99
        return [{
            "id": "synthetic-file",
            "name": "sample.txt",
            "type": "text/plain",
            "category": "document",
            "status": "ready",
            "extractedText": "Synthetic document.",
            "tokenEstimate": 3,
        }]

    bridge._resolve_prepared_attachments = resolve
    bridge.send_to_ai_with_attachments(
        "합성 요청",
        '[{"id":"synthetic-file","nested":{"value":1}}]',
    )

    bridge._capture_life_received_at.assert_called_once_with()
    assert captured[0][0]["nested"]["value"] == 99
    assert "2026-08-07 10:00" in bridge._last_request_payload["message_with_time"]
    assert bridge.conversation_buffer[0][2] == "2026-08-07 10:00"


def test_prepared_text_language_survives_setting_change_in_all_prompt_labels(offline_chat_bridge, monkeypatch) -> None:
    bridge = offline_chat_bridge
    bridge.settings = {"ui_language": "en"}
    bridge.life_record_state.life_records_writable = False
    bridge.conversation_buffer = [("assistant", "Synthetic earlier reply.", "2026-08-07 09:50")]
    bridge._start_ai_worker = lambda *_args, **_kwargs: None
    request = _request(bridge, "Synthetic current request.")
    bridge.settings["ui_language"] = "ja"
    resolve_language = Mock(side_effect=AssertionError("준비된 요청의 언어를 다시 선택했습니다."))
    monkeypatch.setattr(chat_flow_module, "resolve_prompt_language", resolve_language)

    bridge._dispatch_general_request(request)

    payload = bridge._last_request_payload
    resolve_language.assert_not_called()
    assert payload["message_with_time"].startswith("[Current Time: 2026-08-07 10:00]")
    assert "[Message Time: 2026-08-07 09:50]" in payload["recent_memory_context"]
    assert "[ENE] Synthetic earlier reply." in payload["recent_memory_context"]
    assert "[Current User Message] Synthetic current request." in payload["memory_search_text"]
    assert "現在" not in payload["memory_search_text"]


def test_prepared_attachment_language_is_forwarded_to_memory_inputs(offline_chat_bridge) -> None:
    bridge = offline_chat_bridge
    bridge.settings = {"ui_language": "en"}
    bridge.life_record_state.life_records_writable = False
    bridge._start_ai_worker = lambda *_args, **_kwargs: None
    bridge._resolve_prepared_attachments = lambda _items: []
    languages = []

    def build_inputs(message, timestamp, *, language=None):
        languages.append(language)
        return {
            "memory_search_text": message,
            "latest_user_message": message,
            "recent_context_text": timestamp,
        }

    bridge._build_memory_search_inputs = build_inputs
    request = _request(bridge, "Synthetic attachment request.", request_type="attachments", attachments=[])
    bridge.settings["ui_language"] = "ja"

    bridge._dispatch_general_request(request)

    assert languages == ["en"]


@pytest.mark.parametrize(
    "phase",
    [
        "auto_generating",
        "resuming_reply",
        "normal_reply",
        "manual_regenerating",
        "shutting_down",
    ],
)
@pytest.mark.parametrize("entrypoint", ["preview", "delete"])
def test_busy_attachment_management_slots_have_zero_side_effects(
    monkeypatch,
    phase,
    entrypoint,
) -> None:
    bridge = WebBridge()
    bridge.life_record_state.phase = phase
    bridge.attachment_session.message_attachment_records = {
        "synthetic-message": {
            "attachments": [{
                "id": "synthetic-image",
                "category": "image",
                "deleted": False,
                "dataUrl": "data:image/png;base64,synthetic",
            }]
        }
    }
    original_records = bridge.attachment_session.message_attachment_records
    parsed = []
    previews = []
    bridge.attachment_preview_ready.connect(previews.append)
    monkeypatch.setattr(
        "src.core.bridge_mixins.attachments.json.loads",
        lambda value: parsed.append(value) or [],
    )

    if entrypoint == "preview":
        bridge.preview_attachments("[]")
    else:
        bridge.delete_message_attachment("synthetic-message", "synthetic-image")

    item = original_records["synthetic-message"]["attachments"][0]
    assert parsed == []
    assert item["deleted"] is False
    assert item["dataUrl"] == "data:image/png;base64,synthetic"
    assert bridge.attachment_session.pending_attachment_cache == {}
    assert bridge.conversation_buffer == []
    assert previews == []


@pytest.mark.parametrize("method_name,args", [
    ("reroll_last_response", ()),
    ("edit_last_user_message", ("수정된 합성 요청",)),
])
def test_busy_retry_entrypoints_reject_before_rollback(offline_chat_bridge, method_name, args) -> None:
    bridge = offline_chat_bridge
    bridge._last_request_payload = {"type": "text", "message_with_time": "synthetic"}
    bridge.life_record_state.phase = "auto_generating"
    bridge._rollback_last_turn_pair_for_retry = Mock()

    getattr(bridge, method_name)(*args)

    bridge._rollback_last_turn_pair_for_retry.assert_not_called()
    assert bridge._last_request_payload == {
        "type": "text",
        "message_with_time": "synthetic",
    }


def test_general_worker_keeps_normal_reply_until_visible_response_finalizer(monkeypatch):
    # 화면·동반 앱·UI 신호가 없는 호출자도 응답을 표시할 때까지 같은 작업을 유지한다.
    class Chat(ChatFlowBridgeMixin):
        _with_ene_thought_context = staticmethod(lambda text: text)
        _with_tts_output_reminder = staticmethod(lambda text: text)

    monkeypatch.setattr(chat_flow_module, "AIWorker", FakeWorker)
    bridge = Chat()
    bridge.llm_client = object()
    bridge.worker = None
    state = bridge.life_record_state = LifeRecordBridgeState()
    assert bridge._start_ai_worker("synthetic") is True
    operation_id = state.operation_id
    assert state.matches_operation(operation_id, "normal_reply") is True

    bridge.worker.finished.emit()

    assert state.matches_operation(operation_id, "normal_reply") is True
    bridge._finish_normal_operation(operation_id)
    assert state.phase == "idle"


TOOL_STARTS = [
    ("_start_diary_worker", ("합성 일기", "synthetic")),
    ("_start_note_worker", ("합성 노트", "synthetic")),
]


@pytest.mark.parametrize(("method", "args"), TOOL_STARTS)
def test_tool_worker_construction_failure_releases_normal_reply(monkeypatch, method, args):
    # 복구 메서드를 따로 제공하지 않는 호출자도 기본 단계로 복귀해야 한다.
    monkeypatch.setattr(chat_flow_module, "AIWorker", Mock(side_effect=RuntimeError("synthetic failure")))
    dummy = SimpleNamespace(
        life_record_state=LifeRecordBridgeState(), worker=None, llm_client=object(),
        diary_service=object(), note_service=object(), obsidian_manager=object(),
    )

    with pytest.raises(RuntimeError, match="synthetic failure"):
        getattr(ChatFlowBridgeMixin, method)(dummy, *args)

    assert dummy.life_record_state.phase == "idle"


@pytest.mark.parametrize(("method", "args"), [("_start_ai_worker", ("synthetic",)), *TOOL_STARTS])
@pytest.mark.parametrize("stage", ["constructor", "start"])
def test_worker_start_failure_restores_phase_pending_stage_and_reroll(offline_chat_bridge, monkeypatch, method, args, stage):
    bridge = offline_chat_bridge
    fail = Mock(side_effect=RuntimeError(f"synthetic {stage} failure"))
    if stage == "constructor":
        monkeypatch.setattr(chat_flow_module, "AIWorker", fail)
    else:
        monkeypatch.setattr(chat_flow_module.AIWorker, "start", fail)
    bridge._is_rerolling = True
    stages, pending, reroll = [], [], []
    bridge.request_pending_stage_changed.connect(stages.append)
    bridge.request_pending_changed.connect(pending.append)
    bridge.reroll_state_changed.connect(reroll.append)

    with pytest.raises(RuntimeError, match=f"synthetic {stage} failure"):
        getattr(bridge, method)(*args)

    assert bridge.life_record_state.phase == "idle"
    assert bridge.life_record_state.pending_request is None
    assert bridge._is_rerolling is False
    assert stages[-1] == "thinking"
    assert pending[-1] is False
    assert reroll[-1] is False


@pytest.mark.parametrize(("kind", "enqueue"), [
    ("promise", PromiseBridgeMixin._enqueue_due_promise),
    ("proactive", ProactiveBridgeMixin._enqueue_due_proactive_conversation),
])
def test_busy_auto_entrypoints_have_zero_queue_status_and_worker_side_effects(kind, enqueue):
    queue, manager, start = [], SimpleNamespace(set_status=Mock()), Mock()
    dummy = SimpleNamespace(
        life_record_state=LifeRecordBridgeState(phase="auto_generating"),
        worker=None, _life_operation_accepts_input=lambda: False,
        **{f"{kind}_manager": manager, f"{kind}_run_queue": queue,
           f"_should_suppress_duplicate_{kind}_fire": lambda _payload: False,
           f"_start_{kind}_ai_worker": start},
    )

    enqueue(dummy, {"id": f"synthetic-{kind}"})

    assert queue == []
    manager.set_status.assert_not_called()
    start.assert_not_called()


def test_busy_away_check_cannot_start_screen_capture():
    away = SimpleNamespace(
        enable_away_nudge=True, away_check_in_progress=False, user_message_count=1,
        last_user_message_at=NOW - timedelta(hours=2), worker=None,
        _life_operation_accepts_input=lambda: False, _start_away_capture_pipeline=Mock(),
    )

    AwayNudgeBridgeMixin._check_away_nudge_condition(away)

    away._start_away_capture_pipeline.assert_not_called()


@pytest.fixture
def runtime_idle_chat(bridge, tmp_path, request, monkeypatch):
    start = datetime(2099, 8, 7, 10, tzinfo=timezone.utc)
    clock = Mock(return_value=start)
    context = LocalTimeContext("UTC", ZoneInfo("UTC"), clock)
    path = tmp_path / "life_session_state.json"
    tracker = AppSessionTracker(path, time_context=context)
    request.addfinalizer(tracker.release_lease)
    tracker.start_session()
    bridge.life_session_tracker = tracker
    bridge.life_record_manager = LifeRecordManager(tmp_path / "life_records.json", time_context=context)
    bridge.settings = {"enable_life_records": True, "life_record_min_inactive_minutes": 60}
    bridge.life_record_state.time_context = context
    bridge.life_record_state.life_records_writable = True
    bridge._load_life_world_for_gate = lambda: "가상의 공방과 정원이 있다."
    bridge._start_ai_worker = Mock(return_value=True)
    bridge._defer_life_record_worker_finalization = lambda callback: callback()
    monkeypatch.setattr(LifeWorker, "instances", [])
    monkeypatch.setattr("src.core.bridge_mixins.life_records.LifeRecordWorker", LifeWorker)

    def send(minutes, *, attachments=False):
        clock.return_value = start + timedelta(minutes=minutes)
        if attachments:
            bridge.send_to_ai_with_attachments("가상의 도형을 배치한다.", "[]")
        else:
            bridge.send_to_ai("가상의 표본을 살펴본다.")

    return bridge, start, send, clock, lambda: json.loads(path.read_text(encoding="utf-8"))


def _finish_idle_worker(worker, *, succeed=True):
    request = worker.request
    if succeed:
        start, end = request.inactive_started_at, request.returned_at
        output = parse_and_validate_life_record_output(
            valid_output(start=start, end=end), inactive_started_at=start, returned_at=end,
            timezone_name=request.timezone,
        )
        worker.result_ready.emit(request.operation_id, worker_result(request.operation_id, output))
    else:
        worker.error_occurred.emit(request.operation_id, "generation_failed")
    worker.finished.emit()


@pytest.mark.parametrize("succeed", [True, False], ids=["저장", "생성실패"])
def test_running_chat_rearms_after_a_distinct_idle_interval(runtime_idle_chat, succeed):
    bridge, start, send, clock, saved = runtime_idle_chat
    send(0)
    send(59, attachments=True)
    send(58)
    send(118)
    assert LifeWorker.instances == []
    assert saved()["generation_claim"] is None
    before_count = len(bridge.conversation_buffer)
    send(178)
    assert len(LifeWorker.instances) == 1
    worker, = LifeWorker.instances
    beginning, end = start + timedelta(minutes=118), start + timedelta(minutes=178)
    op = bridge.life_record_state.operation_id
    assert worker.request.inactive_started_at == beginning
    assert worker.request.returned_at == end
    assert saved()["generation_claim"]["expected_record_id"] == stable_life_record_id(beginning, end)
    assert len(bridge.conversation_buffer) == before_count
    send(190)
    assert len(LifeWorker.instances) == 1
    _finish_idle_worker(worker, succeed=succeed)
    worker.finished.emit()
    assert len(bridge.conversation_buffer) == before_count + 1
    assert saved()["generation_claim"] is None
    latest = bridge.life_record_manager.latest()
    assert (latest.inactive_start_source if latest else None) == ("conversation_idle" if succeed else None)
    bridge.life_record_state.finish_operation(op)
    send(179)
    assert len(LifeWorker.instances) == 1
    send(239)
    assert len(LifeWorker.instances) == 2
    assert LifeWorker.instances[-1].request.inactive_started_at == start + timedelta(minutes=179)
    # 시작과 슬롯 진입 외에 복귀 판정이나 비동기 완료가 시계를 재조회하지 않는다.
    assert clock.call_count == 9


def test_clear_and_uncommitted_requests_do_not_supply_an_idle_start(runtime_idle_chat):
    bridge, _start, send, _clock, saved = runtime_idle_chat
    send(0)
    bridge.clear_conversation()
    send(75)
    assert not LifeWorker.instances
    bridge._commit_prepared_chat_request = Mock(side_effect=RuntimeError("synthetic"))
    send(90)
    del bridge._commit_prepared_chat_request
    send(135)
    assert len(LifeWorker.instances) == 1
    assert saved()["generation_claim"] is not None


def test_edit_defers_the_next_idle_record_until_a_full_interval(runtime_idle_chat):
    bridge, start, send, clock, _ = runtime_idle_chat
    send(0)
    bridge._rollback_last_turn_pair_for_retry = Mock(return_value=True)
    clock.return_value = start + timedelta(minutes=50)
    bridge._start_ai_worker.return_value = False
    bridge.edit_last_user_message("가상의 격자 순서를 바꾼다.")
    assert bridge.life_record_state.last_chat_activity_at == start
    bridge._start_ai_worker.return_value = True
    bridge.edit_last_user_message("가상의 격자 순서를 정한다.")
    send(70)
    assert not LifeWorker.instances
    send(130)
    worker, = LifeWorker.instances
    assert worker.request.inactive_started_at == start + timedelta(minutes=70)


def test_idle_record_does_not_overlap_after_reply_failure_and_clock_rollback(runtime_idle_chat):
    bridge, start, send, _clock, _saved = runtime_idle_chat
    send(0)
    send(120)
    worker, = LifeWorker.instances
    end = start + timedelta(minutes=120)
    bridge._commit_prepared_chat_request = Mock(side_effect=RuntimeError("synthetic"))
    _finish_idle_worker(worker)
    del bridge._commit_prepared_chat_request
    assert bridge.life_record_state.phase == "idle"
    assert bridge.life_record_manager.latest().returned_at == end
    assert len(bridge.conversation_buffer) == 1

    send(10)
    failed = Mock(side_effect=RuntimeError("synthetic"))
    bridge._commit_prepared_chat_request = failed
    send(121)
    failed.assert_called_once()
    del bridge._commit_prepared_chat_request
    send(121)
    assert len(LifeWorker.instances) == 1
    send(181)
    assert len(LifeWorker.instances) == 2


@pytest.mark.parametrize("pc_protocol", [True, False], ids=["pc", "legacy"])
def test_file_commands_only_refresh_an_already_started_chat(runtime_idle_chat, pc_protocol):
    bridge, start, send, clock, _saved = runtime_idle_chat
    bridge._activate_obsidian_integration = lambda: None
    bridge.obsidian_manager = SimpleNamespace(read_file=lambda _: "가상 도형")

    def command(minutes):
        clock.return_value = start + timedelta(minutes=minutes)
        text = "/obs read sample.md"
        if pc_protocol:
            ref = bridge._new_companion_request_ref()
            result = json.loads(bridge.submit_pc_chat(json.dumps({
                "server_epoch": ref.server_epoch, "conversation_id": ref.conversation_id,
                "request_id": ref.request_id, "text": text,
            })))
            assert result["state"] in {"accepted", "completed"}
        else:
            bridge.send_to_ai(text)

    command(0)
    assert bridge.life_record_state.last_chat_activity_at is None
    assert bridge.life_record_state.life_gate_open
    send(60)
    command(120)
    send(179)
    assert not LifeWorker.instances
    send(239)
    worker, = LifeWorker.instances
    assert worker.request.inactive_started_at == start + timedelta(minutes=179)
    assert clock.call_count == 6


@pytest.mark.parametrize("auto_review", [True, False], ids=["auto", "manual"])
def test_summary_review_preserves_last_user_activity(runtime_idle_chat, auto_review):
    bridge, start, send, _clock, _saved = runtime_idle_chat
    send(0)
    bridge.memory_manager = object()
    bridge._start_summary_review_worker = Mock()
    if auto_review:
        bridge.next_auto_summary_count = 1
        bridge._check_auto_summarize()
    else:
        bridge.summarize_now()
    bridge._start_summary_review_worker.assert_called_once()

    send(60)
    worker, = LifeWorker.instances
    assert worker.request.inactive_started_at == start

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.ai.life_record_manager import LifeRecordManager
from src.ai.life_record_types import parse_and_validate_life_record_output
from src.ai.life_record_prompt import LifeMoodSnapshot
from src.ai.response_protocol import ResponseDeliveryMetadata
from src.core.bridge_mixins.life_records import (
    LifeRecordBridgeMixin,
    PreparedChatRequest,
)
from src.core.bridge import WebBridge
from src.core.bridge_state import LifeRecordBridgeState
from src.core.life_session_tracker import InactiveStartCandidate
from src.core.local_time import resolve_local_time_context

from tests.life_record_runtime_fixtures import END, START, LifeWorker, Signal, valid_output, worker_result


class _Profile:
    def export_life_record_profile(self, max_facts=10):
        assert max_facts == 3
        return {
            "ene_identity": {"identity": ("합성 마을의 기록 담당자다.",)},
            "relationship_tone": ("방문객을 정중하게 맞이한다.",),
            "profile_facts": ({"category": "habit", "content": "아침 산책을 한다."},),
        }


class _Bridge(LifeRecordBridgeMixin):
    def __init__(self, manager, events):
        self.life_record_state = LifeRecordBridgeState(
            candidate=InactiveStartCandidate(START, "graceful_exit"),
            life_gate_open=False,
            life_records_writable=True,
            time_context=resolve_local_time_context("Asia/Seoul").context,
            view_timezone="Asia/Seoul",
        )
        self.life_record_manager = manager
        self.llm_client = SimpleNamespace()
        self.ene_profile = _Profile()
        self.settings = {
            "max_profile_facts_in_context": 3,
            "assistant_display_name": "루미",
            "user_address_name": "여행자",
        }
        self.life_record_notice = Signal(events, "notice")
        self.life_record_items_updated = Signal(events, "items")
        self.request_pending_stage_changed = Signal(events, "stage")
        self.request_pending_changed = Signal(events, "pending")
        self.commits = []
        self.events = events

    def _commit_prepared_chat_request(self, request, *, emit_pending_state=True):
        self.events.append(("commit", request.message, self.life_record_state.phase))
        self.commits.append(request)
        if emit_pending_state:
            self._emit_life_record_stage("thinking")
            self._emit_life_record_pending(True)
        self.life_record_state.transition_operation(
            self.life_record_state.operation_id, "normal_reply"
        )

    def _defer_life_record_worker_finalization(self, callback):
        callback()


class _DeferredBridge(_Bridge):
    def __init__(self, manager, events):
        super().__init__(manager, events)
        self.deferred_finalizers = []

    def _defer_life_record_worker_finalization(self, callback):
        self.deferred_finalizers.append(callback)

    def flush_life_finalizers(self):
        callbacks = tuple(self.deferred_finalizers)
        self.deferred_finalizers.clear()
        for callback in callbacks:
            callback()


def _prepared(message="합성 복귀 인사"):
    return PreparedChatRequest(
        received_at=END,
        language="ko",
        mood_snapshot=LifeMoodSnapshot("calm", 0.1, 0.2, 0.3, 0.4, "steady"),
        request_type="text",
        message=message,
    )


def _output():
    return parse_and_validate_life_record_output(
        valid_output(), inactive_started_at=START, returned_at=END, timezone_name="Asia/Seoul",
    )


@pytest.fixture
def start_flow(tmp_path, monkeypatch):
    events = []

    class OrderedManager(LifeRecordManager):
        def add(self, record):
            events.append(("save", record.id))
            return super().add(record)

    def begin(*, deferred=False, observe_save=False, stage_pending=False, view_zone="Asia/Seoul"):
        manager_type = OrderedManager if observe_save else LifeRecordManager
        bridge_type = _DeferredBridge if deferred else _Bridge
        bridge = bridge_type(manager_type(tmp_path / "life_records.json"), events)
        state = bridge.life_record_state
        state.view_timezone = view_zone
        operation_id = state.try_begin_operation("auto_generating", pending_request=_prepared())
        state.pending_world_markdown = "# 합성 마을\n- 광장\n- 도서관"
        if stage_pending:
            bridge._emit_life_record_stage("life_record")
            bridge._emit_life_record_pending(True)
        bridge._start_auto_life_record_generation(operation_id)
        worker, = LifeWorker.instances
        assert worker.started is True
        assert state.worker is worker
        return bridge, worker, operation_id

    LifeWorker.instances.clear()
    monkeypatch.setattr("src.core.bridge_mixins.life_records.LifeRecordWorker", LifeWorker)
    yield begin
    LifeWorker.instances.clear()


def test_authoritative_reload_retains_the_injected_time_context(tmp_path):
    context = resolve_local_time_context("Asia/Seoul").context
    manager = LifeRecordManager(tmp_path / "life_records.json", time_context=context)
    bridge = _Bridge(manager, [])
    bridge.life_record_state.time_context = context

    assert bridge._reload_authoritative_life_record_manager().time_context is context


def test_auto_start_uses_exact_snapshots_and_never_includes_pending_message(start_flow):
    _bridge, worker, _operation_id = start_flow()
    request = worker.request

    assert request.inactive_started_at == START
    assert request.returned_at == END
    assert request.timezone == "Asia/Seoul"
    assert _prepared().message not in request.prompt
    for expected in ("합성 마을", "아침 산책을 한다.", "루미", "여행자"):
        assert expected in request.prompt


def _saved_update(bridge):
    payload, = [json.loads(event[1]) for event in bridge.events if event[0] == "items"]
    return payload


def test_success_saves_before_update_then_resumes_once_and_accumulates_usage(start_flow):
    bridge, worker, operation_id = start_flow(observe_save=True)
    result = worker_result(operation_id, _output(), usage=(8, 5, 13), attempt_count=2)

    worker.result_ready.emit(operation_id, result)
    assert bridge.commits == []
    assert bridge.life_record_state.worker is worker
    worker.finished.emit()

    names = [event[0] for event in bridge.events]
    assert names.index("save") < names.index("items") < names.index("stage") < names.index("commit")
    payload = _saved_update(bridge)
    latest = bridge.life_record_manager.latest()
    assert payload["record"]["id"] == payload["latest_id"] == latest.id
    assert payload["affected_dates"] == ["2099-08-06", "2099-08-07"]
    assert bridge.life_record_state.prior_token_usage == {
        "input_tokens": 8, "output_tokens": 5, "total_tokens": 13,
    }
    assert bridge.commits == [_prepared()]
    assert bridge.life_record_state.phase == "normal_reply"

    worker.finished.emit()
    worker.result_ready.emit(operation_id, result)
    assert bridge.commits == [_prepared()]
    assert [event[0] for event in bridge.events].count("save") == 1


@pytest.mark.parametrize("terminal_kind", ["result", "error"])
def test_finished_first_defers_until_queued_terminal_signal(start_flow, terminal_kind):
    bridge, worker, operation_id = start_flow(deferred=True)
    success = terminal_kind == "result"

    worker.finished.emit()
    assert bridge.life_record_state.worker is worker
    assert bridge.commits == []
    assert len(bridge.deferred_finalizers) == 1

    if success:
        worker.result_ready.emit(operation_id, worker_result(operation_id, _output(), usage=(2, 3, 5)))
    else:
        result = worker_result(operation_id, status=None, error_code="generation_failed", usage=(2, 3, 5))
        worker.error_occurred.emit(operation_id, result)
    bridge.flush_life_finalizers()

    assert bridge.life_record_state.worker is None
    assert bridge.commits == [_prepared()]
    assert (bridge.life_record_manager.latest() is not None) is success
    assert (("notice", "generation_failed") in bridge.events) is (not success)


def test_first_valid_result_cannot_be_overwritten_by_later_malformed_or_error_signal(start_flow):
    bridge, worker, operation_id = start_flow(deferred=True)
    worker.finished.emit()
    worker.result_ready.emit(operation_id, worker_result(operation_id, _output(), usage=(2, 3, 5)))
    worker.result_ready.emit(operation_id, object())
    worker.error_occurred.emit(operation_id, "generation_failed")
    bridge.flush_life_finalizers()

    assert bridge.life_record_manager.latest() is not None
    assert ("notice", "generation_failed") not in bridge.events
    assert bridge.commits == [_prepared()]


def test_life_record_resume_emits_exact_stage_and_pending_sequence(start_flow):
    bridge, worker, operation_id = start_flow(stage_pending=True)
    worker.result_ready.emit(operation_id, worker_result(operation_id, _output(), usage=(2, 3, 5)))
    worker.finished.emit()

    assert [event for event in bridge.events if event[0] in {"stage", "pending"}] == [
        ("stage", "life_record"), ("pending", True), ("stage", "thinking"),
    ]


def test_saved_update_uses_current_view_timezone_dates(start_flow):
    bridge, worker, operation_id = start_flow(view_zone="America/Los_Angeles")
    worker.result_ready.emit(operation_id, worker_result(operation_id, _output()))
    worker.finished.emit()

    assert _saved_update(bridge)["affected_dates"] == ["2099-08-06"]


def test_public_bridge_declares_life_record_update_signal():
    assert hasattr(WebBridge, "life_record_items_updated")


@pytest.mark.parametrize("failure_kind", ["generation", "save"])
def test_failure_emits_safe_notice_and_resumes_without_replacing_latest(start_flow, monkeypatch, failure_kind):
    bridge, worker, operation_id = start_flow()
    manager = bridge.life_record_manager
    usage = (None, None, None)
    if failure_kind == "save":
        monkeypatch.setattr(manager, "add", Mock(side_effect=RuntimeError("합성 저장 오류 원문")))
        worker.result_ready.emit(operation_id, worker_result(operation_id, _output(), usage=usage))
    else:
        result = worker_result(operation_id, status=None, error_code="private-provider-detail", usage=usage)
        worker.error_occurred.emit(operation_id, result)
    worker.finished.emit()

    assert manager.latest() is None
    assert ("notice", "save_failed" if failure_kind == "save" else "generation_failed") in bridge.events
    assert bridge.commits == [_prepared()]
    for private in ("합성 저장 오류 원문", "private-provider-detail"):
        assert private not in repr(bridge.events)


@pytest.mark.parametrize("stale", ["after-shutdown", "mismatched-payload"])
def test_stale_or_mismatched_result_cannot_save(start_flow, stale):
    bridge, worker, operation_id = start_flow()
    payload_id = operation_id
    if stale == "after-shutdown":
        bridge.life_record_state.begin_shutdown()
    else:
        payload_id += 1
    worker.result_ready.emit(operation_id, worker_result(payload_id, _output()))
    worker.finished.emit()

    assert bridge.life_record_manager.latest() is None
    if stale == "after-shutdown":
        assert bridge.commits == []
        assert bridge.events == []
    else:
        assert ("notice", "generation_failed") in bridge.events


@pytest.fixture
def normal_reply(offline_chat_bridge):
    bridge = offline_chat_bridge
    bridge.settings = None
    worker = SimpleNamespace(response_metadata=ResponseDeliveryMetadata.empty(), isRunning=lambda: False)
    bridge.worker = worker
    operation_id = bridge.life_record_state.try_begin_operation("normal_reply")
    return bridge, worker, operation_id


def _enable_tts(bridge):
    bridge.enable_tts = True
    bridge.tts_client = object()
    bridge.audio_player = object()
    bridge._play_tts = Mock()


@pytest.mark.parametrize("tts", [False, True], ids=["text", "tts-recovered"])
def test_finalizer_releases_pending_and_drains_once_after_message(normal_reply, tts):
    bridge, worker, operation_id = normal_reply
    events = []
    bridge.message_received.connect(lambda *_args: events.append("message"))
    bridge.request_pending_changed.connect(lambda active: events.append(f"pending:{active}"))
    bridge._drain_queues_after_worker_finished = lambda: events.append("drain")
    if tts:
        _enable_tts(bridge)

    bridge._on_response_ready("합성 답변", "normal", "읽을 합성 문장" if tts else "", [], response_worker=worker)
    if tts:
        assert bridge.life_record_state.phase == "normal_reply"
        assert "pending:False" not in events
        bridge._on_tts_error("private-detail")

    assert bridge.life_record_state.phase == "idle"
    assert bridge.life_record_state.operation_id == operation_id
    assert events.count("drain") == 1
    assert events.index("message") < events.index("pending:False") < events.index("drain")


def test_stale_tts_error_cannot_finalize_newer_normal_operation(normal_reply):
    bridge, worker, operation_id = normal_reply
    _enable_tts(bridge)
    bridge._on_response_ready("합성 음성 답변", "normal", "읽을 합성 문장", [], response_worker=worker)

    bridge._on_tts_error("tts_error", operation_id=operation_id + 1)
    assert bridge.life_record_state.phase == "normal_reply"
    assert bridge.reply_delivery.awaiting_display
    bridge._on_tts_error("tts_error", operation_id=operation_id)
    assert bridge.life_record_state.phase == "idle"

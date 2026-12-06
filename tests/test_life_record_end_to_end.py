import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent

from src.ai.life_record_manager import LifeRecordManager
from src.ai.life_record_types import parse_and_validate_life_record_output, stable_life_record_id
from src.ai.response_protocol import ResponseStatus
from src.core.app_paths import save_json_data
from src.core.bridge import WebBridge
from src.core.bridge_mixins import life_records
from src.core.bridge_state import LifeRecordBridgeState
from src.core.life_session_tracker import AppSessionTracker, InactiveStartCandidate
from src.core.local_time import LocalTimeContext
from tests.life_record_fixtures import GENERATION_MOOD, assert_replaced, make_record
from tests.life_record_runtime_fixtures import END, SEOUL, LifeWorker, worker_result


RETURNED_AT = END
STOPPED_AT = datetime(2099, 8, 6, 20, tzinfo=SEOUL)
SUMMARY_SAVED_AT = STOPPED_AT - timedelta(hours=1)


class _Profile:
    def export_life_record_profile(self, max_facts=10):
        assert max_facts == 3
        return {
            "ene_identity": {"identity": ("합성 마을의 기록 안내자",)},
            "relationship_tone": ("방문객에게 차분하게 인사한다.",),
            "profile_facts": ({"category": "habit", "content": "온실의 식물을 살핀다."},),
        }


def _time_context(now=RETURNED_AT):
    return LocalTimeContext("Asia/Seoul", SEOUL, lambda: now)


@pytest.fixture
def make_bridge(tmp_path, monkeypatch, qt_application):
    bundle = tmp_path / "bundle"
    (bundle / "prompts" / "defaults").mkdir(parents=True)
    monkeypatch.setenv("ENE_USER_DATA_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("ENE_BUNDLE_DIR", str(bundle))
    monkeypatch.setattr(LifeWorker, "instances", [])
    monkeypatch.setattr(life_records, "LifeRecordWorker", LifeWorker)
    bridges = []

    def build(candidate=None, *, now=RETURNED_AT, tracker=None, min_inactive_minutes=60):
        if candidate is None:
            candidate = InactiveStartCandidate(STOPPED_AT, "graceful_exit")
        settings = {
            "enable_life_records": True,
            "life_record_min_inactive_minutes": min_inactive_minutes,
            "max_profile_facts_in_context": 3,
            "ui_language": "ko",
            "assistant_display_name": "루미",
            "user_address_name": "여행자",
        }
        bridge = WebBridge(settings=SimpleNamespace(config=settings))
        bridges.append(bridge)
        context = _time_context(now)
        bridge.life_record_manager = LifeRecordManager(
            tmp_path / "life_records.json", time_context=context
        )
        bridge.llm_client = SimpleNamespace(
            life_record_manager=bridge.life_record_manager,
            rollback_last_assistant_turn=Mock(return_value=True),
        )
        bridge.ene_profile = _Profile()
        bridge.life_record_state = LifeRecordBridgeState(
            candidate=candidate,
            life_records_writable=True,
            time_context=context,
            view_timezone="Asia/Seoul",
        )
        if tracker is not None:
            bridge.life_session_tracker = tracker
        bridge._capture_life_received_at = lambda: now
        bridge._load_life_world_for_gate = lambda: "# 합성 마을\n\n- 기록실\n- 온실\n- 작은 광장"
        bridge._resolve_prepared_attachments = lambda _items: [
            {
                "id": "synthetic-file",
                "name": "sample.txt",
                "type": "text/plain",
                "category": "document",
                "status": "ready",
                "extractedText": "Synthetic document content.",
                "tokenEstimate": 3,
            }
        ]
        bridge._handle_obs_command = bridge._handle_diary_command = lambda _message: False
        bridge._handle_note_command = Mock(side_effect=lambda message: message.startswith("/note"))
        bridge._start_ai_worker = Mock(
            side_effect=lambda *a, **kw: bridge._begin_normal_reply_operation() is not None
        )
        bridge._drain_queues_after_worker_finished = Mock()
        return bridge

    yield build
    qt_application.processEvents()
    for bridge in bridges:
        bridge.deleteLater()
        qt_application.sendPostedEvents(bridge, QEvent.Type.DeferredDelete)


@pytest.fixture
def session_source():
    return "summary_graceful_exit"


@pytest.fixture
def session_path(tmp_path, session_source):
    path = tmp_path / "life_session_state.json"
    stopped = session_source == "summary_graceful_exit"
    save_json_data(
        path,
        {
            "version": 2,
            "session_id": str(uuid4()),
            "status": "stopped" if stopped else "running",
            "started_at": (STOPPED_AT - timedelta(hours=2)).isoformat(),
            "last_seen_at": STOPPED_AT.isoformat(),
            "stopped_at": STOPPED_AT.isoformat() if stopped else None,
            "current_summary": {
                "summary_id": str(uuid4()),
                "saved_at": SUMMARY_SAVED_AT.isoformat(),
            },
            "active_anchor": None,
            "generation_claim": None,
        },
    )
    return path


def _read_session(path):
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def _tracker(path, now=RETURNED_AT):
    tracker = AppSessionTracker(path, time_context=_time_context(now))
    try:
        yield tracker
    finally:
        tracker.release_lease()


@pytest.fixture
def resumed_session(session_path, make_bridge):
    """같은 상태 파일에서 실행을 시작하고 블록을 나갈 때 실제 세션 잠금을 해제한다."""

    @contextmanager
    def resume(now=RETURNED_AT, *, min_inactive_minutes=60):
        with _tracker(session_path, now) as tracker:
            candidate = tracker.start_session()
            assert candidate is not None
            yield make_bridge(
                candidate, now=now, tracker=tracker, min_inactive_minutes=min_inactive_minutes
            )

    return resume


def _output(*, suffix="v1", start=STOPPED_AT):
    points = (
        start,
        RETURNED_AT.replace(hour=3),
        RETURNED_AT.replace(hour=7),
        RETURNED_AT.replace(hour=8, minute=30),
        RETURNED_AT,
    )
    entries = [
        {
            "started_at": left.isoformat(),
            "ended_at": right.isoformat(),
            "place": f"합성 장소 {index}",
            "activity": f"중립적인 합성 활동 {suffix}-{index}를 했다.",
        }
        for index, (left, right) in enumerate(pairwise(points), start=1)
    ]
    payload = {
        "entries": entries,
        "ending_state": {"place": "합성 장소 4", "summary": f"합성 활동 {suffix}를 마쳤다."},
    }
    return parse_and_validate_life_record_output(
        json.dumps(payload, ensure_ascii=False),
        inactive_started_at=start,
        returned_at=RETURNED_AT,
        timezone_name="Asia/Seoul",
    )


def _stored_record(start, end, activity):
    mood = dict(GENERATION_MOOD, valence=0.0, energy=0.0, bond=0.0, stress=0.0)
    return make_record(start, end, activity=activity, place="합성 기록실", mood_snapshot=mood)


def _finish(worker, output=None, *, error_code=None, finished_first=False):
    operation = worker.request.operation_id
    result = worker_result(
        operation,
        output,
        error_code=error_code,
        status=None if error_code else ResponseStatus.COMPLETE,
        usage=(7, 5, 12) if output is not None else (None, None, None),
    )
    terminal = worker.error_occurred if error_code else worker.result_ready
    if finished_first:
        worker.finished.emit()
    terminal.emit(operation, result)
    if not finished_first:
        worker.finished.emit()
    QCoreApplication.processEvents()


@pytest.mark.parametrize(
    ("session_source", "first_request"),
    [("summary_graceful_exit", "text"), ("summary_heartbeat_recovery", "attachments")],
)
def test_claimed_recovered_first_chat_covers_full_session_end_interval_without_gaps(
    resumed_session, session_path, session_source, first_request
):
    with resumed_session() as bridge:
        state = bridge.life_record_state
        candidate = state.candidate
        assert candidate.source == session_source
        assert candidate.started_at == STOPPED_AT

        bridge.send_to_ai("/note synthetic-command")
        bridge._handle_note_command.assert_called_once_with("/note synthetic-command")
        assert state.life_gate_open is True

        if first_request == "text":
            bridge.send_to_ai("합성 복귀 인사")
        else:
            bridge.send_to_ai_with_attachments(
                "합성 첨부 확인", json.dumps([{"id": "synthetic-file", "name": "sample.txt"}])
            )
        worker = LifeWorker.instances[-1]
        claim = state.generation_claim
        assert claim.summary_id == candidate.summary_id
        assert claim.expected_record_id == stable_life_record_id(
            candidate.started_at, claim.returned_at
        )
        assert worker.started is True
        assert worker.request.inactive_started_at == STOPPED_AT
        assert worker.request.returned_at == claim.returned_at
        for private in (
            "합성 복귀 인사",
            "합성 첨부 확인",
            "sample.txt",
            "Synthetic document content.",
        ):
            assert private not in worker.request.prompt

        _finish(worker, _output())

        manager = bridge.life_record_manager
        record = manager.latest()
        assert LifeRecordManager(manager.store_path).latest() == record
        persisted = _read_session(session_path)
        assert persisted["generation_claim"] is None
        assert persisted["active_anchor"] is None
        assert state.generation_claim is None
        assert state.candidate is None
        assert record.inactive_started_at == record.entries[0].started_at == STOPPED_AT
        assert record.returned_at == record.entries[-1].ended_at == RETURNED_AT
        assert record.returned_at.astimezone(timezone.utc) - record.inactive_started_at.astimezone(
            timezone.utc
        ) == timedelta(hours=14)
        assert all(left.ended_at == right.started_at for left, right in pairwise(record.entries))

        bridge._start_ai_worker.assert_called_once()
        args, options = bridge._start_ai_worker.call_args
        assert options["include_life_record_context"] is True
        assert options["prior_token_usage"] == {
            "input_tokens": 7,
            "output_tokens": 5,
            "total_tokens": 12,
        }
        assert options["emit_pending_state"] is False
        assert bridge._last_request_payload["type"] == first_request
        assert bridge.conversation_buffer[-1][0] == "user"
        assert len(args) == (1 if first_request == "text" else 2)

        payloads = []
        bridge.life_record_items_updated.connect(payloads.append)
        for day in ("2099-08-06", "2099-08-07"):
            bridge.request_life_records_for_date(day, "query-" + day)
        assert [[item["id"] for item in json.loads(raw)["records"]] for raw in payloads] == [
            [record.id],
            [record.id],
        ]


@pytest.mark.parametrize("failure", ["generation", "validation", "save"])
def test_claim_failure_releases_once_and_keeps_anchor(
    resumed_session, session_path, monkeypatch, failure
):
    with resumed_session() as bridge:
        tracker = bridge.life_session_tracker
        release = Mock(wraps=tracker.release_life_generation_claim)
        monkeypatch.setattr(tracker, "release_life_generation_claim", release)
        if failure == "save":
            monkeypatch.setattr(bridge.life_record_manager, "add", lambda _record: False)

        bridge.send_to_ai("claim 실패 합성 요청")
        worker = LifeWorker.instances[-1]
        claim = bridge.life_record_state.generation_claim
        if failure == "generation":
            _finish(worker, error_code="synthetic_failure")
        elif failure == "validation":
            _finish(worker, None)
        else:
            _finish(worker, _output())

        persisted = _read_session(session_path)
        release.assert_called_once_with(claim.summary_id, claim.expected_record_id)
        assert persisted["generation_claim"] is None
        assert persisted["active_anchor"] is not None
        assert bridge.life_record_state.generation_claim is None
        assert bridge.life_record_state.life_gate_open is False
        assert bridge.life_record_manager.latest() is None
        worker.finished.emit()
        QCoreApplication.processEvents()
        release.assert_called_once()


def test_claim_complete_failure_keeps_record_for_startup_reconciliation(
    resumed_session, session_path, monkeypatch
):
    with resumed_session() as bridge:
        tracker = bridge.life_session_tracker

        def fail_complete(_summary_id, _record_id):
            tracker.life_records_writable = False
            tracker.reason = "session_tracker_degraded"
            return False

        monkeypatch.setattr(tracker, "complete_life_generation_claim", fail_complete)
        bridge.send_to_ai("complete 실패 합성 요청")
        _finish(LifeWorker.instances[-1], _output())

        record = bridge.life_record_manager.latest()
        assert record is not None
        persisted = _read_session(session_path)
        assert persisted["generation_claim"] is not None
        assert persisted["active_anchor"] is not None
        assert bridge.life_record_state.life_records_writable is False
        assert bridge.life_record_state.read_only_reason == "session_tracker_degraded"

    with _tracker(session_path, RETURNED_AT + timedelta(minutes=1)) as recovered:
        candidate = recovered.start_session(
            persisted_record_ids=frozenset({record.id}), record_store_healthy=True
        )
        assert candidate is None
        reconciled = _read_session(session_path)
        assert reconciled["generation_claim"] is None
        assert reconciled["active_anchor"] is None


@pytest.mark.parametrize("stored", [True, False])
def test_restart_anchor_cannot_cover_a_stored_idle_record(
    resumed_session, session_path, stored
):
    early = STOPPED_AT + timedelta(minutes=30)
    with resumed_session(early) as bridge:
        bridge.send_to_ai("아직 이른 합성 요청")
        assert not LifeWorker.instances
        restart_anchor = _read_session(session_path)["active_anchor"]
        assert restart_anchor is not None
        bridge._capture_life_received_at = lambda: RETURNED_AT
        bridge.send_to_ai("같은 실행의 늦은 합성 요청")

        worker, = LifeWorker.instances
        assert worker.request.inactive_started_at == early
        assert bridge._start_ai_worker.call_count == 1
        assert bridge.life_record_state.life_gate_open is False
        persisted = _read_session(session_path)
        assert persisted["active_anchor"] == restart_anchor
        assert persisted["generation_claim"]["idle_started_at"] == early.isoformat()
        if stored:
            _finish(worker, _output(start=early))
        else:
            _finish(worker, error_code="synthetic_failure")
        assert bridge._start_ai_worker.call_count == 2
        assert _read_session(session_path)["active_anchor"] == restart_anchor
        assert bridge.life_session_tracker.stop_session()

    with resumed_session(RETURNED_AT + timedelta(hours=2)) as later:
        assert later.life_record_state.candidate.started_at == STOPPED_AT
        later.send_to_ai("가상의 공방 목록을 연다.")
        assert len(LifeWorker.instances) == (1 if stored else 2)
        assert later._start_ai_worker.call_count == int(stored)
        assert len(later.life_record_manager.records) == int(stored)


@pytest.mark.parametrize(
    ("threshold", "before", "eligible"),
    [(60, 20, 120), (300, 299, 300)],
    ids=["intermediate_run", "threshold_since_exit"],
)
def test_next_run_keeps_anchor_and_measures_threshold_from_session_end(
    resumed_session, threshold, before, eligible
):
    with resumed_session(
        STOPPED_AT + timedelta(minutes=before), min_inactive_minutes=threshold
    ) as early:
        early.send_to_ai("임계값 전의 합성 메시지")
        assert LifeWorker.instances == []
        assert early.life_session_tracker.stop_session() is True

    returned = STOPPED_AT + timedelta(minutes=eligible)
    with resumed_session(returned, min_inactive_minutes=threshold) as later:
        assert later.life_record_state.candidate.started_at == STOPPED_AT
        later.send_to_ai("임계값에 도달한 합성 메시지")
        (worker,) = LifeWorker.instances
        assert worker.request.inactive_started_at == STOPPED_AT
        claim = later.life_record_state.generation_claim
        assert claim.expected_record_id == stable_life_record_id(STOPPED_AT, returned)


def test_same_summary_session_uses_later_exit_as_anchor_timestamp(session_path):
    payload = _read_session(session_path)
    later_exit = STOPPED_AT + timedelta(minutes=25)
    payload.update(last_seen_at=later_exit.isoformat(), stopped_at=later_exit.isoformat())
    save_json_data(session_path, payload)

    with _tracker(session_path) as tracker:
        candidate = tracker.start_session()
        assert candidate is not None
        assert candidate.started_at == later_exit


def test_existing_message_in_current_run_blocks_claim_and_generation(resumed_session, session_path):
    with resumed_session() as bridge:
        bridge.conversation_buffer = [("user", "현재 실행의 기존 합성 메시지", "2099-08-07 09:59")]
        bridge.send_to_ai("현재 실행의 다음 합성 메시지")

        assert LifeWorker.instances == []
        bridge._start_ai_worker.assert_called_once()
        persisted = _read_session(session_path)
        assert persisted["active_anchor"] is not None
        assert persisted["generation_claim"] is None


def test_generation_failure_falls_back_then_reroll_does_not_regenerate(make_bridge):
    bridge = make_bridge()
    start = STOPPED_AT - timedelta(days=1)
    previous = _stored_record(start, start + timedelta(hours=1), "이전 합성 자료를 정리했다.")
    assert bridge.life_record_manager.add(previous)
    notices = []
    bridge.life_record_notice.connect(notices.append)

    bridge.send_to_ai("합성 복귀 질문")
    (worker,) = LifeWorker.instances
    _finish(worker, error_code="synthetic_failure")

    assert bridge.life_record_manager.latest() == previous
    assert notices == ["generation_failed"]
    bridge._start_ai_worker.assert_called_once()
    assert bridge._start_ai_worker.call_args.kwargs["include_life_record_context"] is True

    state = bridge.life_record_state
    state.finish_operation(state.operation_id)
    bridge._append_conversation("assistant", "합성 일반 답변", "2099-08-07 10:00")
    bridge.reroll_last_response()

    assert LifeWorker.instances == [worker]
    bridge.llm_client.rollback_last_assistant_turn.assert_called_once()
    assert bridge._start_ai_worker.call_count == 2
    assert bridge._start_ai_worker.call_args.kwargs["include_life_record_context"] is True


@pytest.mark.parametrize("outcome", ["success", "failure"])
def test_manual_regeneration_replaces_only_after_success(make_bridge, outcome):
    bridge = make_bridge(now=RETURNED_AT + timedelta(minutes=5))
    state = bridge.life_record_state
    marker = SimpleNamespace(
        summary_id="unrelated-summary",
        returned_at=RETURNED_AT,
        expected_record_id="unrelated-record",
    )
    state.generation_claim = marker
    state.generation_claim_operation_id = 999
    tracker = SimpleNamespace(
        release_life_generation_claim=Mock(), complete_life_generation_claim=Mock()
    )
    bridge.life_session_tracker = tracker
    original = _stored_record(STOPPED_AT, RETURNED_AT, "원본 합성 일정을 보냈다.")
    manager = bridge.life_record_manager
    assert manager.add(original)

    bridge.regenerate_latest_life_record(original.id)
    (worker,) = LifeWorker.instances
    if outcome == "success":
        output = _output(suffix="regenerated")
        _finish(worker, output)
        assert_replaced(original, LifeRecordManager(manager.store_path).latest(), output)
    else:
        _finish(worker, error_code="synthetic_failure")
        assert LifeRecordManager(manager.store_path).latest() == original
    tracker.release_life_generation_claim.assert_not_called()
    tracker.complete_life_generation_claim.assert_not_called()
    assert state.generation_claim is marker
    assert state.generation_claim_operation_id == 999


def test_busy_auto_and_manual_operations_reject_competing_inputs_and_queue(make_bridge):
    bridge = make_bridge()
    bridge.send_to_ai("첫 합성 요청")
    assert bridge.life_record_state.phase == "auto_generating"
    (first_worker,) = LifeWorker.instances
    first_note_calls = bridge._handle_note_command.call_args_list.copy()

    bridge.send_to_ai("두 번째 합성 요청")
    bridge.send_to_ai_with_attachments("두 번째 합성 첨부", "not-json")
    bridge._start_proactive_ai_worker = Mock()
    bridge.proactive_run_queue = []
    bridge._enqueue_due_proactive_conversation({"id": "synthetic-proactive"})

    assert LifeWorker.instances == [first_worker]
    bridge._start_ai_worker.assert_not_called()
    bridge._start_proactive_ai_worker.assert_not_called()
    assert bridge._handle_note_command.call_args_list == first_note_calls
    assert bridge.proactive_run_queue == []

    _finish(first_worker, _output())
    state = bridge.life_record_state
    state.finish_operation(state.operation_id)
    record = bridge.life_record_manager.latest()
    bridge.regenerate_latest_life_record(record.id)
    manual_worker = LifeWorker.instances[-1]
    bridge.send_to_ai("수동 재생성 중 합성 요청")
    assert LifeWorker.instances == [first_worker, manual_worker]
    bridge._start_ai_worker.assert_called_once()

    bridge.begin_shutdown()
    QCoreApplication.processEvents()
    bridge.life_record_state = LifeRecordBridgeState(
        life_gate_open=False,
        life_records_writable=True,
        time_context=_time_context(),
        view_timezone="Asia/Seoul",
        phase="normal_reply",
    )
    bridge.regenerate_latest_life_record(record.id)
    assert LifeWorker.instances == [first_worker, manual_worker]


@pytest.mark.parametrize(
    "finished_first", [False, True], ids=["result_finished", "finished_result"]
)
def test_worker_result_and_finished_signal_orders_commit_once(make_bridge, finished_first):
    bridge = make_bridge()
    bridge.send_to_ai("합성 신호 순서 확인")
    (worker,) = LifeWorker.instances
    output = _output()
    _finish(worker, output, finished_first=finished_first)
    worker.finished.emit()
    QCoreApplication.processEvents()

    (record,) = bridge.life_record_manager.records
    assert record.entries == output.entries
    bridge._start_ai_worker.assert_called_once()

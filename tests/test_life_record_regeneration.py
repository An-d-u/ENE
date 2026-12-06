import json
from datetime import datetime, timedelta
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from src.ai.life_record_manager import LifeRecordManager
from src.core.bridge import WebBridge
from src.core.bridge_mixins import life_records
from src.core.bridge_state import LifeRecordBridgeState
from src.core.local_time import resolve_local_time_context
from tests.life_record_fixtures import (
    GENERATION_MOOD,
    assert_replaced,
    make_record,
    replacement_output,
)
from tests.life_record_runtime_fixtures import END, SEOUL, START, LifeWorker, Signal, worker_result


_stored_record = partial(make_record, source="heartbeat_recovery", mood_snapshot=GENERATION_MOOD)


class _Profile:
    def export_life_record_profile(self, max_facts=10):
        return {
            "ene_identity": {"identity": ("현재 합성 기록 안내자",)},
            "relationship_tone": ("현재 합성 방문객을 차분히 맞이한다.",),
            "profile_facts": ({"category": "habit", "content": "현재 합성 온실을 둘러본다."},),
        }


class _Bridge(life_records.LifeRecordBridgeMixin):
    def __init__(self, manager):
        self.events = []
        self.life_record_state = LifeRecordBridgeState(
            life_gate_open=False,
            life_records_writable=True,
            time_context=resolve_local_time_context("UTC").context,
            view_timezone="UTC",
        )
        self.life_record_manager = manager
        self.llm_client = SimpleNamespace(life_record_manager=manager)
        self.ene_profile = _Profile()
        self.settings = {
            "ui_language": "en",
            "assistant_display_name": "Lumi",
            "user_address_name": "Traveler",
        }
        self.life_record_notice = Signal(self.events, "notice")
        self.life_record_items_updated = Signal(self.events, "items")
        self.request_pending_stage_changed = Signal(self.events, "stage")
        self.request_pending_changed = Signal(self.events, "pending")
        self.drains = 0

    def _load_life_world_for_gate(self):
        return "# Current synthetic village\n- Current greenhouse"

    def _defer_life_record_worker_finalization(self, callback):
        callback()

    def _drain_queues_after_worker_finished(self):
        self.drains += 1


@pytest.fixture
def empty_bridge(tmp_path, monkeypatch):
    monkeypatch.setattr(LifeWorker, "instances", [])
    monkeypatch.setattr(life_records, "LifeRecordWorker", LifeWorker)
    return _Bridge(LifeRecordManager(tmp_path / "life_records.json"))


@pytest.fixture
def history(empty_bridge):
    start = datetime(2099, 8, 5, 21, tzinfo=SEOUL)
    previous = _stored_record(
        start, start + timedelta(hours=1), activity="PREVIOUS_SYNTHETIC_SENTINEL"
    )
    latest = _stored_record(START, END, activity="TARGET_SYNTHETIC_SENTINEL")
    for record in (previous, latest):
        assert empty_bridge.life_record_manager.add(record)
    return empty_bridge, previous, latest


def _begin(bridge, target):
    bridge.regenerate_latest_life_record(target.id)
    worker = LifeWorker.instances[-1]
    assert worker.request.operation_id == bridge.life_record_state.operation_id
    return worker


@pytest.fixture
def regenerating(history):
    bridge, _, latest = history
    return bridge, latest, _begin(bridge, latest)


def _items(bridge):
    (payload,) = bridge.life_record_items_updated.emitted[-1]
    return json.loads(payload)


def _emit_result(worker, output, *, usage=(1, 1, 2)):
    operation = worker.request.operation_id
    worker.result_ready.emit(operation, worker_result(operation, output, usage=usage))


def test_public_bridge_declares_regeneration_and_date_query_slots():
    assert hasattr(WebBridge, "request_life_records_for_date")
    assert hasattr(WebBridge, "regenerate_latest_life_record")


def test_date_query_uses_view_timezone_language_request_id_and_global_latest(history):
    bridge, _, latest = history
    bridge.settings["ui_language"] = "ja"
    bridge.life_record_state.view_timezone = "Asia/Seoul"

    bridge.request_life_records_for_date("2099-08-06", "synthetic-request-7")

    payload = _items(bridge)
    assert payload["status"] == "ready"
    assert payload["request_id"] == "synthetic-request-7"
    assert payload["requested_date"] == "2099-08-06"
    assert payload["view_timezone"] == "Asia/Seoul"
    assert payload["language"] == "ja"
    assert [item["id"] for item in payload["records"]] == [latest.id]
    assert payload["latest_id"] == latest.id
    assert payload["life_records_writable"] is True
    assert payload["read_only_reason"] is None


def test_date_query_exposes_only_allowlisted_read_only_capability(history):
    bridge, _, _ = history
    bridge.life_record_state.life_records_writable = False
    for reason, visible in (
        ("session_lease_unavailable", "session_lease_unavailable"),
        ("private-runtime-detail", None),
    ):
        bridge.life_record_state.read_only_reason = reason
        bridge.request_life_records_for_date("2099-08-06", "synthetic-read-only")
        payload = _items(bridge)
        assert payload["life_records_writable"] is False
        assert payload["read_only_reason"] == visible
        if visible is None:
            assert reason not in json.dumps(payload)


@pytest.mark.parametrize("operation", ["query", "regenerate"])
def test_unreadable_store_reports_safe_error_without_replacing_runtime_context(history, operation):
    bridge, _, latest = history
    manager = bridge.life_record_manager
    manager.store_path.write_text("{broken", encoding="utf-8")

    if operation == "query":
        bridge.request_life_records_for_date("2099-08-07", "synthetic-request-8")
    else:
        bridge.regenerate_latest_life_record(latest.id)

    assert bridge.events == [("notice", "read_error")]
    assert bridge.life_record_manager is manager
    assert bridge.llm_client.life_record_manager is manager
    assert manager.latest() == latest


@pytest.mark.parametrize("iso_date", ["", "2099-02-30", "not-a-date"])
def test_date_query_rejects_invalid_date_with_safe_code(empty_bridge, iso_date):
    empty_bridge.request_life_records_for_date(iso_date, "synthetic-request-invalid")
    assert empty_bridge.events == [("notice", "invalid_date")]


def test_regeneration_uses_stored_interval_metadata_and_current_whitelist_context(history):
    bridge, previous, latest = history
    worker = _begin(bridge, latest)

    assert worker.started is True
    assert bridge.life_record_state.phase == "manual_regenerating"
    assert bridge.life_record_state.worker is worker
    request = worker.request
    assert request.inactive_started_at == latest.inactive_started_at
    assert request.returned_at == latest.returned_at
    assert request.timezone == latest.timezone
    assert request.language == "en"
    for expected in (
        "Current synthetic village",
        "Current greenhouse",
        "현재 합성 기록 안내자",
        "현재 합성 온실을 둘러본다.",
        latest.inactive_started_at.isoformat(),
        "Asia/Seoul",
        "English",
    ):
        assert expected in request.prompt
    for record in (previous, latest):
        assert record.entries[0].activity not in request.prompt
    assert bridge.events == [("stage", "life_record_regeneration"), ("pending", True)]


@pytest.mark.parametrize(
    "signal_name", ["request_pending_stage_changed", "request_pending_changed"]
)
def test_manual_start_signal_exception_rolls_back_and_drains_once(history, signal_name):
    bridge, _, latest = history
    getattr(bridge, signal_name).connect(Mock(side_effect=RuntimeError("private-signal-detail")))

    bridge.regenerate_latest_life_record(latest.id)

    state = bridge.life_record_state
    assert state.phase == "idle"
    assert state.pending_request is None
    assert state.worker is None
    assert bridge.drains == 1
    assert ("pending", False) in bridge.events
    assert "private-signal-detail" not in repr(bridge.events)


def test_regeneration_uses_stored_dst_timezone_instead_of_current_view_timezone(empty_bridge):
    zone = ZoneInfo("America/New_York")
    target = _stored_record(
        datetime(2026, 11, 1, 0, tzinfo=zone), datetime(2026, 11, 1, 3, tzinfo=zone)
    )
    assert empty_bridge.life_record_manager.add(target)
    empty_bridge.life_record_state.view_timezone = "Asia/Tokyo"

    request = _begin(empty_bridge, target).request

    assert request.timezone == "America/New_York"
    assert "2026-11-01T00:00:00-04:00" in request.prompt
    assert "2026-11-01T03:00:00-05:00" in request.prompt
    assert "Asia/Tokyo" not in request.prompt


def test_regeneration_updated_at_advances_by_instant_across_dst_gap(empty_bridge):
    zone = ZoneInfo("America/New_York")
    start = datetime(2099, 3, 8, 1, tzinfo=zone)
    target = _stored_record(start, start.replace(minute=59, second=59))
    assert empty_bridge.life_record_manager.add(target)

    _begin(empty_bridge, target)

    pending = empty_bridge.life_record_state.pending_request
    assert pending.updated_at.isoformat() == "2099-03-08T03:00:00-04:00"


def test_success_replaces_same_id_after_finished_and_updates_runtime_and_panel(regenerating):
    bridge, latest, worker = regenerating
    path = bridge.life_record_manager.store_path
    bridge.settings["ui_language"] = "ja"
    output = replacement_output(latest)

    _emit_result(worker, output, usage=(4, 5, 9))
    assert bridge.life_record_manager.latest() == LifeRecordManager(path).latest() == latest
    assert bridge.life_record_state.worker is worker
    worker.finished.emit()

    current = bridge.life_record_manager.latest()
    assert_replaced(latest, current, output)
    assert (
        bridge.llm_client.life_record_manager.latest()
        == LifeRecordManager(path).latest()
        == current
    )
    payload = _items(bridge)
    assert payload["record"]["id"] == latest.id
    assert payload["record"]["locale"] == "en"
    assert payload["affected_dates"] == ["2099-08-06", "2099-08-07"]
    assert payload["latest_id"] == latest.id
    assert bridge.life_record_state.phase == "idle"
    assert bridge.drains == 1
    assert bridge.events[-1] == ("pending", False)


@pytest.mark.parametrize("failure_step", ["serialization", "signal"])
def test_post_commit_panel_failure_keeps_committed_context(regenerating, monkeypatch, failure_step):
    bridge, latest, worker = regenerating
    failing_call = Mock(side_effect=RuntimeError("private-refresh-detail"))
    if failure_step == "serialization":
        monkeypatch.setattr(LifeRecordManager, "to_public_dict", failing_call)
    else:
        bridge.life_record_items_updated.connect(failing_call)

    output = replacement_output(latest)
    _emit_result(worker, output)
    worker.finished.emit()

    committed = LifeRecordManager(bridge.life_record_manager.store_path).latest()
    assert_replaced(latest, committed, output)
    assert (
        bridge.life_record_manager.latest()
        == bridge.llm_client.life_record_manager.latest()
        == committed
    )
    assert ("notice", "refresh_failed") in bridge.events
    assert ("notice", "save_failed") not in bridge.events
    assert "private-refresh-detail" not in repr(bridge.events)


@pytest.mark.parametrize(
    ("phase", "read_only_reason", "notice"),
    [
        ("idle", "session_lease_unavailable", "session_lease_unavailable"),
        ("idle", "session_tracker_degraded", "session_tracker_degraded"),
        ("idle", "timezone_unavailable", "timezone_unavailable"),
        ("idle", "private-runtime-detail", "read_only"),
        ("normal_reply", None, "busy"),
        ("auto_generating", None, "busy"),
    ],
)
def test_regeneration_rejects_read_only_and_busy_without_mutation(
    history, phase, read_only_reason, notice
):
    bridge, previous, latest = history
    state = bridge.life_record_state
    state.phase = phase
    state.life_records_writable = read_only_reason is None
    state.read_only_reason = read_only_reason

    bridge.regenerate_latest_life_record(latest.id)

    assert bridge.life_record_manager.records == (latest, previous)
    assert bridge.events == [("notice", notice)]
    assert LifeWorker.instances == []


def test_regeneration_rejects_past_and_missing_ids_without_mutation(history):
    bridge, previous, latest = history

    bridge.regenerate_latest_life_record(previous.id)
    bridge.regenerate_latest_life_record("synthetic-missing-id")

    assert bridge.life_record_manager.latest() == latest
    assert bridge.events == [("notice", "not_latest"), ("notice", "not_latest")]


def test_duplicate_regeneration_is_rejected_without_starting_another_worker(regenerating):
    bridge, latest, worker = regenerating
    bridge.regenerate_latest_life_record(latest.id)

    assert LifeWorker.instances == [worker]
    assert bridge.life_record_state.phase == "manual_regenerating"
    assert bridge.events[-1] == ("notice", "busy")


def test_record_changed_while_worker_runs_rejects_stale_result(regenerating):
    bridge, latest, worker = regenerating
    path = bridge.life_record_manager.store_path
    updated = LifeRecordManager(path).replace_latest(
        latest.id,
        replacement_output(latest, activity="먼저 저장한 합성 활동"),
        latest.updated_at + timedelta(minutes=1),
    )

    _emit_result(worker, replacement_output(latest))
    worker.finished.emit()

    assert bridge.life_record_manager.latest() == latest
    assert LifeRecordManager(path).latest() == updated
    assert updated.revision == latest.revision + 1
    assert ("notice", "save_failed") in bridge.events


@pytest.mark.parametrize(
    ("failure", "notice"),
    [("generation", "generation_failed"), ("save", "save_failed"), ("cancel", "cancelled")],
)
def test_failure_cancel_and_save_error_keep_original_and_release_once(
    history, monkeypatch, failure, notice
):
    bridge, _, latest = history
    manager = bridge.life_record_manager
    original = manager.store_path.read_bytes()
    worker = _begin(bridge, latest)
    if failure == "generation":
        op = worker.request.operation_id
        result = worker_result(
            op, status=None, usage=(None, None, None), error_code="private-synthetic-detail"
        )
        worker.error_occurred.emit(op, result)
    elif failure == "save":
        monkeypatch.setattr(
            "src.ai.life_record_manager.app_paths.save_json_data",
            Mock(side_effect=OSError("private-save-detail")),
        )
        _emit_result(worker, replacement_output(latest))
    else:
        worker.requestInterruption()
    worker.finished.emit()

    assert manager.store_path.read_bytes() == original
    assert manager.latest() == bridge.llm_client.life_record_manager.latest() == latest
    assert bridge.life_record_state.phase == "idle"
    assert bridge.drains == 1
    assert ("notice", notice) in bridge.events
    assert "private" not in repr(bridge.events)


def test_stale_duplicate_signals_and_shutdown_have_no_side_effects(regenerating):
    bridge, latest, worker = regenerating
    op = worker.request.operation_id
    result = worker_result(op, replacement_output(latest))
    bridge.life_record_state.begin_shutdown()

    worker.result_ready.emit(op, result)
    worker.error_occurred.emit(op, result)
    worker.finished.emit()

    assert bridge.life_record_manager.latest() == latest
    assert bridge.life_record_state.phase == "shutting_down"
    assert bridge.life_record_state.worker is None
    assert bridge.drains == 0
    assert not [event for event in bridge.events if event[0] in {"items", "notice"}]

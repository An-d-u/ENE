from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import UUID

import pytest
from PyQt6.QtCore import QLockFile

from src.ai.life_record_types import stable_life_record_id
from src.core import life_session_tracker
from src.core.life_session_tracker import (
    AppSessionTracker, ApprovedSummaryState, InactiveStartCandidate, LifeGenerationClaim,
)
from src.core.local_time import (
    TIMEZONE_UNAVAILABLE, UTC_ZONE, LocalTimeContext, LocalTimeResolution,
)


SESSION_ID = "123e4567-e89b-42d3-a456-426614174000"
OTHER_SESSION_ID = "123e4567-e89b-42d3-b456-426614174001"
SUMMARY_ID = "223e4567-e89b-42d3-a456-426614174002"
OTHER_SUMMARY_ID = "323e4567-e89b-42d3-a456-426614174003"
DEGRADED = "session_tracker_degraded"
LEASE_UNAVAILABLE = "session_lease_unavailable"
GRACEFUL = "summary_graceful_exit"
RECOVERY = "summary_heartbeat_recovery"


def _at(second, *, microsecond=0):
    return datetime(2099, 1, 2, 3, 4, second, microsecond, tzinfo=timezone.utc)


def _encode(fields):
    return {
        key: value.isoformat() if isinstance(value, datetime) else value
        for key, value in fields.items()
    }


def _state(**changes):
    return _encode({
        "version": 1, "session_id": SESSION_ID, "started_at": _at(1),
        "last_seen_at": _at(2), "status": "running", "stopped_at": None,
        **changes,
    })


def _v2_state(**changes):
    return _state(**{
        "version": 2, "last_seen_at": _at(8),
        "current_summary": None, "active_anchor": None, "generation_claim": None,
        **changes,
    })


def _summary(summary_id=SUMMARY_ID, saved_at=_at(4)):
    return _encode({"summary_id": summary_id, "saved_at": saved_at})


def _anchor(**changes):
    return _encode({
        "summary_id": SUMMARY_ID, "saved_at": _at(3), "activation_source": GRACEFUL,
        "origin_session_started_at": _at(1), "origin_session_ended_at": _at(5),
        **changes,
    })


def _claim(*, record_start=_at(3), returned_at=_at(7), expected_record_id=None):
    if expected_record_id is None and isinstance(returned_at, datetime):
        expected_record_id = stable_life_record_id(record_start, returned_at)
    return _encode({
        "summary_id": SUMMARY_ID,
        "returned_at": returned_at,
        "expected_record_id": expected_record_id,
    })


def _stopped(end=5, **fields):
    return _v2_state(status="stopped", last_seen_at=_at(end), stopped_at=_at(end), **fields)


class SessionFile:
    """실제 파일과 잠금을 사용한다. 테스트가 중간에 실패해도 소유한 잠금을 해제한다."""

    def __init__(self, path, addfinalizer):
        self.path = path
        self.now = _at(10)
        self.addfinalizer = addfinalizer

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def tracker(self, previous=None, **kwargs):
        if previous is not None:
            self.write(previous)
        if not kwargs:
            kwargs["now"] = lambda: self.now
        tracker = AppSessionTracker(self.path, **kwargs)
        self.addfinalizer(tracker.release_lease)
        return tracker

    def start(self, previous=None):
        tracker = self.tracker(previous)
        tracker.start_session()
        return tracker


@pytest.fixture
def session(tmp_path, request):
    return SessionFile(tmp_path / "life_session_state.json", request.addfinalizer)


def _assert_read_only(tracker, reason=DEGRADED):
    assert tracker.degraded is True
    assert tracker.life_records_writable is False
    assert tracker.reason == reason


def test_missing_state_starts_fresh_running_session(session):
    session.now = _at(10, microsecond=999999)
    tracker = session.tracker()

    assert tracker.start_session() is None
    saved = session.read()
    session_id = saved["session_id"]
    assert isinstance(session_id, str)
    assert UUID(session_id).version == 4
    assert str(UUID(session_id)) == session_id
    assert saved == _v2_state(session_id=session_id, started_at=_at(10), last_seen_at=_at(10))
    assert tracker.degraded is False
    assert tracker.life_records_writable is True
    assert tracker.reason is None


def test_corrupt_existing_state_is_preserved_and_fails_closed(session):
    corrupt = "{synthetic-corrupt-json-2099"
    session.path.write_text(corrupt, encoding="utf-8")
    tracker = session.tracker()

    assert tracker.start_session() is None
    assert session.path.read_text(encoding="utf-8") == corrupt
    _assert_read_only(tracker)


@pytest.mark.parametrize("read_error", [FileNotFoundError, OSError])
def test_authoritative_read_failure_preserves_existing_state(session, monkeypatch, read_error):
    previous = _state(status="stopped", stopped_at=_at(3))
    tracker = session.tracker(previous)
    monkeypatch.setattr(life_session_tracker, "load_json_data", Mock(side_effect=read_error))

    assert tracker.start_session() is None
    assert session.read() == previous
    _assert_read_only(tracker)


@pytest.mark.parametrize(("previous", "endpoint"), [
    pytest.param(_state(status="stopped", stopped_at=_at(3)), _at(3), id="stopped"),
    pytest.param(_state(last_seen_at=_at(4)), _at(4), id="running"),
    pytest.param(_state(last_seen_at=_at(20)), _at(20), id="future-heartbeat"),
    pytest.param(_state(status="stopped", stopped_at=_at(20), last_seen_at=_at(20)),
                 _at(20), id="future-stop"),
    pytest.param(_state(status="stopped", last_seen_at=_at(2, microsecond=123456),
                        stopped_at=_at(3, microsecond=987654)),
                 _at(3, microsecond=987654), id="fractional-endpoint"),
])
def test_v1_endpoint_migrates_without_an_inferred_anchor(session, previous, endpoint):
    field = "stopped_at" if previous["status"] == "stopped" else "last_seen_at"
    assert previous[field] == endpoint.isoformat()
    session.now = _at(10, microsecond=555555)
    tracker = session.tracker(previous)

    assert tracker.start_session() is None
    saved = session.read()
    assert saved["version"] == 2
    assert saved["started_at"] == _at(10).isoformat()
    assert saved["active_anchor"] is None
    assert tracker.start_session() is None


@pytest.mark.parametrize(("previous", "expected_anchor"), [
    pytest.param(_stopped(current_summary=_summary()), _anchor(saved_at=_at(4)),
                 id="graceful-summary"),
    pytest.param(_v2_state(last_seen_at=_at(5), current_summary=_summary()),
                 _anchor(saved_at=_at(4), activation_source=RECOVERY), id="recovered-summary"),
    pytest.param(_stopped(active_anchor=_anchor()), _anchor(), id="unused-anchor"),
    pytest.param(_stopped(8, current_summary=_summary(OTHER_SUMMARY_ID, _at(7)),
                          active_anchor=_anchor()),
                 _anchor(summary_id=OTHER_SUMMARY_ID, saved_at=_at(7), origin_session_ended_at=_at(8)),
                 id="newer-summary-replaces-anchor"),
])
def test_next_session_selects_the_last_eligible_anchor(session, previous, expected_anchor):
    tracker = session.tracker(previous)

    assert tracker.start_session() == _candidate_for(expected_anchor)
    saved = session.read()
    assert saved["current_summary"] is None
    assert saved["active_anchor"] == expected_anchor


def _candidate_for(anchor):
    return InactiveStartCandidate(
        datetime.fromisoformat(anchor["origin_session_ended_at"]),
        anchor["activation_source"], anchor["summary_id"],
    )


def test_future_active_anchor_is_not_returned_as_candidate(session):
    anchor = _anchor(saved_at=_at(20), origin_session_started_at=_at(19), origin_session_ended_at=_at(21))
    tracker = session.tracker(_stopped(active_anchor=anchor))

    assert tracker.start_session() is None
    assert "session_candidate_in_future" in tracker.diagnostics
    assert session.read()["active_anchor"] == anchor


@pytest.mark.parametrize(("start", "registered", "stop", "end"), [
    (10, 12, 20, 20), (20, 20, 10, 20),
], ids=["normal-stop", "clock-rollback"])
def test_stop_promotes_current_summary_in_same_atomic_state(session, start, registered, stop, end):
    session.now = _at(start)
    tracker = session.start()
    session.now = _at(registered)
    assert tracker.register_approved_summary(SUMMARY_ID) is not None
    session.now = _at(stop)

    assert tracker.stop_session() is True
    saved = session.read()
    assert saved["current_summary"] is None
    assert saved["last_seen_at"] == saved["stopped_at"] == _at(end).isoformat()
    assert saved["active_anchor"] == _anchor(
        saved_at=_at(registered), origin_session_started_at=_at(start), origin_session_ended_at=_at(end),
    )


@pytest.fixture
def anchored(session):
    tracker = session.tracker(_stopped(active_anchor=_anchor()))
    assert tracker.start_session() == _candidate_for(_anchor())
    return tracker


def test_claim_life_generation_is_canonical_and_idempotent(session, anchored):
    expected = LifeGenerationClaim(SUMMARY_ID, _at(10), stable_life_record_id(_at(5), _at(10)))

    assert anchored.claim_life_generation(SUMMARY_ID, _at(7, microsecond=999999)) == expected
    assert anchored.claim_life_generation(SUMMARY_ID, _at(9)) == expected
    assert session.read()["generation_claim"] == expected.to_payload()
    assert session.read()["last_seen_at"] == _at(10).isoformat()


def test_claim_life_generation_rejects_different_summary(session, anchored):
    assert anchored.claim_life_generation(OTHER_SUMMARY_ID, _at(11)) is None
    assert session.read()["generation_claim"] is None


@pytest.mark.parametrize(("finish", "expected_anchor"), [
    ("release_life_generation_claim", _anchor()), ("complete_life_generation_claim", None),
])
def test_generation_claim_finalization(session, anchored, finish, expected_anchor):
    claim = anchored.claim_life_generation(SUMMARY_ID, _at(11))
    assert claim is not None

    assert getattr(anchored, finish)(claim.summary_id, claim.expected_record_id) is True
    saved = session.read()
    assert saved["generation_claim"] is None
    assert saved["active_anchor"] == expected_anchor
    if expected_anchor is None:
        assert anchored.candidate is None


@pytest.mark.parametrize(("record_exists", "summary", "expected_anchor"), [
    pytest.param(True, _summary(OTHER_SUMMARY_ID, _at(8)),
                 _anchor(summary_id=OTHER_SUMMARY_ID, saved_at=_at(8), activation_source=RECOVERY,
                         origin_session_ended_at=_at(8)), id="persisted-record-consumes-claim"),
    pytest.param(False, None, _anchor(), id="missing-record-releases-claim"),
])
def test_startup_reconciles_claim_against_record_store(session, record_exists, summary, expected_anchor):
    claim = _claim()
    tracker = session.tracker(_v2_state(
        current_summary=summary, active_anchor=_anchor(), generation_claim=claim,
    ))
    record_ids = frozenset([claim["expected_record_id"]]) if record_exists else frozenset()

    candidate = tracker.start_session(persisted_record_ids=record_ids, record_store_healthy=True)

    assert candidate == _candidate_for(expected_anchor)
    assert session.read()["active_anchor"] == expected_anchor
    assert session.read()["generation_claim"] is None


@pytest.mark.parametrize(("record_ids", "healthy", "fail_save"), [
    (None, None, False), (frozenset(), False, False), (frozenset(), True, True),
], ids=["unknown-store", "unhealthy-store", "commit-failed"])
def test_failed_claim_reconciliation_preserves_original_state(session, monkeypatch, record_ids, healthy, fail_save):
    previous = _v2_state(active_anchor=_anchor(), generation_claim=_claim())
    tracker = session.tracker(previous)
    if fail_save:
        monkeypatch.setattr(life_session_tracker, "save_json_data", Mock(side_effect=OSError))

    assert tracker.start_session(persisted_record_ids=record_ids, record_store_healthy=healthy) is None
    assert session.read() == previous
    _assert_read_only(tracker)


def _nested_state(**changes):
    return _v2_state(**{
        "current_summary": _summary(), "active_anchor": _anchor(), "generation_claim": _claim(),
        **changes,
    })


@pytest.mark.parametrize("payload", [
    _nested_state(), _v2_state(active_anchor=_anchor(), generation_claim=_claim(record_start=_at(5))),
], ids=["nested-envelopes", "session-end-claim-id"])
def test_v2_round_trip_accepts_exact_envelopes(payload):
    assert life_session_tracker._parse_session_state(payload).to_payload() == payload


def _omit(mapping, key):
    return {name: value for name, value in mapping.items() if name != key}


@pytest.mark.parametrize("payload", [
    pytest.param(_nested_state(extra=True), id="top-level-extra"),
    pytest.param(_omit(_nested_state(), "active_anchor"), id="top-level-missing"),
    pytest.param(_nested_state(current_summary={**_summary(), "extra": True}), id="summary-extra"),
    pytest.param(_nested_state(active_anchor={**_anchor(), "extra": True}), id="anchor-extra"),
    pytest.param(_nested_state(generation_claim={**_claim(), "extra": True}), id="claim-extra"),
    pytest.param(_nested_state(current_summary={}), id="summary-missing"),
    pytest.param(_nested_state(active_anchor={}), id="anchor-missing"),
    pytest.param(_nested_state(generation_claim={}), id="claim-missing"),
    pytest.param(_nested_state(started_at=_at(1, microsecond=1)), id="session-subsecond"),
    pytest.param(_nested_state(last_seen_at="2099-01-02T03:04:08"), id="session-naive"),
    pytest.param(_nested_state(current_summary=_summary(saved_at=_at(4, microsecond=1))), id="summary-subsecond"),
    pytest.param(_nested_state(active_anchor=_anchor(origin_session_ended_at="not-a-time")), id="anchor-invalid"),
    pytest.param(_nested_state(generation_claim=_claim(returned_at="2099-01-02T03:04:07")), id="claim-naive"),
    pytest.param(_nested_state(current_summary=_summary("not-a-uuid")), id="summary-id"),
    pytest.param(_nested_state(active_anchor=_anchor(summary_id=OTHER_SUMMARY_ID)), id="claim-summary-mismatch"),
    pytest.param(_nested_state(active_anchor=_anchor(activation_source="graceful_exit")), id="anchor-source"),
    pytest.param(_nested_state(generation_claim=_claim(expected_record_id="A" * 64)), id="record-id-format"),
    pytest.param(_nested_state(generation_claim=_claim(expected_record_id="0" * 64)), id="record-id-hash-mismatch"),
    pytest.param(_v2_state(current_summary=_summary(saved_at=_at(0))), id="summary-before-session"),
    pytest.param(_v2_state(current_summary=_summary(saved_at=_at(9))), id="summary-after-last-seen"),
    pytest.param(_v2_state(active_anchor=_anchor(saved_at=_at(0))), id="anchor-before-origin"),
    pytest.param(_v2_state(active_anchor=_anchor(saved_at=_at(6))), id="anchor-after-origin"),
    pytest.param(_v2_state(active_anchor=_anchor(), generation_claim=_claim(returned_at=_at(0))),
                 id="claim-before-current-session"),
    pytest.param(_v2_state(generation_claim=_claim()), id="claim-without-anchor"),
])
def test_v2_rejects_invalid_envelopes_timestamps_and_relationships(payload):
    with pytest.raises(ValueError):
        life_session_tracker._parse_session_state(payload)


@pytest.mark.parametrize("previous", [
    pytest.param(_state(extra=True), id="extra-key"),
    pytest.param(_omit(_state(), "status"), id="missing-key"),
    pytest.param(_state(version=2), id="wrong-version"),
    pytest.param(_state(version=True), id="boolean-version"),
    pytest.param(_state(session_id="not-a-uuid"), id="invalid-uuid"),
    pytest.param(_state(session_id="123e4567-e89b-12d3-a456-426614174000"), id="non-v4-uuid"),
    pytest.param(_state(started_at="2099-01-02T03:04:01"), id="naive-start"),
    pytest.param(_state(last_seen_at="not-an-iso-timestamp"), id="invalid-iso"),
    pytest.param(_state(status="paused"), id="invalid-status"),
    pytest.param(_state(stopped_at=_at(3)), id="running-with-stop"),
    pytest.param(_state(status="stopped"), id="stopped-without-stop"),
    pytest.param(_state(last_seen_at=_at(0)), id="last-seen-before-start"),
    pytest.param(_state(status="stopped", last_seen_at=_at(4), stopped_at=_at(3)), id="stop-before-last-seen"),
])
def test_invalid_envelope_is_preserved_and_fails_closed(session, previous):
    tracker = session.tracker(previous)

    assert tracker.start_session() is None
    assert session.read() == previous
    _assert_read_only(tracker)


def test_failed_authoritative_running_commit_discards_candidate_and_degrades(session, monkeypatch):
    previous = _state(status="stopped", stopped_at=_at(3))
    tracker = session.tracker(previous)
    monkeypatch.setattr(life_session_tracker, "save_json_data", Mock(side_effect=OSError))

    assert tracker.start_session() is None
    _assert_read_only(tracker)
    assert tracker.session_id is None
    assert session.read() == previous
    assert tracker.heartbeat() is False


@pytest.mark.parametrize(("start", "heartbeat", "nested", "last_seen"), [
    (10, 20, False, 20), (20, 10, False, 20), (10, 20, True, 20),
], ids=["running", "rollback", "with-summary-anchor-claim"])
def test_heartbeat_only_updates_last_seen_without_rollback(session, start, heartbeat, nested, last_seen):
    session.now = _at(start)
    tracker = session.start()
    if nested:
        assert tracker.session_id is not None
        session.write(_nested_state(
            session_id=tracker.session_id, started_at=session.now, last_seen_at=_at(12),
            current_summary=_summary(OTHER_SUMMARY_ID, _at(12)), generation_claim=_claim(returned_at=_at(11)),
        ))
    before = session.read()
    session.now = _at(heartbeat)

    assert tracker.heartbeat() is True
    assert session.read() == {**before, "last_seen_at": _at(last_seen).isoformat()}


@pytest.mark.parametrize(("start", "first", "now", "saved_at"), [
    (_at(10, microsecond=999999), None, _at(12, microsecond=777777), _at(12)),
    (_at(10), _at(12), _at(14), _at(14)),
    (_at(20), _at(20), _at(10), _at(20)),
], ids=["canonical-time", "replace-summary", "clock-rollback"])
def test_register_approved_summary_persists_latest_canonical_summary(session, start, first, now, saved_at):
    session.now = start
    tracker = session.start()
    summary_id = SUMMARY_ID
    if first is not None:
        session.now = first
        assert tracker.register_approved_summary(SUMMARY_ID) is not None
        summary_id = OTHER_SUMMARY_ID
    session.now = now

    assert tracker.register_approved_summary(summary_id) == ApprovedSummaryState(summary_id, saved_at)
    saved = session.read()
    assert saved["current_summary"] == _summary(summary_id, saved_at)
    assert saved["last_seen_at"] == saved_at.isoformat()


def test_register_approved_summary_commit_failure_allows_only_same_summary_retry(session, monkeypatch):
    tracker = session.start()
    previous = session.read()
    with monkeypatch.context() as patch:
        patch.setattr(life_session_tracker, "save_json_data", Mock(side_effect=OSError))
        assert tracker.register_approved_summary(SUMMARY_ID) is None

    assert session.read() == previous
    _assert_read_only(tracker)
    assert tracker.register_approved_summary(OTHER_SUMMARY_ID, retry_failed=True) is None
    assert tracker.register_approved_summary(SUMMARY_ID, retry_failed=True) is not None
    assert session.read()["current_summary"]["summary_id"] == SUMMARY_ID
    assert tracker.life_records_writable is False


@pytest.mark.parametrize("heartbeat", [False, True], ids=["normal-stop", "rollback-after-heartbeat"])
def test_stop_writes_authoritative_last_seen_as_shutdown_time(session, heartbeat):
    tracker = session.start()
    session.now = _at(20)
    if heartbeat:
        assert tracker.heartbeat() is True
        session.now = _at(15)

    assert tracker.stop_session() is True
    saved = session.read()
    assert saved["status"] == "stopped"
    assert saved["last_seen_at"] == saved["stopped_at"] == _at(20).isoformat()


@pytest.mark.parametrize(("operation", "during_clock_read"), [
    ("heartbeat", False), ("stop_session", False), ("register_approved_summary", False),
    ("heartbeat", True), ("stop_session", True),
])
def test_replaced_disk_owner_rejects_writes(session, operation, during_clock_read):
    summary = operation == "register_approved_summary"
    make_replacement = _v2_state if summary else _state
    replacement = make_replacement(session_id=OTHER_SESSION_ID, started_at=_at(11), last_seen_at=_at(12))

    def now():
        if during_clock_read and session.now == _at(20):
            session.write(replacement)
        return session.now

    tracker = session.tracker(now=now)
    tracker.start_session()
    if not during_clock_read:
        session.write(replacement)
    session.now = _at(20)

    if summary:
        assert tracker.register_approved_summary(SUMMARY_ID) is None
    else:
        assert getattr(tracker, operation)() is False
    assert session.read() == replacement
    _assert_read_only(tracker)


def test_competing_trackers_allow_only_one_process_lifetime_lease(session):
    owner = session.start()
    contender = session.tracker(now=lambda: _at(11))
    before = session.read()

    assert contender.start_session() is None
    _assert_read_only(contender, LEASE_UNAVAILABLE)
    assert contender.session_id is None
    assert session.read() == before
    assert owner.life_records_writable is True


@pytest.mark.parametrize("acquired", [False, True], ids=["no-read-or-write", "lease-before-read-write"])
def test_tracker_reads_and_writes_only_under_lease(session, monkeypatch, acquired):
    events = []
    lock = Mock(spec=QLockFile)
    lock.tryLock.side_effect = lambda _timeout: events.append("lease") or acquired
    lock.unlock.side_effect = lambda: events.append("unlock")
    # 오류 진단 기능이 없는 잠금 대역에서도 세션 파일을 열어서는 안 된다.
    if not acquired:
        del lock.error
        del lock.getLockInfo

    def missing(*args, **kwargs):
        events.append("read")
        raise FileNotFoundError

    monkeypatch.setattr(life_session_tracker, "QLockFile", lambda _path: lock)
    monkeypatch.setattr(life_session_tracker, "load_json_data", missing)
    monkeypatch.setattr(life_session_tracker, "save_json_data", lambda *a, **kw: events.append("write"))
    tracker = session.tracker()

    assert tracker.start_session() is None
    if acquired:
        assert events == ["lease", "read", "write"]
        tracker.release_lease()
        assert events == ["lease", "read", "write", "unlock"]
    else:
        assert events == ["lease"]
        assert tracker.reason == LEASE_UNAVAILABLE


UNKNOWN_OWNER = (False, 0, "", "")
LOCAL_HOST = "SYNTHETIC_LOCAL_HOST_2099"
LOCAL_KO = "합성호스트-2099"
REMOTE_HOST = "SYNTHETIC_OWNER_HOST_2099"
APP_NAME = "SYNTHETIC_APP_2099"
LOCK_ERROR = QLockFile.LockError


@pytest.mark.parametrize(("error", "info", "windows", "host", "code"), [
    (LOCK_ERROR.LockFailedError, (True, 20_991_234, REMOTE_HOST, APP_NAME), False, LOCAL_HOST, "locked"),
    (LOCK_ERROR.PermissionError, UNKNOWN_OWNER, False, LOCAL_HOST, "permission_denied"),
    (LOCK_ERROR.LockFailedError, UNKNOWN_OWNER, False, LOCAL_HOST, "owner_info_unavailable"),
    (LOCK_ERROR.UnknownError, UNKNOWN_OWNER, False, LOCAL_HOST, "unknown_error"),
    (LOCK_ERROR.LockFailedError, UNKNOWN_OWNER, True, LOCAL_KO, "manual_recovery_required"),
    (LOCK_ERROR.LockFailedError, (True, 20_991_234, LOCAL_KO, APP_NAME), True, LOCAL_KO, "locked"),
], ids=["known-live-owner", "permission-error", "owner-info-unavailable", "unknown-error",
        "windows-nonascii-manual-recovery", "windows-nonascii-known-live-owner"])
def test_lease_failure_uses_safe_diagnostic_without_removing_uncertain_lock(
    session, monkeypatch, caplog, error, info, windows, host, code,
):
    lock = Mock(spec=QLockFile)
    lock.tryLock.return_value = False
    lock.error.return_value = error
    lock.getLockInfo.return_value = info
    monkeypatch.setattr(life_session_tracker, "QLockFile", lambda _path: lock)
    monkeypatch.setattr(life_session_tracker, "_is_windows_platform", lambda: windows)
    monkeypatch.setattr(life_session_tracker, "_local_hostname", lambda: host)
    caplog.set_level(logging.WARNING, logger=life_session_tracker.__name__)
    tracker = session.tracker()

    assert tracker.start_session() is None
    _assert_read_only(tracker, LEASE_UNAVAILABLE)
    assert tracker.candidate is None
    assert f"session_lease_{code}" in tracker.diagnostics
    lock.removeStaleLockFile.assert_not_called()
    tracker.release_lease()
    lock.unlock.assert_not_called()
    for private in (REMOTE_HOST, APP_NAME, "20991234", os.fspath(session.path.parent.resolve())):
        assert private not in caplog.text


_LOCK_CHILD = (
    "import os, sys, time; "
    "from PyQt6.QtCore import QLockFile; "
    "lock = QLockFile(sys.argv[1]); "
    "lock.setStaleLockTime(0); "
    "ok = lock.tryLock(0); "
)


def test_dead_process_stale_qlockfile_is_recovered(session):
    lock_path = session.path.with_suffix(".lock")
    subprocess.run([sys.executable, "-c", _LOCK_CHILD + "os._exit(0 if ok else 9)", str(lock_path)],
                   check=True, timeout=10)
    assert lock_path.exists()
    tracker = session.tracker()

    assert tracker.start_session() is None
    assert tracker.degraded is False
    assert tracker.life_records_writable is True


def test_live_child_process_lock_blocks_tracker_without_changing_state(session):
    lock_path = session.path.with_suffix(".lock")
    ready_path = session.path.with_name("synthetic_child_ready_2099")
    tracker = session.tracker(_state(status="stopped", stopped_at=_at(3)))
    child_code = _LOCK_CHILD + (
        "open(sys.argv[2], 'w', encoding='utf-8').write('ready' if ok else 'failed'); time.sleep(60)"
    )
    child = subprocess.Popen([sys.executable, "-c", child_code, str(lock_path), str(ready_path)])
    try:
        deadline = time.monotonic() + 10
        while not ready_path.exists() and time.monotonic() < deadline:
            if child.poll() is not None:
                pytest.fail(f"합성 자식 프로세스가 조기 종료했습니다 ({child.returncode}).")
            time.sleep(0.01)
        assert ready_path.read_text(encoding="utf-8") == "ready"
        original_bytes = session.path.read_bytes()

        assert tracker.start_session() is None
        _assert_read_only(tracker, LEASE_UNAVAILABLE)
        assert tracker.candidate is None
        assert "session_lease_locked" in tracker.diagnostics
        assert session.path.read_bytes() == original_bytes
        assert lock_path.exists()
    finally:
        if child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def test_utc_overflow_timestamp_preserves_invalid_state_and_fails_closed(session, monkeypatch):
    real_as_utc = life_session_tracker._as_utc

    def overflow_previous_state(value):
        if value.second in (1, 2):
            raise OverflowError("synthetic-utc-overflow-2099")
        return real_as_utc(value)

    monkeypatch.setattr(life_session_tracker, "_as_utc", overflow_previous_state)
    previous = _state()
    tracker = session.tracker(previous)

    assert tracker.start_session() is None
    assert session.read() == previous
    assert "session_state_invalid" in tracker.diagnostics
    assert tracker.life_records_writable is False


def test_v1_stopped_endpoint_is_not_canonicalized_as_candidate(session):
    class OverflowingCandidateContext(LocalTimeContext):
        def canonicalize_endpoint(self, value):
            if value.second == 3:
                raise OverflowError("synthetic-zone-overflow-2099")
            return super().canonicalize_endpoint(value)

    context = OverflowingCandidateContext("UTC", UTC_ZONE, lambda: _at(10))
    tracker = session.tracker(_state(status="stopped", stopped_at=_at(3)), time_context=context)

    assert tracker.start_session() is None
    assert session.read()["session_id"] != SESSION_ID
    assert "session_candidate_invalid" not in tracker.diagnostics


def test_timezone_resolution_failure_keeps_life_records_read_only(session, monkeypatch):
    unavailable = LocalTimeResolution(context=None, view_timezone=UTC_ZONE, reason=TIMEZONE_UNAVAILABLE)
    monkeypatch.setattr(life_session_tracker, "resolve_local_time_context", lambda: unavailable)
    tracker = AppSessionTracker(session.path)

    assert tracker.start_session() is None
    _assert_read_only(tracker, TIMEZONE_UNAVAILABLE)
    assert not session.path.exists()


def test_stop_is_idempotent_and_writes_authoritative_state_once(session, monkeypatch):
    save = Mock(wraps=life_session_tracker.save_json_data)
    monkeypatch.setattr(life_session_tracker, "save_json_data", save)
    tracker = session.start()

    assert tracker.stop_session() is True
    assert tracker.stop_session() is True
    assert [call.args[1]["status"] for call in save.call_args_list] == ["running", "stopped"]


def test_stop_keeps_lease_until_idempotent_release(session):
    owner = session.start()
    blocked = session.tracker(now=lambda: _at(11))
    assert owner.stop_session() is True

    assert blocked.start_session() is None
    assert blocked.reason == LEASE_UNAVAILABLE
    assert owner.release_lease() is True
    assert owner.release_lease() is False
    successor = session.tracker(now=lambda: _at(12))
    assert successor.start_session() is None
    assert session.read()["active_anchor"] is None


def test_release_lease_closes_writable_capability_and_is_idempotent(session):
    tracker = session.start()
    running = session.path.read_bytes()

    assert tracker.release_lease() is True
    diagnostics = tracker.diagnostics
    for attempt in range(2):
        if attempt:
            assert tracker.release_lease() is False
        assert tracker.life_records_writable is False
        assert tracker.degraded is False
        assert tracker.reason is None
        assert tracker.diagnostics == diagnostics
        assert tracker.heartbeat() is False
        assert tracker.stop_session() is False
        assert session.path.read_bytes() == running


@pytest.mark.parametrize("operation", ["heartbeat", "stop_session"])
def test_persistence_failure_degrades_writable_capability(session, monkeypatch, operation):
    tracker = session.start()
    monkeypatch.setattr(life_session_tracker, "save_json_data", Mock(side_effect=OSError))

    assert getattr(tracker, operation)() is False
    _assert_read_only(tracker)


def test_failure_diagnostics_never_expose_json_exception_or_absolute_path(session, monkeypatch, caplog):
    raw = "SYNTHETIC_RAW_SESSION_2099"
    detail = "SYNTHETIC_EXCEPTION_DETAIL_2099"
    session.path.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(life_session_tracker, "load_json_data", Mock(side_effect=OSError(detail)))
    caplog.set_level(logging.WARNING, logger=life_session_tracker.__name__)

    session.start()

    assert "session_state_read_error" in caplog.text
    assert "path_kind=session_state" in caplog.text
    for private in (raw, detail, os.fspath(session.path.parent.resolve())):
        assert private not in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 호스트 이름 대소문자 호환")
@pytest.mark.parametrize("drive_type", [2, 3, 6], ids=["removable", "fixed", "ramdisk"])
def test_local_legacy_lock_recovery_requires_a_dead_owner(session, monkeypatch, drive_type):
    import ctypes

    monkeypatch.setattr(ctypes.windll.kernel32, "GetDriveTypeW", lambda _: drive_type)
    # 구형 Qt는 장치 ID 없이 호스트 이름을 기록한다. 대소문자 차이만으로도 Qt의 판정이 달라진다.
    lock_path = session.path.with_suffix(".lock")
    local_name = "가상-PC"
    monkeypatch.setattr(life_session_tracker, "_local_hostname", lambda: local_name)
    monkeypatch.setenv("COMPUTERNAME", local_name)
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        contents = f"{child.pid}\npython\n{local_name.lower()}\n".encode()
        lock_path.write_bytes(contents)
        contender = session.start()
        _assert_read_only(contender, LEASE_UNAVAILABLE)
        assert lock_path.read_bytes() == contents
    finally:
        child.communicate(timeout=10)
    probe = QLockFile(str(lock_path))
    probe.setStaleLockTime(0)
    assert probe.tryLock(0) is False

    contenders = (session.tracker(), session.tracker())
    barrier = Barrier(2)

    def race(tracker):
        barrier.wait(timeout=10)
        tracker.start_session()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(race, contenders))
    owner, = (tracker for tracker in contenders if tracker.life_records_writable)
    assert session.read()["session_id"] == owner.session_id
    assert owner.heartbeat()
    _assert_read_only(session.start(), LEASE_UNAVAILABLE)


@pytest.mark.parametrize(("heartbeat_second", "now_second", "accepted"), [
    (16, 16, True), (16, 15, False), (17, 17, False),
], ids=["next-heartbeat-second", "clock-rollback", "stale-request"])
def test_idle_claim_preserves_received_time_when_heartbeat_crosses_a_second(
    session, anchored, heartbeat_second, now_second, accepted
):
    start = _at(10)
    received = _at(15, microsecond=999999)
    session.now = _at(heartbeat_second, microsecond=1000)
    assert anchored.heartbeat()
    before = session.read()
    session.now = _at(now_second, microsecond=2000)

    claim = anchored.claim_conversation_idle(start, received)

    if not accepted:
        assert claim is None
        assert session.read() == before
        return
    assert claim == LifeGenerationClaim(None, _at(15), stable_life_record_id(start, _at(15)), start)
    assert session.read() == {**before, "generation_claim": claim.to_payload()}
    assert anchored.claim_conversation_idle(start, received) == claim
    assert anchored.claim_conversation_idle(start, _at(16)) is None


@pytest.mark.parametrize("record_exists", [True, False])
def test_crashed_idle_claim_keeps_the_restart_anchor(session, anchored, record_exists):
    claim = anchored.claim_conversation_idle(_at(10), _at(15))
    assert claim is not None
    assert claim.expected_record_id == stable_life_record_id(_at(10), _at(15))
    assert anchored.claim_conversation_idle(_at(10), _at(15)) == claim
    assert anchored.claim_conversation_idle(_at(11), _at(15)) is None
    assert anchored.claim_life_generation(SUMMARY_ID, _at(15)) is None
    pending = session.read()
    assert pending["active_anchor"] == _anchor()
    assert pending["generation_claim"]["idle_started_at"] == _at(10).isoformat()
    anchored.release_lease()

    session.now = _at(20)
    resumed = session.tracker()
    ids = frozenset([claim.expected_record_id]) if record_exists else frozenset()
    candidate = resumed.start_session(persisted_record_ids=ids, record_store_healthy=True)
    assert candidate == InactiveStartCandidate(_at(5), GRACEFUL, SUMMARY_ID)
    assert session.read()["generation_claim"] is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 잠금 소유권 검사")
@pytest.mark.parametrize("uncertain", ["host", "device", "pid_permission", "replaced", "remote_volume"])
def test_recovery_preserves_uncertain_lock_and_state(session, monkeypatch, uncertain):
    import _winapi
    import ctypes

    local_name = "가상-LOCAL"
    local_pid = os.getpid()
    lock_path = session.path.with_suffix(".lock")
    monkeypatch.setenv("COMPUTERNAME", local_name)
    monkeypatch.setattr(life_session_tracker, "_local_hostname", lambda: local_name)
    host = "가상-REMOTE" if uncertain == "host" else local_name.lower()
    contents = f"{local_pid}\npython\n{host}\n".encode()
    if uncertain == "device":
        contents += b"synthetic-foreign-machine\n\n"
    lock_path.write_bytes(contents)
    old = time.time() - 86400 * 7
    os.utime(lock_path, (old, old))
    if uncertain == "pid_permission":
        monkeypatch.setattr(_winapi, "OpenProcess", Mock(side_effect=ctypes.WinError(5)))
    else:
        monkeypatch.setattr(life_session_tracker, "_windows_process_has_exited", lambda _pid: True)
    if uncertain == "replaced":
        monkeypatch.setattr(life_session_tracker, "_lock_owner", lambda _lock: (local_pid + 1, host, "python"))
    if uncertain == "remote_volume":
        monkeypatch.setattr(ctypes.windll.kernel32, "GetDriveTypeW", lambda _: 4)
    previous = _stopped(active_anchor=_anchor())
    tracker = session.start(previous)
    _assert_read_only(tracker, LEASE_UNAVAILABLE)
    assert lock_path.read_bytes() == contents
    assert session.read() == previous


def test_windows_lock_diagnostics_survive_unavailable_host_api(session, monkeypatch):
    lock = Mock(spec=QLockFile)
    lock.tryLock.return_value = False
    lock.error.return_value = LOCK_ERROR.LockFailedError
    lock.getLockInfo.return_value = (True, 20_991_234, LOCAL_KO, APP_NAME)
    monkeypatch.setattr(life_session_tracker, "QLockFile", lambda _: lock)
    monkeypatch.setattr(life_session_tracker, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(life_session_tracker, "_local_hostname", lambda: LOCAL_KO)
    monkeypatch.setitem(sys.modules, "_winapi", None)
    tracker = session.start()
    _assert_read_only(tracker, LEASE_UNAVAILABLE)
    assert "session_lease_locked" in tracker.diagnostics

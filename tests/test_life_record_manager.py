import json
import subprocess
from concurrent.futures import Future
from datetime import date, datetime, time, timedelta
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from src.ai.life_record_manager import LifeRecordManager, LifeRecordStoreError, to_public_dict
from src.ai.life_record_types import life_record_store_to_dict
from src.core import app_paths
from src.core.local_time import resolve_local_time_context
from tests.life_record_fixtures import assert_replaced, make_record, replacement_output


SEOUL = ZoneInfo("Asia/Seoul")
NEW_YORK = ZoneInfo("America/New_York")


def _at(hour, minute=0, *, day=1):
    return datetime(2099, 6, day, hour, minute, tzinfo=SEOUL)


def _hourly(hour=9, *, source="graceful_exit"):
    return make_record(_at(hour), _at(hour + 1), source=source)


@pytest.fixture
def store_path(tmp_path):
    return tmp_path / "life_records.json"


@pytest.fixture
def manager(store_path):
    return LifeRecordManager(store_path)


@pytest.fixture
def store_bridge(tmp_path, monkeypatch):
    """스토어 Python의 캐시와 사용자에게 보이는 파일을 서로 다른 경로에 둔다."""
    runtime = tmp_path / "runtime" / "ENE"
    visible = tmp_path / "visible" / "ENE"
    for folder in (runtime, visible):
        folder.mkdir(parents=True)
    monkeypatch.delenv(app_paths.USER_DATA_DIR_ENV, raising=False)
    monkeypatch.setattr(app_paths, "is_windows_store_python_runtime", lambda: True)
    monkeypatch.setattr(app_paths, "get_user_data_dir", lambda app_name="ENE": runtime)
    monkeypatch.setattr(app_paths, "get_visible_user_data_dir", lambda app_name="ENE": visible)
    monkeypatch.setattr(
        app_paths,
        "_read_file_bytes_via_powershell",
        lambda path: path.read_bytes() if path.exists() else None,
    )
    monkeypatch.setattr(app_paths, "_write_file_bytes_via_powershell", Path.write_bytes)
    return runtime / "life_records.json", visible / "life_records.json"


def test_new_manager_starts_with_version_one_empty_store(manager):
    assert manager.records == ()
    assert manager.store_status == "missing"
    assert manager.add(_hourly()) is True
    assert json.loads(manager.store_path.read_text(encoding="utf-8"))["version"] == 1


def test_manager_reuses_injected_time_context_for_matching_date_view(store_path, monkeypatch):
    context = resolve_local_time_context("Asia/Seoul").context
    manager = LifeRecordManager(store_path, time_context=context)
    record = _hourly()
    assert manager.add(record)
    resolver = Mock(wraps=resolve_local_time_context)
    monkeypatch.setattr("src.ai.life_record_manager.resolve_local_time_context", resolver)

    assert manager.time_context is context
    assert manager.records_overlapping_date(date(2099, 6, 1), "Asia/Seoul") == [record]
    resolver.assert_not_called()


def test_duplicate_add_is_prevented_and_latest_uses_stable_order(manager):
    earlier = _hourly(8)
    tied_later = make_record(_at(9), _at(10), created_at=_at(10, 2))
    tied_earlier = make_record(_at(8, 30), _at(10), created_at=_at(10, 1))
    for record in (earlier, tied_earlier, tied_later):
        assert manager.add(record) is True

    assert manager.add(tied_later) is False
    assert manager.latest() == tied_later
    assert manager.records == (tied_later, tied_earlier, earlier)


def test_records_overlap_current_view_timezone_and_preserve_record_timezone(manager):
    crossing = make_record(_at(23, 30), _at(0, 30, day=2))
    manager.add(crossing)

    assert manager.records_overlapping_date(date(2099, 6, 1), "Asia/Seoul") == [crossing]
    assert manager.records_overlapping_date(date(2099, 6, 2), "Asia/Seoul") == [crossing]
    assert manager.records_overlapping_date(date(2099, 6, 2), "UTC") == []
    assert crossing.timezone == "Asia/Seoul"


@pytest.mark.parametrize("day", [date(2099, 3, 8), date(2099, 11, 1)], ids=["23h", "25h"])
def test_dst_day_bounds_are_real_next_midnight_and_end_exclusive(manager, day):
    midnight = datetime.combine(day, time.min, tzinfo=NEW_YORK)
    next_midnight = midnight + timedelta(days=1)
    whole_day = make_record(midnight, next_midnight)
    last_minute = make_record(next_midnight - timedelta(minutes=1), next_midnight)
    outside = make_record(next_midnight, next_midnight + timedelta(hours=1))
    for record in (whole_day, last_minute, outside):
        assert manager.add(record)

    found = manager.records_overlapping_date(day, "America/New_York")
    assert sorted(item.id for item in found) == sorted([whole_day.id, last_minute.id])


@pytest.mark.parametrize(
    "payload",
    ["{broken", '{"version": 1, "records": {}}', '{"version": 2, "records": []}'],
    ids=["invalid_json", "invalid_envelope", "unknown_version"],
)
def test_bad_store_exposes_read_error_and_rejects_writes(store_path, payload):
    store_path.write_text(payload, encoding="utf-8")
    original = store_path.read_bytes()
    manager = LifeRecordManager(store_path)

    assert manager.store_status == "read_error"
    with pytest.raises(LifeRecordStoreError, match="read_error"):
        manager.add(_hourly())
    with pytest.raises(LifeRecordStoreError, match="read_error"):
        manager.records_overlapping_date(date(2099, 6, 1), "Asia/Seoul")
    assert store_path.read_bytes() == original


@pytest.mark.parametrize("duplicate", [False, True])
def test_no_usable_rows_never_selects_an_invalid_or_duplicate_record(store_path, duplicate):
    record = _hourly()
    data = life_record_store_to_dict([record, record]) if duplicate else {"version": 1, "records": [None]}
    original = json.dumps(data).encode()
    store_path.write_bytes(original)
    manager = LifeRecordManager(store_path)
    assert (manager.store_status, manager.records, manager.invalid_record_count) == ("partial", (), len(data["records"]))
    with pytest.raises(LifeRecordStoreError, match="not_latest"):
        manager.replace_latest(record.id, replacement_output(record), record.updated_at)
    assert store_path.read_bytes() == original


@pytest.mark.parametrize("operation", ["add", "replace", "backup_error", "backup_process", "backup_mismatch"])
def test_partial_store_reads_valid_records_and_backs_up_before_writing(store_bridge, monkeypatch, operation):
    runtime, visible = store_bridge
    valid, duplicate = _hourly(8), _hourly(9)
    data = life_record_store_to_dict([valid, duplicate, duplicate])
    data["records"].insert(1, {"id": "invalid"})
    original = ("\ufeff" + json.dumps(data, ensure_ascii=False, indent=1) + "\r\n").encode()
    visible.write_bytes(original)

    manager = LifeRecordManager(runtime)
    assert manager.records_overlapping_date(date(2099, 6, 1), "Asia/Seoul") == [valid]
    assert (manager.store_status, manager.invalid_record_count) == ("partial", 3)
    assert not manager.add(valid)
    assert visible.read_bytes() == original
    assert not list(visible.parent.glob("*.bak"))
    original += b"\n"
    visible.write_bytes(original)
    if operation.startswith("backup_"):
        expected = "backup_failed"
        if operation == "backup_mismatch":
            write = lambda path, data: (visible.parent / path.name).write_bytes(b"{}")
            expected = "backup_mismatch"
        else:
            error = subprocess.CalledProcessError(1, "powershell") if operation == "backup_process" else OSError()
            write = Mock(side_effect=error)
        monkeypatch.setattr(app_paths, "write_bytes_data_atomic", write)
        with pytest.raises(LifeRecordStoreError) as exc:
            manager.add(_hourly(10))
        assert exc.value.code == expected
        assert visible.read_bytes() == original
        assert manager.records == (valid,)
        return
    if operation == "replace":
        record = manager.replace_latest(valid.id, replacement_output(valid), _at(11))
        expected = (record,)
    else:
        assert manager.add(_hourly(10))
        expected = (_hourly(10), valid)
    backup, = visible.parent.glob("*.bak")
    assert backup.read_bytes() == original
    restored = LifeRecordManager(runtime)
    assert (restored.store_status, restored.records) == ("ready", expected)


def test_store_visible_missing_and_read_error_never_use_stale_runtime(store_bridge, monkeypatch):
    runtime, _visible = store_bridge
    runtime.write_text(json.dumps(life_record_store_to_dict([_hourly()])), encoding="utf-8")
    missing = LifeRecordManager(runtime)
    assert missing.store_status == "missing"
    assert missing.records == ()

    monkeypatch.setattr(
        app_paths,
        "_read_file_bytes_via_powershell",
        Mock(side_effect=PermissionError("합성 읽기 실패")),
    )
    failed = LifeRecordManager(runtime)
    assert failed.store_status == "read_error"
    assert failed.records == ()


def test_save_failure_keeps_memory_unchanged(manager, monkeypatch):
    first = _hourly(8)
    assert manager.add(first)
    monkeypatch.setattr(app_paths, "save_json_data", Mock(side_effect=OSError("합성 저장 실패")))

    with pytest.raises(OSError, match="합성 저장 실패"):
        manager.add(_hourly())
    assert manager.records == (first,)
    assert manager.latest() == first


@pytest.mark.parametrize("failed_write", ["visible", "cache"])
def test_visible_store_is_authoritative_after_write_failure(
    store_bridge, monkeypatch, failed_write
):
    runtime, visible = store_bridge
    original = b'{"version": 1, "records": []}'
    visible.write_bytes(original)
    manager = LifeRecordManager(runtime)
    record = _hourly()
    if failed_write == "visible":
        monkeypatch.setattr(
            app_paths,
            "_write_file_bytes_via_powershell",
            Mock(side_effect=OSError("합성 교체 실패")),
        )
        with pytest.raises(OSError, match="합성 교체 실패"):
            manager.add(record)
        assert visible.read_bytes() == original
        assert manager.records == ()
    else:
        monkeypatch.setattr(
            app_paths,
            "_write_file_bytes_atomic_python",
            Mock(side_effect=OSError("합성 캐시 실패")),
        )
        assert manager.add(record) is True
        assert manager.latest() == record
        assert LifeRecordManager(runtime).latest() == record


def test_replace_latest_preserves_metadata_and_previous_before_excludes_self(manager):
    previous = _hourly(8)
    latest = _hourly(source="heartbeat_recovery")
    assert manager.add(previous)
    assert manager.add(latest)
    output = replacement_output(latest)
    updated_at = _at(10, 5)

    replaced = manager.replace_latest(latest.id, output, updated_at)

    assert manager.previous_before(latest.id) == previous
    assert manager.previous_before(previous.id) is None
    assert replaced.updated_at == updated_at
    assert_replaced(latest, replaced, output)


def test_replace_latest_rejects_non_latest_id_without_mutation(manager):
    previous, latest = _hourly(8), _hourly()
    assert manager.add(previous)
    assert manager.add(latest)

    with pytest.raises(LifeRecordStoreError, match="not_latest"):
        manager.replace_latest(previous.id, replacement_output(previous), previous.updated_at)
    assert manager.records == (latest, previous)


def test_replace_latest_compare_and_swap_rejects_stale_manager_snapshot(manager):
    latest = _hourly()
    assert manager.add(latest)
    first = LifeRecordManager(manager.store_path)
    stale = LifeRecordManager(manager.store_path)
    winner = replacement_output(latest, activity="첫 합성 교체")
    committed = first.replace_latest_if_unchanged(latest, winner, _at(10, 1))

    with pytest.raises(LifeRecordStoreError, match="stale_record"):
        stale.replace_latest_if_unchanged(latest, replacement_output(latest), _at(10, 2))
    assert LifeRecordManager(manager.store_path).latest() == committed
    assert_replaced(latest, committed, winner)


def _interleave_writes(monkeypatch, first_write, second_write):
    """첫 번째 파일 저장을 보류한 채 다른 스레드에서 두 번째 쓰기를 시작한다."""
    at_save, allow_save, second_started = Event(), Event(), Event()
    save = app_paths.save_json_data

    def pause_first_save(*args, **kwargs):
        if not at_save.is_set():
            at_save.set()
            assert allow_save.wait(5)
        return save(*args, **kwargs)

    def start_second():
        second_started.set()
        return second_write()

    threads = []

    def submit(write):
        result = Future()

        def run():
            try:
                result.set_result(write())
            except BaseException as error:
                result.set_exception(error)

        thread = Thread(target=run, daemon=True)
        threads.append(thread)
        thread.start()
        return result

    monkeypatch.setattr(app_paths, "save_json_data", pause_first_save)
    first = submit(first_write)
    try:
        assert at_save.wait(5)
        second = submit(start_second)
        assert second_started.wait(5)
    finally:
        allow_save.set()
        for thread in threads:
            thread.join(5)
            assert not thread.is_alive()
    return first.result(), second


@pytest.mark.parametrize(
    ("first_op", "second_op", "expected_second"),
    [
        ("replace", "replace", "stale_record"),
        ("replace", "add", True),
        ("add", "replace", "stale_record"),
        ("add", "add", False),
    ],
)
def test_concurrent_writers_preserve_every_committed_change(
    manager, monkeypatch, first_op, second_op, expected_second
):
    original, new_record = _hourly(), _hourly(10)
    assert manager.add(original)
    first, second = (LifeRecordManager(manager.store_path) for _ in range(2))
    winner = replacement_output(original, activity="첫 합성 교체")
    other = replacement_output(original, activity="경합 중인 합성 교체")

    def write(store, op, output, updated_at):
        if op == "add":
            return store.add(new_record)
        return store.replace_latest_if_unchanged(original, output, updated_at)

    committed, contender = _interleave_writes(
        monkeypatch,
        lambda: write(first, first_op, winner, _at(10, 1)),
        lambda: write(second, second_op, other, _at(10, 2)),
    )
    if expected_second == "stale_record":
        with pytest.raises(LifeRecordStoreError, match="^stale_record$"):
            contender.result()
    else:
        assert contender.result() is expected_second

    if first_op == "replace":
        assert_replaced(original, committed, winner)
        expected_original = committed
    else:
        assert committed is True
        expected_original = original
    expected = (
        (new_record, expected_original) if "add" in (first_op, second_op) else (expected_original,)
    )
    assert LifeRecordManager(manager.store_path).records == expected


def test_public_dict_is_detached_and_uses_requested_view_timezone():
    record = make_record(_at(23), _at(0, day=2))
    public = to_public_dict(record, "UTC", "ko")
    public["entries"][0]["activity"] = "외부 변경"
    public["mood_snapshot"]["label"] = "외부 변경"

    assert public["inactive_started_at"].endswith("+00:00")
    assert public["view_timezone"] == "UTC"
    assert public["locale"] == "ko"
    assert public["timezone"] == "Asia/Seoul"
    assert record.entries[0].activity == "합성 자료 정리"
    assert record.mood_snapshot["label"] == "차분함"

import json
import sys
from datetime import datetime, timedelta, timezone
from math import inf, nan
from types import MappingProxyType
from zoneinfo import ZoneInfo

import pytest

from src.ai.life_record_types import (
    LifeRecordValidationError,
    create_life_record,
    life_record_to_dict,
    parse_and_validate_life_record_output,
    parse_life_record_store,
    stable_life_record_id,
)


SEOUL = ZoneInfo("Asia/Seoul")
NEW_YORK = ZoneInfo("America/New_York")
START = datetime(2099, 6, 1, 9, tzinfo=SEOUL)
END = START + timedelta(hours=1)


def _entry(start: datetime, end: datetime, place: str = "가상 도서관") -> dict:
    return {
        "started_at": start.isoformat(),
        "ended_at": end.isoformat(),
        "place": place,
        "activity": "합성 자료 정리",
    }


def _output(start: datetime = START, end: datetime = END) -> dict:
    return {
        "entries": [_entry(start, end)],
        "ending_state": {"place": "가상 도서관", "summary": "정리를 마침"},
    }


def _parse_raw(raw, start=START, end=END, zone="Asia/Seoul"):
    return parse_and_validate_life_record_output(raw, inactive_started_at=start, returned_at=end,
                                                 timezone_name=zone)


def _parse(payload, start=START, end=END, zone="Asia/Seoul"):
    return _parse_raw(json.dumps(payload, ensure_ascii=False), start, end, zone)


def _stored(*records):
    return parse_life_record_store(json.dumps({"version": 1, "records": records}, ensure_ascii=False))


def _mood() -> dict:
    return {
        "label": "차분함",
        "valence": 0.2,
        "energy": 0.4,
        "bond": 0.5,
        "stress": 0.1,
        "short_term_mood": "안정적",
    }


def _record_dict(
    start: datetime | None = None,
    end: datetime | None = None,
    *,
    timezone_name: str = "Asia/Seoul",
) -> dict:
    start, end = start or START, end or END
    created = datetime(2099, 6, 1, 10, 1, tzinfo=SEOUL)
    return {
        "id": stable_life_record_id(start, end),
        "inactive_started_at": start.isoformat(),
        "returned_at": end.isoformat(),
        "created_at": created.isoformat(),
        "updated_at": created.isoformat(),
        "revision": 1,
        "timezone": timezone_name,
        "inactive_start_source": "graceful_exit",
        "mood_snapshot": _mood(),
        "entries": [_entry(start, end)],
        "ending_state": {"place": "가상 도서관", "summary": "정리를 마침"},
    }


def _assert_code(code: str, function, *args, **kwargs) -> None:
    with pytest.raises(LifeRecordValidationError) as error:
        function(*args, **kwargs)
    assert error.value.code == code
    assert str(error.value) == code


@pytest.mark.parametrize(
    "source",
    [
        "graceful_exit",
        "heartbeat_recovery",
        "summary_graceful_exit",
        "summary_heartbeat_recovery",
    ],
)
def test_record_store_accepts_legacy_and_summary_anchor_sources(source: str) -> None:
    envelope = {"version": 1, "records": [{**_record_dict(), "inactive_start_source": source}]}

    records = parse_life_record_store(json.dumps(envelope, ensure_ascii=False))

    assert records[0].inactive_start_source == source


def test_model_output_parses_exact_contract_and_canonicalizes_seconds():
    start = datetime(2099, 6, 1, 9, 0, 0, 900000, tzinfo=SEOUL)
    end = datetime(2099, 6, 1, 10, 0, 0, 800000, tzinfo=SEOUL)

    payload = _parse(_output(start, end), start, end)

    assert len(payload.entries) <= 24
    assert payload.entries[0].started_at.microsecond == 0
    assert payload.entries[-1].ended_at.microsecond == 0
    assert payload.ending_state.place == payload.entries[-1].place
    assert payload.ending_state.summary == "정리를 마침"


@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        (lambda value: value.update(extra=True), "extra_field"),
        (lambda value: value.update(ending_state={"place": "가상 도서관", "status": "정리를 마침"}), "extra_field"),
        (lambda value: value.pop("ending_state"), "missing_field"),
        (lambda value: value.update(entries=[]), "invalid_entries"),
        (lambda value: value.update(entries=value["entries"] * 25), "invalid_entries"),
        (lambda value: value["entries"][0].update(extra=True), "extra_field"),
        (lambda value: value["entries"][0].update(place=" "), "invalid_text"),
        (lambda value: value["ending_state"].update(extra=True), "extra_field"),
        (lambda value: value["ending_state"].update(summary=""), "invalid_text"),
        (lambda value: value["ending_state"].update(place=" "), "invalid_text"),
    ],
)
def test_model_output_rejects_shape_and_text_violations(mutation, code):
    value = _output()
    mutation(value)
    _assert_code(code, _parse, value)


@pytest.mark.parametrize(
    ("raw", "valid"),
    [
        ('{"entries": [], "ending_state": {}} 설명', False),
        ('설명 {"entries": [], "ending_state": {}}', False),
        ('```json\n{"entries": [], "ending_state": {}}\n```', True),
    ],
)
def test_parser_only_strips_an_exact_json_code_fence(raw, valid):
    _assert_code("invalid_entries" if valid else "invalid_json", _parse_raw, raw)


@pytest.mark.parametrize(
    ("entries", "code"),
    [
        (
            lambda start, end: [
                _entry(start, start + timedelta(minutes=20)),
                _entry(start + timedelta(minutes=25, seconds=1), end),
            ],
            "gap",
        ),
        (
            lambda start, end: [
                _entry(start, start + timedelta(minutes=25, seconds=1)),
                _entry(start + timedelta(minutes=20), end),
            ],
            "overlap",
        ),
        (lambda start, end: [_entry(end, start)], "invalid_range"),
        (lambda start, end: [_entry(start, start)], "invalid_range"),
        (lambda start, end: [_entry(start, start + timedelta(minutes=2)), _entry(start, end)], "invalid_range"),
        (lambda start, end: [_entry(start - timedelta(minutes=5, seconds=1), end)], "out_of_range"),
        (lambda start, end: [_entry(start, end - timedelta(minutes=5, seconds=1))], "out_of_range"),
        (lambda start, end: [
            _entry(start + timedelta(minutes=2), start + timedelta(minutes=4)),
            _entry(start + timedelta(minutes=1), end),
        ], "invalid_range"),
        (lambda start, end: [
            _entry(start - timedelta(minutes=5), start), _entry(start, end),
        ], "invalid_range"),
    ],
)
def test_model_output_rejects_invalid_utc_continuity(entries, code):
    value = _output()
    value["entries"] = entries(START, END)
    _assert_code(code, _parse, value)


@pytest.mark.parametrize("intervals", [
    [(-120, -60)], [(60, 120)], [(-30, -1), (1, 60)],
], ids=["before-host", "touching-host-end", "first-entry-outside"])
def test_model_output_rejects_entries_without_any_time_inside_short_host(intervals):
    end = START + timedelta(minutes=1)
    value = _output(START, end)
    value["entries"] = [
        _entry(START + timedelta(seconds=left), START + timedelta(seconds=right))
        for left, right in intervals
    ]

    _assert_code("out_of_range", _parse, value, START, end)


@pytest.mark.parametrize("drift", [timedelta(minutes=5), -timedelta(minutes=5)])
def test_model_output_repairs_five_minute_drift_at_host_and_internal_boundaries(drift):
    middle = START + timedelta(minutes=30)
    value = _output()
    value["entries"] = [_entry(START + drift, middle), _entry(middle + drift, END - drift)]

    left, right = _parse(value).entries

    assert left.started_at == START and right.ended_at == END
    assert min(middle, middle + drift) <= left.ended_at <= max(middle, middle + drift)
    assert left.ended_at == right.started_at


def test_model_output_preserves_a_one_second_entry_inside_a_short_overlap():
    middle = START + timedelta(minutes=20)
    later = middle + timedelta(seconds=1)
    value = _output()
    value["entries"] = [
        _entry(START, middle + timedelta(minutes=5)),
        _entry(middle, later),
        _entry(later, END),
    ]

    left, short, right = _parse(value).entries

    assert left.ended_at == short.started_at == middle
    assert short.ended_at == right.started_at == later


def test_model_output_aligns_ending_place_with_last_entry_and_preserves_summary():
    middle = START + timedelta(minutes=30)
    value = _output()
    value["entries"] = [_entry(START, middle), _entry(middle, END, "가상 자료실")]

    ending = _parse(value).ending_state

    assert (ending.place, ending.summary) == ("가상 자료실", value["ending_state"]["summary"])


@pytest.mark.parametrize(("stamp", "code"), [
    ("2099-06-01T09:00:00", "invalid_datetime"), ("2099-06-01T09:00:00+08:00", "invalid_timezone_offset"),
])
def test_model_output_rejects_naive_and_wrong_zone_offset(stamp, code):
    value = _output()
    value["entries"][0]["started_at"] = stamp
    _assert_code(code, _parse, value)


def test_new_york_accepts_folds_and_rejects_spring_gap_and_wrong_offset():
    fold0 = datetime(2099, 11, 1, 1, 0, tzinfo=NEW_YORK, fold=0)
    fold1 = datetime(2099, 11, 1, 1, 30, tzinfo=NEW_YORK, fold=1)
    payload = _parse(_output(fold0, fold1), fold0, fold1, "America/New_York")
    assert payload.entries[0].ended_at.astimezone(timezone.utc) > fold0.astimezone(timezone.utc)

    gap_start = datetime(2099, 3, 8, 2, 10, tzinfo=NEW_YORK)
    gap_end = datetime(2099, 3, 8, 3, 20, tzinfo=NEW_YORK)
    _assert_code("invalid_timezone_offset", _parse, _output(gap_start, gap_end),
                 gap_start, gap_end, "America/New_York")

    start = datetime(2099, 1, 2, 9, 0, tzinfo=NEW_YORK)
    end = datetime(2099, 1, 2, 10, 0, tzinfo=NEW_YORK)
    wrong = _output(start, end)
    wrong["entries"][0]["started_at"] = "2099-01-02T09:00:00-04:00"
    _assert_code("invalid_timezone_offset", _parse, wrong, start, end, "America/New_York")


def test_model_output_repairs_internal_gap_across_new_york_clock_change():
    start = datetime(2099, 11, 1, 0, 30, tzinfo=NEW_YORK)
    end = datetime(2099, 11, 1, 2, 30, tzinfo=NEW_YORK)
    left_end = start.replace(hour=1, minute=58)
    right_start = end.replace(hour=1, minute=3, fold=1)
    value = _output(start, end)
    value["entries"] = [_entry(start, left_end), _entry(right_start, end)]

    left, right = _parse(value, start, end, "America/New_York").entries

    joined = left.ended_at.astimezone(timezone.utc)
    assert joined == right.started_at.astimezone(timezone.utc)
    assert left_end.astimezone(timezone.utc) <= joined <= right_start.astimezone(timezone.utc)
    assert left.ended_at.tzinfo == right.started_at.tzinfo == NEW_YORK


def test_stable_id_uses_utc_integer_second_instants():
    start = datetime(2099, 6, 1, 9, 0, 0, 987654, tzinfo=SEOUL)
    end = datetime(2099, 6, 1, 10, 0, 0, 123456, tzinfo=SEOUL)

    assert stable_life_record_id(start, end) == stable_life_record_id(
        start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    )
    assert len(stable_life_record_id(start, end)) == 64


def test_factory_and_serialization_produce_immutable_valid_record():
    data = _record_dict()
    record = create_life_record(**data)
    original_label = record.mood_snapshot["label"]
    data["mood_snapshot"]["label"] = "외부 변경"

    assert record.mood_snapshot["label"] == original_label
    assert isinstance(record.mood_snapshot, MappingProxyType)
    with pytest.raises(TypeError):
        record.ending_state["summary"] = "변경"  # type: ignore[index]
    assert life_record_to_dict(record)["id"] == record.id
    assert life_record_to_dict(record)["ending_state"]["summary"] == "정리를 마침"


def test_store_round_trips_exact_envelope_and_records():
    records = _stored(_record_dict())

    assert len(records) == 1
    assert records[0].revision == 1
    assert records[0].entries[0].place == "가상 도서관"


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda envelope: envelope.update(extra=True), "extra_field"),
        (lambda envelope: envelope.pop("records"), "missing_field"),
        (lambda envelope: envelope.update(version=True), "invalid_store"),
        (lambda envelope: envelope.update(version=1.0), "invalid_store"),
        (lambda envelope: envelope.update(version=2), "invalid_store"),
        (lambda envelope: envelope.update(records={}), "invalid_store"),
        (lambda envelope: envelope["records"][0].update(extra=True), "extra_field"),
        (lambda envelope: envelope["records"][0].update(id="0" * 64), "invalid_id"),
        (lambda envelope: envelope["records"][0].update(timezone="Invalid/Zone"), "invalid_timezone"),
        (lambda envelope: envelope["records"][0]["entries"][0].update(
            started_at=(START + timedelta(seconds=1)).isoformat()), "out_of_range"),
        (lambda envelope: envelope["records"][0]["ending_state"].update(place="가상 자료실"), "invalid_ending_state"),
        (lambda envelope: envelope["records"][0].update(inactive_start_source="manual"), "invalid_source"),
        (lambda envelope: envelope["records"][0].update(inactive_start_source=[]), "invalid_source"),
        (lambda envelope: envelope["records"][0].update(inactive_start_source={}), "invalid_source"),
        (lambda envelope: envelope["records"][0].update(revision=True), "invalid_revision"),
        (lambda envelope: envelope["records"][0].update(revision=0), "invalid_revision"),
        (
            lambda envelope: envelope["records"][0].update(
                ending_state={"place": "가상 도서관", "status": "정리를 마침"}
            ),
            "extra_field",
        ),
        (lambda envelope: envelope["records"][0]["mood_snapshot"].update(extra=1), "extra_field"),
        (lambda envelope: envelope["records"][0]["mood_snapshot"].update(label=""), "invalid_text"),
        (lambda envelope: envelope["records"][0]["mood_snapshot"].update(valence=True), "invalid_mood"),
        (lambda envelope: envelope["records"][0]["mood_snapshot"].update(valence=nan), "invalid_mood"),
        (lambda envelope: envelope["records"][0]["mood_snapshot"].update(stress=inf), "invalid_mood"),
    ],
)
def test_store_rejects_strict_contract_violations(mutate, code):
    envelope = {"version": 1, "records": [_record_dict()]}
    mutate(envelope)

    _assert_code(code, parse_life_record_store, json.dumps(envelope, ensure_ascii=False))


def test_store_rejects_duplicate_ids_and_invalid_chronology():
    record = _record_dict()
    _assert_code("duplicate_id", _stored, record, record)
    record["updated_at"] = "2099-06-01T09:59:00+09:00"
    _assert_code("invalid_range", _stored, record)


def test_store_rejects_non_object_envelope_with_store_error():
    _assert_code("invalid_store", parse_life_record_store, "[]")


@pytest.mark.parametrize("stored", [False, True], ids=["model_output", "store"])
def test_record_text_is_trimmed(stored):
    value = _record_dict() if stored else _output()
    value["entries"][0].update(place=" 가상 도서관 ", activity=" 합성 자료 정리 ")
    value["ending_state"].update(place=" 가상 도서관 ", summary=" 정리를 마침 ")
    if stored:
        value["mood_snapshot"].update(label=" 차분함 ", short_term_mood=" 안정적 ")
        parsed, = _stored(value)
        assert (parsed.mood_snapshot["label"], parsed.mood_snapshot["short_term_mood"]) == ("차분함", "안정적")
        ending = parsed.ending_state["place"], parsed.ending_state["summary"]
    else:
        parsed = _parse(value)
        ending = parsed.ending_state.place, parsed.ending_state.summary
    assert (parsed.entries[0].place, parsed.entries[0].activity) == ("가상 도서관", "합성 자료 정리")
    assert ending == ("가상 도서관", "정리를 마침")


def test_store_rejects_fractional_persisted_endpoint_and_new_york_offset_mismatch():
    fractional = dict(_record_dict(), created_at="2099-06-01T10:01:00.100000+09:00")
    _assert_code("invalid_datetime", _stored, fractional)
    start = datetime(2099, 1, 2, 9, tzinfo=NEW_YORK)
    wrong = _record_dict(start, start + timedelta(hours=1), timezone_name="America/New_York")
    wrong["inactive_started_at"] = "2099-01-02T09:00:00-04:00"
    _assert_code("invalid_timezone_offset", _stored, wrong)


def test_public_dto_repr_does_not_expose_record_content_or_timestamps():
    sentinel = "SYNTHETIC_REPR_SENTINEL_2099"
    output_data, record_data = _output(), _record_dict()
    for value in (output_data, record_data):
        value["entries"][0].update(place=sentinel, activity=sentinel)
        value["ending_state"] = {"place": sentinel, "summary": sentinel}
    record_data["mood_snapshot"].update(label=sentinel, short_term_mood=sentinel)
    output = _parse(output_data)
    rendered = repr((output.entries[0], output.ending_state, output, create_life_record(**record_data)))
    assert sentinel not in rendered and "2099-" not in rendered


def test_model_and_store_normalize_huge_json_integer_parse_errors():
    digits = "9" * 4301
    _assert_code("invalid_json", _parse_raw, f'{{"entries":{digits},"ending_state":{{}}}}')
    _assert_code("invalid_store", parse_life_record_store, f'{{"version":{digits},"records":[]}}')


def test_model_and_store_normalize_extreme_datetime_overflow():
    extreme = datetime.max.replace(tzinfo=timezone(-timedelta(hours=23)))
    _assert_code("invalid_datetime", _parse, _output(), extreme, END)
    _assert_code("invalid_datetime", _stored, dict(_record_dict(), returned_at=extreme.isoformat()))


@pytest.mark.parametrize(("number", "runtime_limit", "valid"), [
    (10**639, None, True), (10**5000, None, False), (10**1000, 1000, False),
    (10**640 - 1, 640, True), (10**640, 640, False),
], ids=["finite", "unserializable", "runtime-1000", "max-640", "over-640"])
def test_mood_axis_integer_limits_in_factory_and_store(number, runtime_limit, valid):
    record = _record_dict()
    record["mood_snapshot"]["valence"] = number
    original = sys.get_int_max_str_digits()
    try:
        if runtime_limit is not None:
            sys.set_int_max_str_digits(runtime_limit)
        if valid:
            built = create_life_record(**record)
            saved, = _stored(life_record_to_dict(built))
            assert saved.mood_snapshot["valence"] == number
        else:
            _assert_code("invalid_mood", create_life_record, **record)
    finally:
        sys.set_int_max_str_digits(original)
    assert sys.get_int_max_str_digits() == original

"""생활 기록의 공개 생성·검증 경로를 사용하는 합성 테스트 데이터."""

from dataclasses import replace
from datetime import datetime, timezone

from src.ai.life_record_types import (
    LifeRecord,
    LifeRecordOutput,
    create_life_record,
    parse_and_validate_life_record_output,
    stable_life_record_id,
)
from tests.life_record_runtime_fixtures import valid_output


_STORED_MOOD = {
    "label": "차분함",
    "short_term_mood": "안정적",
    "valence": 0.1,
    "energy": 0.2,
    "bond": 0.3,
    "stress": 0.1,
}
GENERATION_MOOD = {**_STORED_MOOD, "label": "calm", "short_term_mood": "steady", "stress": 0.4}


def make_record(
    start: datetime,
    end: datetime,
    *,
    activity: str = "합성 자료 정리",
    place: str = "합성 온실",
    summary: str = "정리를 마쳤다.",
    source: str = "graceful_exit",
    created_at: datetime | None = None,
    mood_snapshot=None,
) -> LifeRecord:
    created = created_at or end
    return create_life_record(
        id=stable_life_record_id(start, end),
        inactive_started_at=start,
        returned_at=end,
        created_at=created,
        updated_at=created,
        revision=1,
        timezone=getattr(start.tzinfo, "key", "UTC"),
        inactive_start_source=source,
        mood_snapshot=_STORED_MOOD if mood_snapshot is None else mood_snapshot,
        entries=[{"started_at": start, "ended_at": end, "place": place, "activity": activity}],
        ending_state={"place": place, "summary": summary},
    )


def replacement_output(
    record: LifeRecord, *, activity="새 합성 일정을 보냈다."
) -> LifeRecordOutput:
    start, end = record.inactive_started_at, record.returned_at
    return parse_and_validate_life_record_output(
        valid_output(start=start, end=end, activity=activity),
        inactive_started_at=start,
        returned_at=end,
        timezone_name=record.timezone,
    )


def assert_replaced(original: LifeRecord, current: LifeRecord, output: LifeRecordOutput):
    """새 결과 전체를 반영하면서 기존 기록의 식별자와 메타데이터를 보존한다."""
    assert current.updated_at.astimezone(timezone.utc) > original.updated_at.astimezone(
        timezone.utc
    )
    assert current == replace(
        original,
        updated_at=current.updated_at,
        revision=original.revision + 1,
        entries=output.entries,
        ending_state={"place": output.ending_state.place, "summary": output.ending_state.summary},
    )

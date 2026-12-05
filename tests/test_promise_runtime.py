from datetime import datetime

from src.core.promise_runtime import (
    build_promise_nudge_prompt,
    collect_promise_ids,
    promise_fire_signature,
    should_suppress_duplicate_promise_fire,
)


def test_should_suppress_duplicate_promise_fire_checks_queue_and_recent_history():
    payload = {"title": "Calibrate", "trigger_at": "2032-06-01T10:00:00+09:00"}
    repeated = dict(payload, title="CALIBRATE", trigger_at="2032-06-01T10:00:33+09:00")

    assert should_suppress_duplicate_promise_fire(
        repeated,
        active_signature="",
        queued_payloads=[payload],
        recent_signatures={},
        now_dt=datetime(2032, 6, 1, 10),
    ) is True
    assert should_suppress_duplicate_promise_fire(
        repeated,
        active_signature="",
        queued_payloads=[],
        recent_signatures={promise_fire_signature(payload): datetime(2032, 6, 1, 10)},
        now_dt=datetime(2032, 6, 1, 10, 11),
    ) is False


def test_collect_promise_ids_accepts_dicts_and_objects():
    class Reminder:
        id = "object-1"

    assert collect_promise_ids([{"id": "dict-1"}, Reminder(), {"id": ""}]) == ["dict-1", "object-1"]


def test_build_promise_nudge_prompt_localizes_korean_message():
    prompt = build_promise_nudge_prompt(
        language="ko",
        title="기업 조사",
        source_excerpt="8시에 기업 조사 시작",
    )

    assert "마스터와의 대화 약속 시간이 되었어" in prompt
    assert "약속 제목은 '기업 조사'" in prompt
    assert "원래 맥락은 '8시에 기업 조사 시작'" in prompt


def test_build_promise_nudge_prompt_uses_custom_user_name():
    prompt = build_promise_nudge_prompt(
        language="en",
        title="research",
        source_excerpt="start research at eight",
        user_name="Captain",
    )

    assert "conversation promise with Captain" in prompt
    assert "Master" not in prompt


def test_build_promise_nudge_prompt_uses_korean_particle_for_custom_user_name():
    prompt = build_promise_nudge_prompt(
        language="ko",
        title="기업 조사",
        source_excerpt="8시에 기업 조사 시작",
        user_name="선장",
    )

    assert "선장과의 대화 약속 시간이 되었어" in prompt
    assert "선장와의" not in prompt

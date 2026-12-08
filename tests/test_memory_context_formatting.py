"""검색 결과가 같을 때 모델에 전달되는 구획 순서와 줄바꿈을 고정한다."""

import asyncio
from types import SimpleNamespace as Item
from unittest.mock import AsyncMock

from src.ai import memory_context_builder as builder
from src.ai.memory_types import MemoryContextTrace


def test_profile_recall_and_calendar_sections_preserve_layout_and_source_ids(monkeypatch):
    important = Item(id="one", summary="합성 요약 가")
    related = Item(id="two", summary="합성 요약 나", timestamp="2099-03-04")
    recent = Item(id="three", summary="합성 요약 다", timestamp="날짜 없음")
    fact = Item(id="fact", category="도형", content="가상 타일", effective_at="2099-01-02")
    client = Item(
        settings={"experience_memory_enabled": False, "prompt_language": "ko"},
        user_profile=Item(basic_info={"name": "가상 표식"}, get_all_facts=lambda: [fact]),
        ene_profile=Item(core_profile={"identity": ["도형 안내"]}, facts=[fact]),
        memory_manager=Item(get_important=lambda: [important], get_recent=lambda count: [related, recent]),
        calendar_manager=Item(
            get_all_events=lambda: [],
            get_upcoming_events=lambda days: [Item(date="2099-03-04", title="합성 점검", description="도형", completed=True)],
            get_recent_or_latest_conversation_counts=lambda **_: {"2099-03-03": 2},
            get_head_pat_count=lambda _: 3,
        ),
    )
    chunk = Item(memory_id="two", start_turn_index=1, end_turn_index=2, messages=[], text="합성 줄 가\n합성 줄 나")
    candidates = Item(unresolved=False, related=[(important, 1), (related, 0.5)], activated_ids=set())
    monkeypatch.setattr(builder, "_find_memory_candidates", AsyncMock(return_value=candidates))
    monkeypatch.setattr(builder, "_select_memory_excerpts", AsyncMock(return_value=([(chunk, 1, {})], "", set())))
    trace = MemoryContextTrace()
    rendered = asyncio.run(builder.build_memory_context(client, "가상 타일", trace=trace, head_pat_count_before_message=1))
    labels = builder.memory_context_labels(client)
    expected = "\n".join([
        f"[{labels['master_basic']}]", "- 이름: 가상 표식",
        f"[{labels['master_facts']}]", "- [도형] : 가상 타일", "  state: active; effective_at: 2099-01-02",
        f"[{labels['ene_basic']}]", "- 도형 안내", f"[{labels['ene_facts']}]", "- [도형] 가상 타일",
        "", "[중요한 기억]", "- 합성 요약 가", "", "[관련된 과거 기억]", "- 합성 요약 나",
        "", "[회상된 원문 조각]", "- 조각 1 (turn 1-2) [source: two; time: ]", "  합성 줄 가", "  합성 줄 나",
        "[최근 대화 기록]", "- 합성 요약 다", "", "[다가오는 일정]", "- 03월 04일: 합성 점검 (도형) ✓ 완료",
        "", "[최근 대화 활동]", "- 03월 03일: 2회", "", "[오늘 상호작용]",
        "- 오늘 쓰다듬은 횟수: 3회", "- 지금 쓰다듬은 횟수: 1회",
    ])
    assert rendered[rendered.index(f"[{labels['master_basic']}]"):] == expected
    assert trace.fact_ids == ["fact"]
    assert trace.summary_ids == ["one", "two", "three"]
    assert trace.raw_chunks == [("two", 1, 2)]

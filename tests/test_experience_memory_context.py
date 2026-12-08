"""기존 원문 예산과 현재 상태를 지키는 경험 전달."""
import asyncio
from types import SimpleNamespace
import pytest

from src.ai.memory import MemoryManager
from src.ai.memory_context_builder import build_memory_context
from src.ai.memory_types import MemoryContextTrace, MemoryEntry
from tests.test_experience_memory import memory


def client_for(tmp_path, enabled=True, raw_limit=2):
    manager = MemoryManager(tmp_path / "memory.json")
    manager.memories = [memory()]
    return SimpleNamespace(memory_manager=manager, _prompt_language=lambda: "ko", settings=SimpleNamespace(config={
        "experience_memory_enabled": enabled, "max_raw_chunks_in_context": raw_limit,
        "max_important_memories": 0, "max_recent_memories": 0,
    }))


def test_enabled_context_preserves_advice_reaction_once_with_sources(tmp_path):
    client = client_for(tmp_path)
    trace = MemoryContextTrace()
    context = asyncio.run(build_memory_context(client, "나무 모빌 균형을 맞추고 싶어", trace=trace, memory_request_id="req"))
    assert "[과거 대화 경험]" in context
    assert context.count("양쪽 무게를 맞춰보자.") == 1
    assert context.count("맞추니 수평이 됐어.") == 1
    assert trace.experience_refs[0]["memory_id"] == "past"
    assert trace.experience_chars <= 2800
    assert client.memory_manager.memories[0].retrieval_count == 1


def test_missing_setting_enables_grounded_experiences_by_default(tmp_path):
    client = client_for(tmp_path)
    del client.settings.config["experience_memory_enabled"]
    trace = MemoryContextTrace()
    context = asyncio.run(build_memory_context(client, "나무 모빌 균형", trace=trace))
    assert "[과거 대화 경험]" in context
    assert trace.experience_refs[0]["memory_id"] == "past"


@pytest.mark.parametrize("enabled", [False, "false", 0])
def test_feature_disabled_has_no_experience_search_or_block(tmp_path, enabled):
    client = client_for(tmp_path, enabled=enabled)
    trace = MemoryContextTrace()
    context = asyncio.run(build_memory_context(client, "나무 모빌 균형", trace=trace))
    assert "[과거 대화 경험]" not in context
    assert "experience_memories" not in trace.candidates


def test_zero_raw_budget_does_not_inject_raw_experiences(tmp_path):
    client = client_for(tmp_path, raw_limit=0)
    context = asyncio.run(build_memory_context(client, "나무 모빌 균형"))
    assert "양쪽 무게를 맞춰보자." not in context
    assert "맞추니 수평이 됐어." not in context


def test_unresolved_recall_cannot_be_answered_by_experience_bypass(tmp_path):
    client = client_for(tmp_path)
    trace = MemoryContextTrace()
    context = asyncio.run(build_memory_context(client, "그건 무슨 색이었지?", trace=trace, recent_memory_messages=[
        {"role": "assistant", "text": "나무 모빌 이야기였어", "turn_id": "a"}]))
    assert "MEMORY_REFERENCE_UNRESOLVED" in context
    assert "확인 질문" in context
    assert not trace.calls.get("supplemental_search")
    assert not trace.experience_refs
    assert "[과거 대화 경험]" not in context


@pytest.mark.parametrize("has_new_reply", [False, True])
def test_short_question_after_topic_switch_retrieves_new_subject_experience(tmp_path, has_new_reply):
    client = client_for(tmp_path)
    trace = MemoryContextTrace()
    messages = [
        {"role": "user", "text": "철사 풍차를 조립하고 있어.", "turn_id": "old"},
        {"role": "assistant", "text": "풍차 날개를 이야기하자.", "turn_id": "old-assistant"},
        {"role": "user", "text": "다른 주제. 나무 모빌 균형.", "turn_id": "switch"},
    ]
    if has_new_reply:
        messages.append({"role": "assistant", "text": "계속 이야기해 주세요.", "turn_id": "assistant"})
    context = asyncio.run(build_memory_context(client, "이번에도?", trace=trace, recent_memory_messages=messages))
    assert "[과거 대화 경험]" in context
    assert ("[지금 대화의 후속 응답]" in context) == has_new_reply
    assert "양쪽 무게를 맞춰보자." in context
    assert "맞추니 수평이 됐어." in context
    assert {ref["memory_id"] for ref in trace.experience_refs} == {"past"}
    assert "철사 풍차" not in context


def test_render_drops_changed_sources_and_rejects_overlong_claims(tmp_path):
    from src.ai.experience_memory import retrieve_experiences, render_experiences
    client = client_for(tmp_path)
    manager = client.memory_manager
    items = asyncio.run(retrieve_experiences(manager, "나무 모빌 균형", [], [], [(manager.memories[0], .8)]))
    manager.memories[0].original_messages[0].text = "전혀 다른 작업"
    block, selected = render_experiences(items, manager.memories, [])
    assert not block and not selected


def test_rendered_raw_blocks_share_one_budget(tmp_path):
    client = client_for(tmp_path, raw_limit=1)
    trace = MemoryContextTrace()
    asyncio.run(build_memory_context(client, "나무 모빌 균형", trace=trace))
    assert len(trace.raw_chunks) == 1
    assert len(trace.experience_refs) == 1


@pytest.mark.parametrize("limit", [0, 1, 2])
def test_raw_limit_applies_to_quotes_in_final_context(tmp_path, limit):
    client = client_for(tmp_path, raw_limit=limit)
    quotes = [
        "가상 회전판의 균형을 맞추려고 청색 추를 달았다.",
        "가상 회전판의 균형을 맞추려고 녹색 추를 달았다.",
    ]
    client.memory_manager.memories = [
        MemoryEntry(f"wheel-{i}", "회전판 조립 기록", [{"role": "user", "text": quote}],
                    "2099-01-01", entity_names=["가상 회전판"])
        for i, quote in enumerate(quotes)
    ]
    result = asyncio.run(build_memory_context(client, "가상 회전판 균형"))
    counts = [result.count(quote) for quote in quotes]
    assert max(counts) <= 1
    assert sum(counts) == limit


@pytest.mark.parametrize("change", ["delete", "edit"])
def test_experience_wait_cannot_resurrect_stale_regular_raw(tmp_path, monkeypatch, change):
    client = client_for(tmp_path)
    async def change_source(*args, **kwargs):
        if change == "delete":
            client.memory_manager.memories.clear()
        else:
            client.memory_manager.memories[0].original_messages[1].text = "수정된 제안"
        return []
    monkeypatch.setattr("src.ai.experience_memory.retrieve_experiences", change_source)
    trace = MemoryContextTrace()
    context = asyncio.run(build_memory_context(client, "나무 모빌 균형", trace=trace))
    assert "양쪽 무게를 맞춰보자." not in context
    assert not trace.raw_chunks


def test_cancellation_discards_executor_result_without_trace_or_usage(tmp_path):
    from threading import Event
    class DelayedGenerator:
        provider, model = "synthetic", "delayed"
        def __init__(self):
            self.started, self.release = Event(), Event()
            self.calls = 0
        async def embed(self, text):
            self.calls += 1
            def delayed():
                self.started.set()
                self.release.wait(5)
                return [1.0, 0.0]
            return await asyncio.get_running_loop().run_in_executor(None, delayed)
    async def run():
        client = client_for(tmp_path)
        generator = DelayedGenerator()
        client.memory_manager.embedding_generator = generator
        task = asyncio.create_task(build_memory_context(client, "나무 모빌 균형"))
        try:
            while not generator.started.is_set():
                await asyncio.sleep(.001)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            generator.release.set()
        await asyncio.sleep(.01)
        assert generator.calls == 1
        assert not client.memory_manager._raw_chunk_embedding_cache
        assert client.memory_manager.memories[0].retrieval_count == 0
        assert not (tmp_path / "memory_retrieval_trace.jsonl").exists()
    asyncio.run(run())


def test_followup_rule_uses_current_conversation_not_assistant_in_past_memory(tmp_path):
    client = client_for(tmp_path)
    initial = asyncio.run(build_memory_context(client, "나무 모빌 균형"))
    assert "[지금 대화의 후속 응답]" not in initial
    followup = asyncio.run(build_memory_context(client, "이번에도 균형을 맞추려면?", recent_memory_messages=[
        {"role": "user", "text": "나무 모빌을 다시 꺼냈어", "turn_id": "current-u"},
        {"role": "assistant", "text": "전에 무게를 맞춰서 수평이 됐었지", "turn_id": "current-a"},
    ]))
    assert "[지금 대화의 후속 응답]" in followup
    switched = asyncio.run(build_memory_context(client, "다른 이야기로 넘어가자. 나무 모빌 균형", recent_memory_messages=[
        {"role": "user", "text": "나무 모빌", "turn_id": "current-u"},
        {"role": "assistant", "text": "무게를 맞췄었지", "turn_id": "current-a"},
    ]))
    assert "[지금 대화의 후속 응답]" not in switched

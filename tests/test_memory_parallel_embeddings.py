"""기억 후보가 정해진 뒤 독립적으로 실행하는 Gemini 임베딩의 회귀 검사."""
import asyncio
from collections import Counter

import pytest

from src.ai.embedding import GeminiEmbeddingGenerator
from src.ai.memory_context_builder import build_memory_context
from src.ai.memory_types import MemoryContextTrace
from tests.test_experience_memory_context import client_for


QUESTION = "나무 모빌 균형을 어떻게 맞췄지?"
PREVIOUS = "나무 모빌을 다시 조립하고 있어."
RECENT = f"[user] {PREVIOUS}\n[assistant] 어떤 부분을 도와줄까?"
EXPANDED = f"{PREVIOUS}\n{QUESTION}"


class RecordingGemini(GeminiEmbeddingGenerator):
    """전송 경계에서만 대기하고 입력별로 구분되는 벡터를 반환한다."""

    def __init__(self):
        super().__init__("", client=object())
        self.calls = []
        self.active = self.peak = 0
        self.failure = None
        self.pause = None
        self.pause_text = RECENT

    async def embed_batch(self, texts):
        self.calls.append(tuple(texts))
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0)
            if self.pause and self.pause_text in texts:
                entered, release = self.pause
                entered.set()
                await release.wait()
            if self.failure in texts:
                raise TimeoutError("합성 지연")
            return [[1.0, len(t) / 100, t.count("모빌") / 10] for t in texts]
        finally:
            self.active -= 1


def conversation(path, *, sequential=False, enabled=True, raw_limit=2):
    client = client_for(path, enabled=enabled, raw_limit=raw_limit)
    generator = RecordingGemini()
    if sequential:
        generator.supports_parallel_retrieval = False
    manager = client.memory_manager
    manager.embedding_generator = generator
    entry = manager.memories[0]
    entry.embedding_provider, entry.embedding_model = generator.provider, generator.model
    entry.embedding = [1.0, 0.0, 0.0]
    return client, generator


async def search(client, question=QUESTION, recent=RECENT):
    trace = MemoryContextTrace()
    context = await build_memory_context(
        client, question, recent_context=recent, trace=trace, memory_request_id="turn",
        recent_memory_messages=[{"role": "user", "text": PREVIOUS, "turn_id": "u"}],
    )
    fields = trace.to_dict()
    fields.pop("timings")
    return context, fields


def test_parallel_matches_sequential_with_empty_and_reused_cache(tmp_path):
    async def run():
        baseline, serial = conversation(tmp_path / "serial", sequential=True)
        client, parallel = conversation(tmp_path / "parallel")
        for expected_peak, expected_calls in ((3, 5), (2, 3)):
            for generator in (serial, parallel):
                generator.calls.clear()
                generator.peak = 0
            expected = await search(baseline)
            actual = await search(client)
            assert actual == expected
            assert actual[1]["experience_refs"][0]["memory_id"] == "past"
            assert actual[1]["calls"]["experience_query_inputs"] == 1
            assert parallel.calls[0] == (QUESTION,)
            assert Counter(parallel.calls) == Counter(serial.calls)
            assert len(parallel.calls) == expected_calls
            assert serial.peak == 1
            assert parallel.peak == expected_peak
        assert client.memory_manager.memories[0].retrieval_count == 1
    asyncio.run(run())


@pytest.mark.parametrize("failed", [RECENT, EXPANDED, "raw"], ids=["recent", "expanded", "raw"])
def test_parallel_failure_keeps_other_evidence_without_retry(tmp_path, failed):
    async def run():
        baseline, serial = conversation(tmp_path / "serial", sequential=True)
        client, parallel = conversation(tmp_path / "parallel")
        manager = client.memory_manager
        raw = manager.build_raw_chunks(manager.memories[0])[0].text
        serial.failure = parallel.failure = raw if failed == "raw" else failed
        expected = await search(baseline)
        actual = await search(client)
        assert actual == expected
        assert actual[1]["raw_chunks"]
        assert Counter(parallel.calls) == Counter(serial.calls)
        assert parallel.calls.count((parallel.failure,)) == 1
        assert parallel.peak == 3
    asyncio.run(run())


@pytest.mark.parametrize("change", ["cancel", "replace", "model", "delete", "edit"])
def test_discard_late_parallel_result_without_usage(tmp_path, change):
    async def run():
        client, generator = conversation(tmp_path)
        manager = client.memory_manager
        original = manager.memories[0]
        entered, release = generator.pause = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(search(client))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            if change == "cancel":
                task.cancel()
            elif change == "replace":
                manager.embedding_generator = RecordingGemini()
            elif change == "model":
                generator.model = "other"
            elif change == "delete":
                manager.memories.clear()
            else:
                original.original_messages[1].text = "재료를 바꿔 보자."
        finally:
            release.set()
        if change == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            context, _ = await task
            assert not context
        assert generator.active == 0
        assert not manager._raw_chunk_embedding_cache
        assert original.retrieval_count == 0
        assert not manager.memory_file.exists()
        assert not (tmp_path / "memory_retrieval_trace.jsonl").exists()
    asyncio.run(run())


def test_no_speculative_queries_for_disabled_or_empty_search(tmp_path):
    async def run():
        client, gen = conversation(tmp_path / "off", enabled=False)
        await search(client)
        assert (EXPANDED,) not in gen.calls
        assert gen.peak == 1
        client, gen = conversation(tmp_path / "zero", raw_limit=0)
        await search(client)
        assert (RECENT,) not in gen.calls
        assert gen.peak == 1
        client, gen = conversation(tmp_path / "empty")
        client.memory_manager.memories.clear()
        await search(client)
        assert (RECENT,) not in gen.calls
        assert gen.peak == 1
    asyncio.run(run())


def test_topic_switch_with_warm_cache_uses_only_two_sequential_requests(tmp_path):
    async def run():
        client, generator = conversation(tmp_path)
        await search(client)
        generator.calls.clear()
        generator.peak = 0
        query = "다른 주제. " + QUESTION
        await search(client, query)
        assert generator.calls == [(query,), (RECENT,)]
        assert generator.peak == 1
    asyncio.run(run())


@pytest.mark.parametrize("failed", [False, True])
def test_identical_recent_and_expanded_query_sent_only_once(tmp_path, failed):
    async def run():
        client, generator = conversation(tmp_path)
        if failed:
            generator.failure = EXPANDED
        for peak in (2, 1):
            generator.peak = 0
            generator.calls.clear()
            _, trace = await search(client, recent=EXPANDED)
            assert generator.calls.count((EXPANDED,)) == 1
            assert generator.peak == peak
            assert ("experience_search" in trace["excluded"]) == failed
    asyncio.run(run())


@pytest.mark.parametrize("bad_batch", [[], [[1.0]], [[1.0, 0.0, float("nan")]]])
def test_invalid_raw_vectors_leave_independent_experience_available(tmp_path, bad_batch):
    client, generator = conversation(tmp_path)
    manager = client.memory_manager
    raw = manager.build_raw_chunks(manager.memories[0])[0]
    embed = generator.embed_batch

    async def damaged(texts):
        if raw.text in texts:
            return bad_batch
        return await embed(texts)

    generator.embed_batch = damaged
    _, trace = asyncio.run(search(client))
    assert manager._raw_chunk_cache_key(raw) not in manager._raw_chunk_embedding_cache
    assert trace["experience_refs"][0]["memory_id"] == "past"


def test_discard_late_experience_window_after_edit(tmp_path):
    async def run():
        client, generator = conversation(tmp_path)
        manager = client.memory_manager
        original = manager.memories[0]
        window = manager._create_raw_chunk(original, [m for m in original.original_messages if m.role == "user"])
        generator.pause_text = window.text
        entered, release = generator.pause = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(search(client))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            original.original_messages[0].text = "접은 종이를 다시 펼쳤어."
        finally:
            release.set()
        context, _ = await task
        assert manager._raw_chunk_cache_key(window) not in manager._raw_chunk_embedding_cache
        assert not context
        assert original.retrieval_count == 0
    asyncio.run(run())

import asyncio
import json
import sys
import types
from unittest.mock import AsyncMock

import pytest
from PyQt6.QtCore import QThread
from PyQt6.QtTest import QSignalSpy

google_module = types.ModuleType("google")
genai_module = types.ModuleType("google.genai")
genai_module.Client = object
google_module.genai = genai_module
sys.modules.setdefault("google", google_module)
sys.modules.setdefault("google.genai", genai_module)

from src.ai.knowledge_map import KnowledgeMapManager  # noqa: E402
from src.ai.knowledge_map_types import TopicMemoryHint  # noqa: E402
from src.ai.memory import MemoryManager  # noqa: E402
from src.ai.memory_context_builder import build_memory_context  # noqa: E402
from src.core.bridge import WebBridge  # noqa: E402


class _DummyMemoryManager:
    def __init__(self, summary_id=None):
        self.calls = []
        self.topic_calls = []
        self.summary_id = summary_id

    async def add_summary(self, **kwargs):
        self.calls.append(kwargs)
        if self.summary_id:
            return types.SimpleNamespace(id=self.summary_id)
        return None

    def __getattr__(self, name):
        if "topic" in name or "knowledge" in name:
            async def _record_topic_call(*args, **kwargs):
                self.topic_calls.append((name, args, kwargs))

            return _record_topic_call
        raise AttributeError(name)


class _DummyLLMClient:
    async def summarize_conversation(self, messages):
        return (
            "summary",
            [],
            [],
            {
                "memory_type": "task",
                "importance_reason": "repeated_topic",
                "confidence": 0.81,
                "entity_names": ["ENE"],
                "aliases": ["릴리즈 후보"],
                "trigger_terms": ["릴리스", "후보"],
            },
        )

    def clear_context(self):
        return None


class _DummySignal:
    def __init__(self):
        self.emitted = []

    def emit(self, *args):
        self.emitted.append(args)


class _DummySummaryTracker:
    def __init__(self, *, result=None, order=None):
        self.result = result
        self.order = order
        self.calls = []

    def register_approved_summary(self, summary_id):
        self.calls.append(summary_id)
        if self.order is not None:
            self.order.append(("tracker", summary_id))
        return self.result


class _ReviewLLMClient:
    def __init__(self):
        self.calls = []
        self.loaded_topic_context_calls = []
        self.clear_context_calls = 0

    async def summarize_conversation(self, messages, loaded_topic_memory_context=""):
        self.calls.append(list(messages))
        self.loaded_topic_context_calls.append(loaded_topic_memory_context)
        call_number = len(self.calls)
        return (
            f"요약 후보 {call_number}",
            [f"[goal] 사용자 정보 {call_number}"],
            [f"[speaking_style] 에네 정보 {call_number}"],
            {
                "memory_type": "task",
                "importance_reason": "repeated_topic",
                "confidence": 0.81,
                "entity_names": ["ENE"],
                "aliases": ["요약 후보"],
                "trigger_terms": ["요약", "후보"],
            },
        )

    def clear_context(self):
        self.clear_context_calls += 1


class _TopicReviewLLMClient:
    def __init__(self):
        self.calls = []
        self.threads = []

    async def summarize_conversation(self, messages):
        self.calls.append(list(messages))
        self.threads.append(QThread.currentThread())
        call_number = len(self.calls)
        return (
            f"topic summary {call_number}",
            [f"[goal] neutral user fact {call_number}"],
            [f"[speaking_style] neutral assistant fact {call_number}"],
            {"memory_type": "task", "confidence": 0.8},
            [
                TopicMemoryHint(
                    keyword=f"Project Topic {call_number}",
                    subject="review payload",
                    type="status_flow",
                    state="active",
                    text=f"Project Topic {call_number} review payload is ready.",
                    aliases=[f"Topic {call_number}"],
                    retrieval_terms=["review", "payload"],
                    confidence=0.77,
                ),
                {
                    "keyword": f"Project Dict {call_number}",
                    "subject": "dict payload",
                    "type": "status_flow",
                    "state": "active",
                    "text": f"Project Dict {call_number} dict payload is ready.",
                    "retrieval_terms": ["dict", "payload"],
                    "confidence": 0.66,
                    "ignored": "not exported",
                },
            ],
        )


class _TopicAutoLLMClient:
    async def summarize_conversation(self, messages):
        return (
            "auto topic summary",
            [],
            [],
            {"memory_type": "task", "confidence": 0.7},
            [
                TopicMemoryHint(
                    keyword="Project Auto",
                    subject="auto summary",
                    type="status_flow",
                    state="active",
                    text="Project Auto summary is ready.",
                    retrieval_terms=["auto", "summary"],
                    confidence=0.76,
                )
            ],
        )

    def clear_context(self):
        return None


class _DummyProfile:
    def __init__(self):
        self.calls = []

    def add_fact(self, **kwargs):
        self.calls.append(kwargs)


class _DummyKnowledgeMapManager:
    def __init__(self, *, fail_on_merge=False, fail_on_save=False):
        self.merge_calls = []
        self.save_calls = 0
        self.fail_on_merge = fail_on_merge
        self.fail_on_save = fail_on_save

    async def async_merge_hints(self, topic_hints, source_memory_id=""):
        self.merge_calls.append((list(topic_hints or []), source_memory_id))
        if self.fail_on_merge:
            raise RuntimeError("synthetic merge failure")

    def save(self):
        self.save_calls += 1
        if self.fail_on_save:
            raise RuntimeError("synthetic save failure")


def _build_pending_review(messages=None, *, topic_hints=None):
    messages = messages or [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    return {
        "messages": list(messages),
        "original_messages": [
            {
                "role": role,
                "text": text,
                "timestamp": timestamp,
                "conversation_id": "conv-review-topic",
                "turn_index": index,
            }
            for index, (role, text, timestamp) in enumerate(messages)
        ],
        "source_timestamp": "2026-04-14 20:01",
        "summary": "review summary",
        "user_facts": [],
        "ene_facts": [],
        "memory_meta": {"memory_type": "task", "confidence": 0.8},
        "topic_hints": list(topic_hints or []),
    }


@pytest.fixture
def summary_bridge(bridge, tmp_path):
    bridge.set_memory_manager(
        MemoryManager(tmp_path / "memories.json"),
        bridge.llm_client,
        knowledge_map_manager=KnowledgeMapManager(tmp_path / "topics.json"),
    )
    return bridge


def _send_turn(bridge, question="가상 조립판을 펼칩니다.", answer="조립판을 표시했습니다."):
    bridge.send_to_ai(question)
    bridge.worker.reply(answer)


def _review_payload(reviews, index=0):
    if len(reviews) <= index:
        assert reviews.wait(5000), "요약 검토 화면에 후보가 전달되어야 한다"
    assert len(reviews) == index + 1
    return json.loads(reviews[index][0])


def _assert_nothing_saved(tmp_path):
    assert MemoryManager(tmp_path / "memories.json").memories == []
    assert KnowledgeMapManager(tmp_path / "topics.json").load().topics == []


@pytest.mark.parametrize("field_count", [2, 3, 4, 5])
def test_manual_review_accepts_legacy_and_current_summary_formats(summary_bridge, field_count):
    summary = "가상 조립판의 부품 분류"
    user_facts = ["[goal] 가상 부품을 분류한다."]
    ene_facts = ["[speaking_style] 부품 이름을 먼저 말한다."]
    metadata = {"memory_type": "task"}
    hint = TopicMemoryHint(
        keyword="가상 조립판",
        subject="부품 분류",
        type="status_flow",
        state="active",
        text="원형 부품을 분류하고 있다.",
    )
    callback_results = {
        2: (summary, user_facts),
        3: (summary, user_facts, metadata),
        4: (summary, user_facts, ene_facts, metadata),
        5: (summary, user_facts, ene_facts, metadata, [hint]),
    }
    summary_bridge.llm_client.summarize_conversation = AsyncMock(
        return_value=callback_results[field_count]
    )
    reviews = QSignalSpy(summary_bridge.summary_review_ready)
    _send_turn(summary_bridge)

    summary_bridge.summarize_now()
    payload = _review_payload(reviews)

    assert payload["summary"] == summary
    assert payload["user_facts"] == user_facts
    assert payload["ene_facts"] == (ene_facts if field_count >= 4 else [])
    assert payload["memory_meta"] == (metadata if field_count >= 3 else {})
    assert payload["topic_hints"] == ([hint.to_dict()] if field_count == 5 else [])


def test_auto_summary_compatibility_call_keeps_original_turns_until_approval(summary_bridge, tmp_path):
    bridge = summary_bridge
    messages = [
        ("user", "가상 격자를 펼칩니다.", "2031-04-14 20:00"),
        ("assistant", "네 칸을 표시했습니다.", "2031-04-14 20:01"),
        ("user", "왼쪽 칸은 비워 둡니다.", "2031-04-14 20:02"),
    ]
    bridge.conversation_buffer = list(messages)
    bridge.set_llm_client(_DummyLLMClient())
    reviews = QSignalSpy(bridge.summary_review_ready)
    finished = QSignalSpy(bridge.summary_review_finished)

    # 기존 비동기 호출자도 자동 요약을 먼저 검토할 수 있어야 한다.
    asyncio.run(bridge._auto_summarize())
    payload = _review_payload(reviews)
    _assert_nothing_saved(tmp_path)
    assert bridge.conversation_buffer == messages

    bridge.approve_summary_review(json.dumps(payload))
    assert list(finished) == [["auto", "saved"]]
    entry, = MemoryManager(tmp_path / "memories.json").memories
    assert entry.conversation_id
    assert {item.conversation_id for item in entry.original_messages} == {entry.conversation_id}
    assert [(item.turn_index, item.role, item.text, item.timestamp) for item in entry.original_messages] == [
        (index, *message) for index, message in enumerate(messages)
    ]


def test_prepare_summary_review_emits_review_payload_without_saving(summary_bridge, tmp_path):
    summary_bridge.set_llm_client(_ReviewLLMClient())
    reviews = QSignalSpy(summary_bridge.summary_review_ready)
    _send_turn(summary_bridge)
    messages = list(summary_bridge.conversation_buffer)

    summary_bridge.summarize_now()

    payload = _review_payload(reviews)
    _assert_nothing_saved(tmp_path)
    assert payload["summary"] == "요약 후보 1"
    assert payload["user_facts"] == ["[goal] 사용자 정보 1"]
    assert payload["ene_facts"] == ["[speaking_style] 에네 정보 1"]
    assert payload["memory_meta"]["memory_type"] == "task"
    assert summary_bridge.conversation_buffer == messages


def test_manual_summarize_starts_review_worker_without_preparing_inline():
    dummy = type("BridgeDummy", (), {})()
    dummy.worker = None
    dummy.conversation_buffer = [
        ("user", "hello", "2026-04-14 20:00"),
        ("assistant", "hi", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.summary_notice = _DummySignal()
    dummy.started = []

    async def fail_if_called_inline():
        raise AssertionError("수동 요약은 UI 스레드에서 바로 준비하면 안 됩니다.")

    dummy._prepare_summary_review = fail_if_called_inline
    dummy._start_summary_review_worker = (
        lambda messages, success_notice=None, origin="manual", completion_action="continue": (
            dummy.started.append(
                (list(messages), success_notice, origin, completion_action)
            )
        )
    )

    WebBridge.summarize_now(dummy)

    assert dummy.started == [
        (
            [
                ("user", "hello", "2026-04-14 20:00"),
                ("assistant", "hi", "2026-04-14 20:01"),
            ],
            "요약을 확인해 주세요.",
            "manual",
            "continue",
        )
    ]


def test_summary_review_prepared_keeps_internal_origin_out_of_ui_payload():
    dummy = type("BridgeDummy", (), {})()
    messages = [("user", "hello", "2026-04-14 20:00")]
    dummy.conversation_buffer = list(messages)
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_ready = _DummySignal()
    dummy._summary_review_request = {
        "origin": "auto",
        "completion_action": "continue",
        "messages": list(messages),
    }
    dummy._summary_review_success_notice = "검토 준비 완료"
    dummy._emit_summary_review = lambda: WebBridge._emit_summary_review(dummy)
    pending = _build_pending_review(messages)

    WebBridge._on_summary_review_prepared(dummy, pending)

    assert dummy._pending_summary_review["origin"] == "auto"
    assert dummy._pending_summary_review["completion_action"] == "continue"
    assert dummy._summary_review_request is None
    payload = json.loads(dummy.summary_review_ready.emitted[0][0])
    assert "origin" not in payload
    assert "completion_action" not in payload


def test_summary_review_generation_failure_emits_origin_aware_outcome():
    dummy = type("BridgeDummy", (), {})()
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.summarize_threshold = 3
    dummy.next_auto_summary_count = 9
    dummy.conversation_buffer = [("user", "hello")]
    dummy._summary_review_request = {
        "origin": "quit",
        "completion_action": "quit",
        "messages": [("user", "hello", "2026-04-14 20:00")],
    }

    WebBridge._on_summary_review_failed(dummy, "summary_review_error")

    assert dummy.summary_review_finished.emitted == [("quit", "failed")]
    assert dummy._summary_review_request is None
    assert dummy.next_auto_summary_count == 9


@pytest.mark.parametrize("pending", [None, {"messages": [("user", "different")] }])
def test_quit_summary_review_invalid_preparation_emits_failed_outcome(pending):
    requested_messages = [("user", "hello", "2026-04-14 20:00")]
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = list(requested_messages)
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy._summary_review_request = {
        "origin": "quit",
        "completion_action": "quit",
        "messages": list(requested_messages),
    }

    WebBridge._on_summary_review_prepared(dummy, pending)

    assert dummy._summary_review_request is None
    assert dummy.summary_review_finished.emitted == [("quit", "failed")]
    assert dummy.summary_notice.emitted == [("요약할 대화 상태가 변경되었어요.", "error")]


def test_stale_summary_worker_callback_cannot_replace_new_request():
    stale_worker = object()
    current_worker = object()
    requested_messages = [("user", "new", "2026-04-14 20:01")]
    request = {
        "origin": "quit",
        "completion_action": "quit",
        "messages": list(requested_messages),
    }
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = list(requested_messages)
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_ready = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy._summary_review_worker = current_worker
    dummy._summary_review_request = request

    WebBridge._on_summary_review_prepared(
        dummy,
        _build_pending_review(),
        worker=stale_worker,
    )
    WebBridge._on_summary_review_failed(
        dummy,
        "summary_review_error",
        worker=stale_worker,
    )

    assert dummy._summary_review_request == request
    assert dummy.summary_review_ready.emitted == []
    assert dummy.summary_review_finished.emitted == []
    assert dummy.summary_notice.emitted == []


def test_cancel_summary_review_emits_origin_aware_outcome():
    dummy = type("BridgeDummy", (), {})()
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy._pending_summary_review = {
        **_build_pending_review(),
        "origin": "auto",
        "completion_action": "continue",
    }

    WebBridge.cancel_summary_review(dummy)

    assert dummy._pending_summary_review is None
    assert dummy.summary_review_finished.emitted == [("auto", "cancelled")]


def test_manual_review_publishes_topic_hints_and_saves_them_on_approval(summary_bridge, tmp_path):
    summary_bridge.set_llm_client(_TopicReviewLLMClient())
    reviews = QSignalSpy(summary_bridge.summary_review_ready)
    finished = QSignalSpy(summary_bridge.summary_review_finished)
    _send_turn(summary_bridge)

    summary_bridge.summarize_now()

    payload = _review_payload(reviews)
    keywords = [hint["keyword"] for hint in payload["topic_hints"]]
    assert keywords == ["Project Topic 1", "Project Dict 1"]
    assert "ignored" not in payload["topic_hints"][1]
    _assert_nothing_saved(tmp_path)

    summary_bridge.approve_summary_review(json.dumps(payload))
    assert list(finished) == [["manual", "saved"]]
    stored_topics = KnowledgeMapManager(tmp_path / "topics.json").load().topics
    assert {topic.keyword for topic in stored_topics} == set(keywords)


def _send_replies_with_board_topic(bridge, answers):
    topics = bridge.knowledge_map_manager
    clue = "가상 조립판의 테두리는 남색이다."
    topics.merge_hints_direct([{
        "keyword": "가상 조립판", "subject": "테두리", "type": "status_flow",
        "state": "active", "text": clue,
    }], source_memory_id="synthetic-board")
    query = "가상 조립판"
    expected = asyncio.run(topics.async_build_context_block(query, top_k=2))
    assert clue in expected
    for answer in answers:
        bridge.send_to_ai(query)
        assert expected in asyncio.run(build_memory_context(bridge.llm_client, query))
        bridge.worker.reply(answer)
    return expected


def test_manual_review_passes_the_topic_context_loaded_for_a_reply(summary_bridge):
    client = _ReviewLLMClient()
    summary_bridge.set_llm_client(client)
    reviews = QSignalSpy(summary_bridge.summary_review_ready)

    expected = _send_replies_with_board_topic(summary_bridge, ["남색 테두리를 표시했습니다."])
    summary_bridge.summarize_now()

    _review_payload(reviews)
    assert client.loaded_topic_context_calls == [expected]


@pytest.mark.parametrize("accepts_options", [False, True], ids=["legacy-pair", "metadata-with-options"])
def test_auto_review_adapts_repeated_topics_to_legacy_callbacks(summary_bridge, tmp_path, accepts_options):
    summary = "가상 판의 테두리 점검"
    facts = ["[goal] 가상 판의 테두리를 점검한다."]
    calls = []

    async def summarize_pair(messages):
        calls.append((list(messages), {}))
        return summary, facts

    async def summarize_with_metadata(messages, **options):
        calls.append((list(messages), options))
        return summary, facts, {"memory_type": "task"}

    client = summary_bridge.llm_client
    client.summarize_conversation = summarize_with_metadata if accepts_options else summarize_pair
    reviews = QSignalSpy(summary_bridge.summary_review_ready)
    finished = QSignalSpy(summary_bridge.summary_review_finished)
    context = _send_replies_with_board_topic(
        summary_bridge, ["첫 테두리를 표시했습니다.", "같은 테두리를 다시 확인했습니다."],
    )
    messages = list(summary_bridge.conversation_buffer)

    asyncio.run(summary_bridge._auto_summarize())
    payload = _review_payload(reviews)
    assert calls == [(messages, {"loaded_topic_memory_context": context} if accepts_options else {})]
    assert payload["user_facts"] == facts
    assert MemoryManager(tmp_path / "memories.json").memories == []

    summary_bridge.approve_summary_review(json.dumps(payload, ensure_ascii=False))
    assert list(finished) == [["auto", "saved"]]
    saved, = MemoryManager(tmp_path / "memories.json").memories
    assert (saved.summary, saved.memory_type) == (summary, "task" if accepts_options else "general")


def test_auto_summarize_exposes_topic_hints_for_review_without_saving(summary_bridge, tmp_path):
    summary_bridge.set_llm_client(_TopicAutoLLMClient())
    summary_bridge.set_summarize_threshold(2)
    reviews = QSignalSpy(summary_bridge.summary_review_ready)
    finished = QSignalSpy(summary_bridge.summary_review_finished)

    _send_turn(summary_bridge)

    payload = _review_payload(reviews)
    assert payload["summary"] == "auto topic summary"
    assert [hint["keyword"] for hint in payload["topic_hints"]] == ["Project Auto"]
    _assert_nothing_saved(tmp_path)
    summary_bridge.cancel_summary_review()
    assert list(finished) == [["auto", "cancelled"]]


def test_approve_summary_review_persists_edited_summary_and_selected_facts():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [
        ("user", "hello", "2026-04-14 20:00"),
        ("assistant", "hi", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = _DummyProfile()
    dummy.ene_profile = _DummyProfile()
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_ready = _DummySignal()
    dummy.summary_review_saved = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.summarize_threshold = 10
    dummy.next_auto_summary_count = 99
    dummy._ene_thought_context_buffer = ["생각"]
    dummy._pending_summary_review = {
        "messages": list(dummy.conversation_buffer),
        "original_messages": [
            {
                "role": "user",
                "text": "hello",
                "timestamp": "2026-04-14 20:00",
                "conversation_id": "conv-review-1",
                "turn_index": 0,
            },
            {
                "role": "assistant",
                "text": "hi",
                "timestamp": "2026-04-14 20:01",
                "conversation_id": "conv-review-1",
                "turn_index": 1,
            },
        ],
        "source_timestamp": "2026-04-14 20:01",
        "summary": "요약 후보",
        "user_facts": ["[goal] 저장할 사용자 정보", "[habit] 제외할 사용자 정보"],
        "ene_facts": ["[speaking_style] 저장할 에네 정보"],
        "memory_meta": {
            "memory_type": "task",
            "importance_reason": "repeated_topic",
            "confidence": 0.81,
            "entity_names": ["ENE"],
        },
    }
    dummy._persist_reviewed_summary = (
        lambda summary, user_facts, ene_facts, memory_meta, topic_hints=None: WebBridge._persist_reviewed_summary(
            dummy,
            summary,
            user_facts,
            ene_facts,
            memory_meta,
            topic_hints,
        )
    )
    dummy._drop_reviewed_messages_from_buffer = (
        lambda messages: WebBridge._drop_reviewed_messages_from_buffer(dummy, messages)
    )

    WebBridge.approve_summary_review(
        dummy,
        json.dumps(
            {
                "summary": "사용자가 고친 요약",
                "user_facts": ["[goal] 저장할 사용자 정보"],
                "ene_facts": ["[speaking_style] 저장할 에네 정보"],
                "memory_meta": {
                    "memory_type": "preference",
                    "importance_reason": "user_marked",
                    "confidence": 0.92,
                    "entity_names": ["ENE", "Project"],
                    "aliases": ["프로젝트 릴리즈"],
                    "trigger_terms": ["프로젝트", "릴리스"],
                },
            },
            ensure_ascii=False,
        ),
    )

    assert dummy.memory_manager.calls[0]["summary"] == "사용자가 고친 요약"
    assert dummy.memory_manager.calls[0]["memory_type"] == "preference"
    assert dummy.memory_manager.calls[0]["importance_reason"] == "user_marked"
    assert dummy.memory_manager.calls[0]["confidence"] == 0.92
    assert dummy.memory_manager.calls[0]["entity_names"] == ["ENE", "Project"]
    assert dummy.memory_manager.calls[0]["aliases"] == ["프로젝트 릴리즈"]
    assert dummy.memory_manager.calls[0]["trigger_terms"] == ["프로젝트", "릴리스"]
    assert dummy.user_profile.calls == [
        {
            "content": "[goal] 저장할 사용자 정보",
            "category": "fact",
            "source": "대화 요약 (2026-04-14 20:01)",
        }
    ]
    assert dummy.ene_profile.calls == [
        {
            "content": "[speaking_style] 저장할 에네 정보",
            "category": "fact",
            "source": "대화 요약 (2026-04-14 20:01)",
            "origin": "auto",
            "auto_update": True,
        }
    ]
    assert dummy.llm_client.clear_context_calls == 1
    assert dummy.conversation_buffer == []
    assert dummy._ene_thought_context_buffer == []
    assert dummy.summary_review_saved.emitted == [()]
    assert dummy.summary_review_finished.emitted == [("manual", "saved")]
    assert dummy.next_auto_summary_count == 10


def test_approve_summary_review_registers_saved_memory_before_completing_origin():
    order = []

    class _OrderedMemoryManager(_DummyMemoryManager):
        async def add_summary(self, **kwargs):
            order.append("memory")
            return await super().add_summary(**kwargs)

    messages = [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = list(messages)
    dummy.memory_manager = _OrderedMemoryManager(summary_id="memory-review-anchor")
    dummy.knowledge_map_manager = None
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = None
    dummy.ene_profile = None
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_saved = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.summarize_threshold = 3
    dummy.next_auto_summary_count = 99
    dummy._pending_summary_review = {
        **_build_pending_review(messages),
        "origin": "manual",
        "completion_action": "continue",
    }
    dummy.life_session_tracker = _DummySummaryTracker(
        result=types.SimpleNamespace(summary_id="memory-review-anchor"),
        order=order,
    )
    dummy._persist_reviewed_summary = (
        lambda summary, user_facts, ene_facts, memory_meta, topic_hints=None: WebBridge._persist_reviewed_summary(
            dummy,
            summary,
            user_facts,
            ene_facts,
            memory_meta,
            topic_hints,
        )
    )
    dummy._complete_summary_context = lambda reviewed: (
        order.append("complete"),
        WebBridge._complete_summary_context(dummy, reviewed),
    )[-1]

    WebBridge.approve_summary_review(
        dummy,
        json.dumps({"summary": "approved summary"}),
    )

    assert order == [
        "memory",
        ("tracker", "memory-review-anchor"),
        "complete",
    ]
    assert dummy.life_session_tracker.calls == ["memory-review-anchor"]
    assert dummy.conversation_buffer == []
    assert dummy._pending_summary_review is None
    assert dummy.summary_review_saved.emitted == [()]
    assert dummy.summary_review_finished.emitted == [("manual", "saved")]


@pytest.mark.parametrize("origin", ["manual", "auto", "clear", "quit"])
def test_approve_summary_review_tracker_failure_keeps_memory_and_degrades_life_records(origin):
    messages = [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = list(messages)
    dummy.memory_manager = _DummyMemoryManager(summary_id="memory-review-unregistered")
    dummy.knowledge_map_manager = None
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = None
    dummy.ene_profile = None
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_saved = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.summarize_threshold = 3
    dummy.next_auto_summary_count = 99
    dummy._pending_summary_review = {
        **_build_pending_review(messages),
        "origin": origin,
        "completion_action": origin if origin in {"clear", "quit"} else "continue",
    }
    dummy.life_session_tracker = _DummySummaryTracker(result=None)
    dummy.read_only_reasons = []
    dummy._life_records_read_only_setter = dummy.read_only_reasons.append
    dummy.clear_completions = 0
    dummy._complete_conversation_clear = lambda: setattr(
        dummy,
        "clear_completions",
        dummy.clear_completions + 1,
    )
    dummy._persist_reviewed_summary = (
        lambda summary, user_facts, ene_facts, memory_meta, topic_hints=None: WebBridge._persist_reviewed_summary(
            dummy,
            summary,
            user_facts,
            ene_facts,
            memory_meta,
            topic_hints,
        )
    )

    WebBridge.approve_summary_review(
        dummy,
        json.dumps({"summary": "durable summary"}),
    )

    assert len(dummy.memory_manager.calls) == 1
    assert dummy.life_session_tracker.calls == ["memory-review-unregistered"]
    assert dummy.read_only_reasons == ["session_tracker_degraded"]
    assert dummy.conversation_buffer == messages
    assert dummy._pending_summary_review["checkpoints"]["registration"]["status"] == "failed"
    assert dummy.summary_review_saved.emitted == []
    assert dummy.summary_review_finished.emitted == [(origin, "failed")]
    assert dummy.clear_completions == 0
    assert dummy.summary_notice.emitted == [("요약 저장 중 오류가 발생했어요.", "error")]


def test_approve_summary_review_persists_payload_topic_hints_to_knowledge_map():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager(summary_id="memory-review-1")
    dummy.knowledge_map_manager = _DummyKnowledgeMapManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = None
    dummy.ene_profile = None
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_saved = _DummySignal()
    dummy._ene_thought_context_buffer = []
    dummy._pending_summary_review = _build_pending_review(
        dummy.conversation_buffer,
        topic_hints=[
            {
                "keyword": "Original Topic",
                "subject": "pending",
                "type": "status_flow",
                "state": "active",
                "text": "Original pending topic should not be stored.",
            }
        ],
    )
    dummy._persist_reviewed_summary = (
        lambda summary, user_facts, ene_facts, memory_meta, topic_hints=None: WebBridge._persist_reviewed_summary(
            dummy,
            summary,
            user_facts,
            ene_facts,
            memory_meta,
            topic_hints,
        )
    )
    dummy._drop_reviewed_messages_from_buffer = (
        lambda messages: WebBridge._drop_reviewed_messages_from_buffer(dummy, messages)
    )

    WebBridge.approve_summary_review(
        dummy,
        json.dumps(
            {
                "summary": "approved summary",
                "user_facts": [],
                "ene_facts": [],
                "memory_meta": {"memory_type": "task", "confidence": 0.9},
                "topic_hints": [
                    {
                        "keyword": "Approved Topic",
                        "subject": "payload",
                        "type": "status_flow",
                        "state": "active",
                        "text": "Approved payload topic should be stored.",
                        "aliases": ["Approved"],
                        "retrieval_terms": ["payload", "topic"],
                        "confidence": 0.88,
                    },
                    {
                        "keyword": "Malformed Topic",
                        "subject": "payload",
                    },
                ],
            },
            ensure_ascii=False,
        ),
    )

    assert len(dummy.memory_manager.calls) == 1
    assert len(dummy.knowledge_map_manager.merge_calls) == 1
    saved_hints, source_memory_id = dummy.knowledge_map_manager.merge_calls[0]
    assert [hint["keyword"] for hint in saved_hints] == ["Approved Topic"]
    assert source_memory_id == "memory-review-1"
    assert dummy.knowledge_map_manager.save_calls == 1
    assert dummy.conversation_buffer == []
    assert dummy.summary_review_saved.emitted == [()]


def test_approve_summary_review_uses_deleted_payload_topic_hints_over_pending_original():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager(summary_id="memory-review-2")
    dummy.knowledge_map_manager = _DummyKnowledgeMapManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = None
    dummy.ene_profile = None
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_saved = _DummySignal()
    dummy._ene_thought_context_buffer = []
    dummy._pending_summary_review = _build_pending_review(
        dummy.conversation_buffer,
        topic_hints=[
            {
                "keyword": "Pending Topic",
                "subject": "pending",
                "type": "status_flow",
                "state": "active",
                "text": "Pending-only topic should not be stored.",
            }
        ],
    )
    dummy._persist_reviewed_summary = (
        lambda summary, user_facts, ene_facts, memory_meta, topic_hints=None: WebBridge._persist_reviewed_summary(
            dummy,
            summary,
            user_facts,
            ene_facts,
            memory_meta,
            topic_hints,
        )
    )
    dummy._drop_reviewed_messages_from_buffer = (
        lambda messages: WebBridge._drop_reviewed_messages_from_buffer(dummy, messages)
    )

    WebBridge.approve_summary_review(
        dummy,
        json.dumps(
            {
                "summary": "approved summary",
                "user_facts": [],
                "ene_facts": [],
                "memory_meta": {"memory_type": "task"},
                "topic_hints": [],
            },
            ensure_ascii=False,
        ),
    )

    assert len(dummy.memory_manager.calls) == 1
    assert dummy.knowledge_map_manager.merge_calls == []
    assert dummy.knowledge_map_manager.save_calls == 0
    assert dummy.conversation_buffer == []
    assert dummy.summary_review_saved.emitted == [()]


def test_persist_reviewed_summary_accepts_mixed_topic_hint_objects_and_skips_malformed():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager()
    dummy.knowledge_map_manager = _DummyKnowledgeMapManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = None
    dummy.ene_profile = None
    dummy._ene_thought_context_buffer = []
    dummy._pending_summary_review = _build_pending_review(dummy.conversation_buffer)
    dummy._drop_reviewed_messages_from_buffer = (
        lambda messages: WebBridge._drop_reviewed_messages_from_buffer(dummy, messages)
    )

    asyncio.run(
        WebBridge._persist_reviewed_summary(
            dummy,
            "approved summary",
            [],
            [],
            {"memory_type": "task"},
            [
                TopicMemoryHint(
                    keyword="Object Topic",
                    subject="object payload",
                    type="status_flow",
                    state="active",
                    text="Object topic should be stored.",
                ),
                {
                    "keyword": "Dict Topic",
                    "subject": "dict payload",
                    "type": "status_flow",
                    "state": "active",
                    "text": "Dict topic should be stored.",
                },
                {"keyword": "Incomplete Topic", "subject": "missing text"},
                "not a topic hint",
            ],
        )
    )

    saved_hints, source_memory_id = dummy.knowledge_map_manager.merge_calls[0]
    assert [hint["keyword"] for hint in saved_hints] == ["Object Topic", "Dict Topic"]
    assert source_memory_id == "conv-review-topic"
    assert dummy.knowledge_map_manager.save_calls == 1


def test_persist_reviewed_summary_returns_memory_without_completing_review_context():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager(summary_id="memory-review-standalone")
    dummy.knowledge_map_manager = None
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = _DummyProfile()
    dummy.ene_profile = None
    dummy._ene_thought_context_buffer = []
    dummy._pending_summary_review = _build_pending_review(dummy.conversation_buffer)
    dummy._drop_reviewed_messages_from_buffer = (
        lambda messages: WebBridge._drop_reviewed_messages_from_buffer(dummy, messages)
    )

    saved_memory = asyncio.run(
        WebBridge._persist_reviewed_summary(
            dummy,
            "approved summary",
            ["[goal] synthetic neutral fact"],
            [],
            {"memory_type": "task"},
            [
                {
                    "keyword": "No Manager Topic",
                    "subject": "missing manager",
                    "type": "status_flow",
                    "state": "active",
                    "text": "This topic should be skipped without a manager.",
                }
            ],
        )
    )

    assert len(dummy.memory_manager.calls) == 1
    assert len(dummy.user_profile.calls) == 1
    assert saved_memory.id == "memory-review-standalone"
    assert dummy.conversation_buffer
    assert dummy._pending_summary_review is not None


def test_persist_reviewed_summary_keeps_durable_data_pending_when_topic_save_fails():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [
        ("user", "neutral input", "2026-04-14 20:00"),
        ("assistant", "neutral reply", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager(summary_id="memory-review-3")
    dummy.knowledge_map_manager = _DummyKnowledgeMapManager(fail_on_save=True)
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = _DummyProfile()
    dummy.ene_profile = _DummyProfile()
    dummy._ene_thought_context_buffer = []
    dummy._pending_summary_review = _build_pending_review(dummy.conversation_buffer)
    dummy._drop_reviewed_messages_from_buffer = (
        lambda messages: WebBridge._drop_reviewed_messages_from_buffer(dummy, messages)
    )

    with pytest.raises(RuntimeError, match="synthetic save failure"):
        asyncio.run(
            WebBridge._persist_reviewed_summary(
                dummy,
                "approved summary",
                ["[goal] synthetic neutral fact"],
                ["[speaking_style] synthetic neutral fact"],
                {"memory_type": "task"},
                [
                    {
                        "keyword": "Failing Save Topic",
                        "subject": "save failure",
                        "type": "status_flow",
                        "state": "active",
                        "text": "Topic save failure should not rollback summary.",
                    }
                ],
            )
        )

    assert len(dummy.memory_manager.calls) == 1
    assert len(dummy.user_profile.calls) == 1
    assert len(dummy.ene_profile.calls) == 1
    assert len(dummy.knowledge_map_manager.merge_calls) == 1
    assert dummy.knowledge_map_manager.save_calls == 1
    assert dummy._pending_summary_review["saved_memory"].id == "memory-review-3"
    assert dummy._pending_summary_review["checkpoints"]["topic"]["status"] == "failed"
    assert dummy.conversation_buffer
    assert dummy._pending_summary_review is not None


def test_approve_summary_review_preserves_messages_added_after_review_started():
    dummy = type("BridgeDummy", (), {})()
    reviewed_messages = [
        ("user", "hello", "2026-04-14 20:00"),
        ("assistant", "hi", "2026-04-14 20:01"),
    ]
    new_messages = [
        ("user", "new question", "2026-04-14 20:02"),
        ("assistant", "new answer", "2026-04-14 20:03"),
    ]
    dummy.conversation_buffer = reviewed_messages + new_messages
    dummy.memory_manager = _DummyMemoryManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = None
    dummy.ene_profile = None
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_saved = _DummySignal()
    dummy._ene_thought_context_buffer = [
        {"conversation_index": 1, "thought": "old"},
        {"conversation_index": 3, "thought": "new"},
    ]
    dummy._loaded_topic_memory_context_buffer = [
        {"conversation_index": 0, "context": "old topic context"},
        {"conversation_index": 2, "context": "new topic context"},
    ]
    dummy._pending_summary_review = {
        "messages": list(reviewed_messages),
        "original_messages": [],
        "source_timestamp": "2026-04-14 20:01",
        "summary": "요약 후보",
        "user_facts": [],
        "ene_facts": [],
        "memory_meta": {},
        "origin": "auto",
        "completion_action": "continue",
    }
    dummy._persist_reviewed_summary = (
        lambda summary, user_facts, ene_facts, memory_meta, topic_hints=None: WebBridge._persist_reviewed_summary(
            dummy,
            summary,
            user_facts,
            ene_facts,
            memory_meta,
            topic_hints,
        )
    )
    dummy._drop_reviewed_messages_from_buffer = (
        lambda messages: WebBridge._drop_reviewed_messages_from_buffer(dummy, messages)
    )

    WebBridge.approve_summary_review(
        dummy,
        json.dumps({"summary": "검토한 요약"}, ensure_ascii=False),
    )

    assert dummy.conversation_buffer == new_messages
    assert dummy._ene_thought_context_buffer == [{"conversation_index": 1, "thought": "new"}]
    assert dummy._loaded_topic_memory_context_buffer == [
        {"conversation_index": 0, "context": "new topic context"}
    ]
    assert dummy.summary_review_saved.emitted == [()]


def test_auto_summarize_is_deferred_while_summary_review_is_pending():
    dummy = type("BridgeDummy", (), {})()
    dummy.memory_manager = _DummyMemoryManager()
    dummy.summarize_threshold = 1
    dummy.conversation_buffer = [("user", "hello", "2026-04-14 20:00")]
    dummy._pending_summary_review = {"summary": "검토 중"}
    dummy.scheduled = False
    dummy._auto_summarize = lambda: setattr(dummy, "scheduled", True)

    WebBridge._check_auto_summarize(dummy)

    assert dummy.scheduled is False


def test_auto_summarize_threshold_starts_origin_aware_review_worker():
    dummy = type("BridgeDummy", (), {})()
    dummy.memory_manager = _DummyMemoryManager()
    dummy.summarize_threshold = 2
    dummy.next_auto_summary_count = 2
    dummy.conversation_buffer = [
        ("user", "hello", "2026-04-14 20:00"),
        ("assistant", "hi", "2026-04-14 20:01"),
    ]
    dummy._pending_summary_review = None
    dummy._summary_review_worker = None
    dummy._summary_in_progress = False
    dummy.started = []
    dummy._start_summary_review_worker = lambda messages, **kwargs: dummy.started.append(
        (list(messages), kwargs)
    )

    WebBridge._check_auto_summarize(dummy)

    assert dummy.started == [
        (
            list(dummy.conversation_buffer),
            {
                "success_notice": "자동 요약을 확인해 주세요.",
                "origin": "auto",
                "completion_action": "continue",
            },
        )
    ]


def test_auto_cancel_postpones_next_review_by_one_threshold():
    dummy = type("BridgeDummy", (), {})()
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.summarize_threshold = 3
    dummy.next_auto_summary_count = 3
    dummy.conversation_buffer = [("user", str(index)) for index in range(4)]
    dummy._pending_summary_review = {
        **_build_pending_review(),
        "origin": "auto",
        "completion_action": "continue",
    }

    WebBridge.cancel_summary_review(dummy)

    assert dummy.next_auto_summary_count == 7


@pytest.mark.parametrize(
    ("buffer_size", "watermark", "expected"),
    [(2, 5, 5), (5, 5, 8)],
)
def test_manual_cancel_only_postpones_when_watermark_was_reached(
    buffer_size: int,
    watermark: int,
    expected: int,
):
    dummy = type("BridgeDummy", (), {})()
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.summarize_threshold = 3
    dummy.next_auto_summary_count = watermark
    dummy.conversation_buffer = [("user", str(index)) for index in range(buffer_size)]
    dummy._pending_summary_review = {
        **_build_pending_review(),
        "origin": "manual",
        "completion_action": "continue",
    }

    WebBridge.cancel_summary_review(dummy)

    assert dummy.next_auto_summary_count == expected


def test_runtime_threshold_change_counts_from_current_buffer():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [("user", "one"), ("assistant", "two")]
    dummy.summarize_threshold = 3
    dummy.next_auto_summary_count = 3

    WebBridge.set_summarize_threshold(dummy, 4)

    assert dummy.summarize_threshold == 4
    assert dummy.next_auto_summary_count == 6

    WebBridge.set_summarize_threshold(dummy, 0)
    assert dummy.next_auto_summary_count == 0


def test_clear_conversation_starts_clear_review_before_reset():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [
        ("user", "hello", "2026-04-14 20:00"),
        ("assistant", "hi", "2026-04-14 20:01"),
    ]
    dummy.memory_manager = _DummyMemoryManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.started = []
    dummy.completed = 0
    dummy._start_summary_review_worker = lambda messages, **kwargs: dummy.started.append(
        (list(messages), kwargs)
    )
    dummy._complete_conversation_clear = lambda: setattr(
        dummy,
        "completed",
        dummy.completed + 1,
    )

    WebBridge.clear_conversation(dummy)

    assert dummy.completed == 0
    assert dummy.conversation_buffer == [
        ("user", "hello", "2026-04-14 20:00"),
        ("assistant", "hi", "2026-04-14 20:01"),
    ]
    assert dummy.started == [
        (
            list(dummy.conversation_buffer),
            {
                "success_notice": "초기화 전에 요약을 확인해 주세요.",
                "origin": "clear",
                "completion_action": "clear",
            },
        )
    ]


@pytest.mark.parametrize(
    ("messages", "memory_manager", "llm_client"),
    [([], _DummyMemoryManager(), _ReviewLLMClient()),
     ([("user", "single")], _DummyMemoryManager(), _ReviewLLMClient()),
     ([("user", "one"), ("assistant", "two")], None, _ReviewLLMClient()),
     ([("user", "one"), ("assistant", "two")], _DummyMemoryManager(), None)],
)
def test_clear_conversation_without_reviewable_messages_completes_immediately(
    messages,
    memory_manager,
    llm_client,
):
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = list(messages)
    dummy.memory_manager = memory_manager
    dummy.llm_client = llm_client
    dummy.completed = 0
    dummy._complete_conversation_clear = lambda: setattr(
        dummy,
        "completed",
        dummy.completed + 1,
    )

    WebBridge.clear_conversation(dummy)

    assert dummy.completed == 1


@pytest.mark.parametrize(
    ("outcome", "expected_completed"),
    [("saved", 1), ("cancelled", 1), ("saved_unregistered", 1), ("failed", 0)],
)
def test_clear_summary_outcomes_complete_only_safe_transitions(
    outcome,
    expected_completed,
):
    dummy = type("BridgeDummy", (), {})()
    dummy.completed = 0
    dummy.summary_notice = _DummySignal()
    dummy._complete_conversation_clear = lambda: setattr(
        dummy,
        "completed",
        dummy.completed + 1,
    )

    WebBridge._handle_summary_review_completion(dummy, "clear", outcome)

    assert dummy.completed == expected_completed
    expected_errors = (
        [("요약은 저장했지만 생활 기록 기준점으로 등록하지 못했어요.", "error")]
        if outcome == "saved_unregistered"
        else []
    )
    assert dummy.summary_notice.emitted == expected_errors


def test_clear_summary_generation_failure_preserves_buffer():
    messages = [
        ("user", "one", "2026-04-14 20:00"),
        ("assistant", "two", "2026-04-14 20:01"),
    ]
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = list(messages)
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.completed = 0
    dummy._summary_review_request = {
        "origin": "clear",
        "completion_action": "clear",
        "messages": list(messages),
    }
    dummy._complete_conversation_clear = lambda: setattr(
        dummy,
        "completed",
        dummy.completed + 1,
    )

    WebBridge._on_summary_review_failed(dummy, "summary_review_error")

    assert dummy.completed == 0
    assert dummy.conversation_buffer == messages
    assert dummy.summary_review_finished.emitted == [("clear", "failed")]


def test_clear_summary_storage_failure_preserves_buffer():
    class _FailingMemoryManager:
        async def add_summary(self, **_kwargs):
            raise RuntimeError("synthetic memory save failure")

    messages = [
        ("user", "one", "2026-04-14 20:00"),
        ("assistant", "two", "2026-04-14 20:01"),
    ]
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = list(messages)
    dummy.memory_manager = _FailingMemoryManager()
    dummy.llm_client = _ReviewLLMClient()
    dummy.user_profile = None
    dummy.ene_profile = None
    dummy.summary_notice = _DummySignal()
    dummy.summary_review_finished = _DummySignal()
    dummy.life_session_tracker = _DummySummaryTracker(
        result=types.SimpleNamespace(summary_id="must-not-register")
    )
    dummy.summarize_threshold = 3
    dummy.next_auto_summary_count = 3
    dummy.completed = 0
    dummy._pending_summary_review = {
        **_build_pending_review(messages),
        "origin": "clear",
        "completion_action": "clear",
    }
    dummy._persist_reviewed_summary = (
        lambda summary, user_facts, ene_facts, memory_meta, topic_hints=None: WebBridge._persist_reviewed_summary(
            dummy,
            summary,
            user_facts,
            ene_facts,
            memory_meta,
            topic_hints,
        )
    )
    dummy._complete_conversation_clear = lambda: setattr(
        dummy,
        "completed",
        dummy.completed + 1,
    )

    WebBridge.approve_summary_review(
        dummy,
        json.dumps(
            {
                "summary": "synthetic summary",
                "user_facts": [],
                "ene_facts": [],
                "memory_meta": {},
                "topic_hints": [],
            }
        ),
    )

    assert dummy.completed == 0
    assert dummy.conversation_buffer == messages
    assert dummy._pending_summary_review["origin"] == "clear"
    assert dummy.life_session_tracker.calls == []
    assert dummy.summary_review_finished.emitted == [("clear", "failed")]


def test_complete_conversation_clear_resets_state_and_watermark():
    dummy = type("BridgeDummy", (), {})()
    dummy.conversation_buffer = [("user", "one"), ("assistant", "two")]
    dummy._summarized_recent_context = [("user", "older")]
    dummy._pending_summary_review = {"origin": "clear"}
    dummy._ene_thought_context_buffer = [{"conversation_index": 0}]
    dummy._loaded_topic_memory_context_buffer = [{"conversation_index": 0}]
    dummy._last_request_payload = {"message": "synthetic"}
    dummy._last_assistant_response = "synthetic"
    dummy._is_rerolling = True
    dummy.away_already_triggered_since_last_user_msg = True
    dummy.away_trigger_count_since_last_user_msg = 2
    dummy.last_away_trigger_at = "2026-04-14 20:00"
    dummy.summarize_threshold = 4
    dummy.next_auto_summary_count = 99
    dummy.reset_public_calls = 0
    dummy.attachment_clear_calls = 0
    dummy.away_cancel_calls = 0
    dummy.sync_calls = 0
    dummy.llm_client = _ReviewLLMClient()
    dummy._reset_companion_conversation = lambda: setattr(
        dummy,
        "reset_public_calls",
        dummy.reset_public_calls + 1,
    )
    dummy._get_attachment_session = lambda: types.SimpleNamespace(
        clear=lambda: setattr(
            dummy,
            "attachment_clear_calls",
            dummy.attachment_clear_calls + 1,
        )
    )
    dummy._sync_attachment_session_aliases = lambda: setattr(
        dummy,
        "sync_calls",
        dummy.sync_calls + 1,
    )
    dummy._cancel_away_pipeline = lambda: setattr(
        dummy,
        "away_cancel_calls",
        dummy.away_cancel_calls + 1,
    )

    WebBridge._complete_conversation_clear(dummy)

    assert dummy.conversation_buffer == []
    assert dummy._summarized_recent_context == []
    assert dummy._pending_summary_review is None
    assert dummy._ene_thought_context_buffer == []
    assert dummy._loaded_topic_memory_context_buffer == []
    assert dummy._last_request_payload is None
    assert dummy._last_assistant_response is None
    assert dummy._is_rerolling is False
    assert dummy.reset_public_calls == 1
    assert dummy.attachment_clear_calls == 1
    assert dummy.sync_calls == 1
    assert dummy.away_cancel_calls == 1
    assert dummy.llm_client.clear_context_calls == 1
    assert dummy.next_auto_summary_count == 4


def test_regenerate_auto_review_replaces_topics_from_the_original_turns_on_a_worker(summary_bridge, tmp_path):
    client = _TopicReviewLLMClient()
    summary_bridge.set_llm_client(client)
    summary_bridge.set_summarize_threshold(2)
    reviews = QSignalSpy(summary_bridge.summary_review_ready)
    notices = QSignalSpy(summary_bridge.summary_notice)
    finished = QSignalSpy(summary_bridge.summary_review_finished)

    _send_turn(summary_bridge)
    original = _review_payload(reviews)
    assert original["summary"] == "topic summary 1"
    assert [hint["keyword"] for hint in original["topic_hints"]] == ["Project Topic 1", "Project Dict 1"]
    messages = list(summary_bridge.conversation_buffer)
    # 첫 후보를 만든 작업자가 끝난 뒤 같은 검토에서 재생성을 요청한다.
    assert client.threads[0].wait(5000)
    _send_turn(summary_bridge, "가상 판의 색을 정합니다.", "청록색 칸을 표시했습니다.")

    summary_bridge.regenerate_summary_review()
    updated = _review_payload(reviews, 1)

    assert updated["summary"] == "topic summary 2"
    assert [hint["keyword"] for hint in updated["topic_hints"]] == ["Project Topic 2", "Project Dict 2"]
    assert client.calls == [messages, messages]
    assert all(thread != QThread.currentThread() for thread in client.threads)
    assert ["요약을 다시 만들었어요.", "info"] in list(notices)
    _assert_nothing_saved(tmp_path)
    summary_bridge.cancel_summary_review()
    assert list(finished) == [["auto", "cancelled"]]
    assert len(summary_bridge.conversation_buffer) == 4

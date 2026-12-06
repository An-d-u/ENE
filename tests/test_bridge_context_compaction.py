import asyncio
from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime
import json
import sys
import types
from unittest.mock import AsyncMock, Mock

from PyQt6.QtTest import QSignalSpy
import pytest

from src.ai.calendar_manager import CalendarManager
from src.ai.ene_profile import EneProfile
from src.ai.http_llm_clients import OpenAICompatibleClient
from src.ai.llm_client import (
    GeminiClient,
    _format_context_full_date,
    _format_context_month_day,
    _format_context_month_day_time,
)
from src.ai.memory import MemoryActivationResult, MemoryManager
from src.ai.memory_context_builder import build_memory_context
from src.ai.memory_types import MemoryChunk, create_memory_entry
from src.ai.promise_reminder_manager import PromiseReminderManager
from src.ai.response_protocol import LLMRequestKind, ResponseMode
from src.ai.search_tool import SearchResponse, SearchResult
from src.ai.tool_calling import clear_web_search_cache
from src.ai.user_profile import ProfileFact, UserProfile


def test_memory_context_date_formatters_use_prompt_language_without_locale_sensitive_strftime():
    class LocaleSensitiveDate:
        year = 2026
        month = 5
        day = 22
        hour = 20
        minute = 30

        def strftime(self, format_text: str) -> str:
            for index, char in enumerate(format_text):
                if ord(char) > 127:
                    raise UnicodeEncodeError("locale", format_text, index, index + 1, "encoding error")
            return "unused"

    value = LocaleSensitiveDate()

    assert _format_context_full_date(value, "ko") == "2026년 05월 22일"
    assert _format_context_month_day(value, "ko") == "05월 22일"
    assert _format_context_month_day_time(value, "ko") == "05월 22일 20:30"
    assert _format_context_full_date(value, "en") == "May 22, 2026"
    assert _format_context_month_day(value, "en") == "May 22"
    assert _format_context_month_day_time(value, "en") == "May 22, 20:30"
    assert _format_context_full_date(value, "ja") == "2026年05月22日"
    assert _format_context_month_day(value, "ja") == "05月22日"
    assert _format_context_month_day_time(value, "ja") == "05月22日 20:30"


@pytest.fixture
def memory_client(gemini_harness, monkeypatch, tmp_path):
    # 세션 생성과 재설정에서 장치의 프롬프트·감정 가이드 파일을 열지 않는다.
    monkeypatch.setattr("src.ai.llm_client.build_runtime_system_prompt", lambda **_: "가상 격자 실험")
    monkeypatch.setattr("src.ai.llm_client.get_runtime_emotions", lambda **_: ["normal"])
    client = gemini_harness.client([])
    client.memory_manager = MemoryManager(tmp_path / "memory.json")
    return client


@pytest.fixture
def memory_bridge(offline_chat_bridge, memory_client, tmp_path):
    bridge = offline_chat_bridge
    client = memory_client
    client.summarize_conversation = AsyncMock(return_value=(
        "가상 격자의 조립 후보",
        [],
        ["[speaking_style] 도형의 이름을 먼저 말한다."],
        {"memory_type": "task", "importance_reason": "repeated_topic",
         "confidence": 0.81, "entity_names": ["가상 격자"]},
    ))
    bridge.set_llm_client(client)
    bridge.set_memory_manager(
        client.memory_manager, client,
        ene_profile=EneProfile(tmp_path / "ene_profile.json"),
    )
    return bridge


def _send_turn(bridge, question, answer):
    bridge.send_to_ai(question)
    assert bridge.worker.isRunning()
    bridge.worker.reply(answer)


def _review_payload(reviews, index=0):
    if len(reviews) <= index:
        assert reviews.wait(5000), "요약 검토 화면을 여는 신호가 도착해야 한다"
    return json.loads(reviews[index][0])


def _history_texts(client):
    return [item["parts"][0]["text"].split("\n", 1)[1] for item in client.get_conversation_history()]


def test_auto_summary_approval_saves_reviewed_turns_and_preserves_new_messages(memory_bridge, tmp_path):
    bridge = memory_bridge
    bridge.set_summarize_threshold(14)
    reviews = QSignalSpy(bridge.summary_review_ready)
    finished = QSignalSpy(bridge.summary_review_finished)
    saved = QSignalSpy(bridge.summary_review_saved)

    reviewed = []
    for color in ("청록", "남색", "금색", "보라", "은색", "갈색", "노랑"):
        pair = (f"가상 격자에 {color} 조각을 놓습니다.", f"{color} 조각을 표시했습니다.")
        _send_turn(bridge, *pair)
        reviewed.extend(pair)

    payload = _review_payload(reviews)
    assert payload["summary"] == "가상 격자의 조립 후보"
    assert _history_texts(bridge.llm_client) == reviewed
    assert MemoryManager(tmp_path / "memory.json").memories == []
    assert EneProfile(tmp_path / "ene_profile.json").facts == []

    later = ["가상 격자를 한 칸 넓힙니다.", "빈 칸을 추가했습니다."]
    _send_turn(bridge, *later)
    payload["summary"] = "일곱 조각의 색을 확인한 승인 기록"
    bridge.approve_summary_review(json.dumps(payload, ensure_ascii=False))

    assert list(finished) == [["auto", "saved"]]
    assert len(saved) == 1
    entry, = MemoryManager(tmp_path / "memory.json").memories
    assert entry.summary == payload["summary"]
    assert (entry.is_important, entry.tags, entry.source) == (False, [], "chat")
    assert (entry.memory_type, entry.importance_reason, entry.confidence, entry.entity_names) == (
        "task", "repeated_topic", 0.81, ["가상 격자"],
    )
    messages = entry.original_messages
    assert entry.conversation_id and all(m.conversation_id == entry.conversation_id for m in messages)
    assert [(m.turn_index, m.role, m.text) for m in messages] == [
        (i, "user" if i % 2 == 0 else "assistant", text) for i, text in enumerate(reviewed)
    ]
    assert [m.timestamp for m in messages] == [
        turn[2] for turn in bridge.llm_client.summarize_conversation.await_args.args[0]
    ]
    fact, = EneProfile(tmp_path / "ene_profile.json").facts
    assert (fact.category, fact.content, fact.origin, fact.auto_update, fact.confidence) == (
        "speaking_style", "도형의 이름을 먼저 말한다.", "auto", True, None,
    )
    assert fact.source == f"대화 요약 ({messages[-1].timestamp})"
    assert _history_texts(bridge.llm_client) == reviewed[-12:] + later

    bridge.summarize_now()
    next_payload = _review_payload(reviews, 1)
    assert [text for _, text, _ in bridge.llm_client.summarize_conversation.await_args.args[0]] == later
    bridge.approve_summary_review(json.dumps(next_payload, ensure_ascii=False))
    assert bridge.conversation_buffer == []
    assert _history_texts(bridge.llm_client) == (reviewed + later)[-12:]


@pytest.mark.parametrize(("retained_turns", "expected_start"), [(3, 8), (8, 0), ("오류", 2)])
def test_summary_history_keeps_complete_turns_when_review_ends_with_user(memory_bridge, retained_turns, expected_start):
    bridge = memory_bridge
    bridge.settings["summary_recent_context_turns"] = retained_turns
    bridge.settings["memory_search_recent_turns"] = 0
    reviewed = [
        (role, f"가상 타일 {index}", f"2080-01-01 10:{index:02d}")
        for index, role in enumerate(["user", "assistant"] * 7 + ["user"])
    ]
    later = [("assistant", "마지막 타일을 표시했습니다.", "2080-01-01 10:15")]
    bridge.conversation_buffer = reviewed + later

    bridge._complete_summary_context(reviewed)

    assert bridge._summarized_recent_context == reviewed[expected_start:]
    assert bridge.conversation_buffer == later
    history = bridge.llm_client.get_conversation_history()
    assert [(item["role"], item["parts"][0]["text"]) for item in history] == [
        ("user" if role == "user" else "model", f"[Message Time: {time}]\n{text}")
        for role, text, time in reviewed[expected_start:] + later
    ]


def test_cancelled_auto_summary_waits_another_threshold_and_keeps_all_turns(memory_bridge):
    bridge = memory_bridge
    bridge.set_summarize_threshold(4)
    reviews = QSignalSpy(bridge.summary_review_ready)
    finished = QSignalSpy(bridge.summary_review_finished)
    turns = []
    for index in range(4):
        pair = (f"가상 판의 {index}번 칸을 칠합니다.", f"{index}번 칸을 표시했습니다.")
        _send_turn(bridge, *pair)
        turns.extend(pair)
        if index == 1:
            _review_payload(reviews)
            bridge.cancel_summary_review()
            assert list(finished) == [["auto", "cancelled"]]
            assert bridge.memory_manager.get_recent() == []
            assert _history_texts(bridge.llm_client) == turns

    _review_payload(reviews, 1)
    assert [text for _, text, _ in bridge.llm_client.summarize_conversation.await_args.args[0]] == turns
    bridge.cancel_summary_review()
    assert list(finished) == [["auto", "cancelled"], ["auto", "cancelled"]]


def test_zero_threshold_allows_only_manual_review(memory_bridge):
    bridge = memory_bridge
    bridge.set_summarize_threshold(0)
    reviews = QSignalSpy(bridge.summary_review_ready)
    finished = QSignalSpy(bridge.summary_review_finished)
    for index in range(6):
        _send_turn(bridge, f"가상 원판 {index}을 굴립니다.", f"원판 {index}이 도착했습니다.")

    bridge.summarize_now()
    _review_payload(reviews)
    bridge.cancel_summary_review()

    assert list(finished) == [["manual", "cancelled"]]
    bridge.llm_client.summarize_conversation.assert_awaited_once()
    assert len(bridge.llm_client.summarize_conversation.await_args.args[0]) == 12
    assert bridge.memory_manager.get_recent() == []


def test_build_memory_context_includes_ene_profile_blocks(memory_client, tmp_path):
    profile = EneProfile(tmp_path / "ene_profile.json")
    profile.core_profile["identity"] = ["가상 격자의 안내자다."]
    profile.add_fact("도형의 이름을 먼저 말한다.", category="speaking_style")
    memory_client.ene_profile = profile

    context = asyncio.run(build_memory_context(memory_client, "안내자의 말투를 확인합니다."))

    assert "[에네 기본 설정]" in context
    assert "가상 격자의 안내자다." in context
    assert "[에네에 대한 누적 정보]" in context
    assert "[speaking_style] 도형의 이름을 먼저 말한다." in context


class _SnapshotMoodManager:
    def __init__(self, snapshot):
        self.snapshot = deepcopy(snapshot)
        self.peek_snapshot_calls = 0
        self.get_snapshot_calls = 0
        self.legacy_context_calls = 0

    def peek_snapshot(self):
        self.peek_snapshot_calls += 1
        return deepcopy(self.snapshot)

    def get_snapshot(self):
        self.get_snapshot_calls += 1
        return deepcopy(self.snapshot)

    def build_context_block(self, language=None):
        self.legacy_context_calls += 1
        return "event_id=synthetic-private-id timestamp=2099-01-01T00:00:00+00:00 severity=0.9"


class _HostileMoodMapping(Mapping):
    def __init__(self, message):
        self.message = message

    def __getitem__(self, key):
        raise RuntimeError(self.message)

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def get(self, key, default=None):
        raise RuntimeError(self.message)


def test_build_memory_context_uses_minimal_mood_direction_without_persistent_details(memory_client):
    snapshot = {
        "background": {"valence": -0.45, "activity": -0.4, "tension": 0.55},
        "relationship": {"affection": -0.15, "trust": -0.5},
        "primary_emotion": "sadness",
        "secondary_emotion": None,
        "ruptures": [
            {
                "category": "broken_commitment",
                "repair_stage": "open",
                "severity": 0.9,
                "heat": 0.8,
                "updated_at_utc": "2099-01-01T00:00:00+00:00",
                "raw": "private rupture detail",
            }
        ],
        "recent_event_ids": ["synthetic-private-id"],
        "updated_at": "2099-01-01T00:00:00+00:00",
    }
    mood_manager = _SnapshotMoodManager(snapshot)
    memory_client.mood_manager = mood_manager

    context = asyncio.run(build_memory_context(memory_client, "중립적인 합성 질문"))

    assert "배경 분위기: 가라앉고 긴장된 분위기입니다." in context
    assert "주 감정: sadness" in context
    assert "보조 감정" not in context
    assert "관계 방향: 신뢰가 낮아 친밀함을 전제하지 않습니다." in context
    assert "broken_commitment: 약속은 말보다 후속 행동으로 확인합니다." in context
    assert "허용 stance: boundary, brief, cooperative, decline, distance, limited" in context
    assert "안전 안내, 중지와 취소, 권한 철회, 위험 작업 확인은 기분보다 항상 우선합니다." in context
    for private_value in (
        "synthetic-private-id",
        "2099-01-01T00:00:00+00:00",
        "private rupture detail",
        "severity",
        "0.9",
    ):
        assert private_value not in context
    assert mood_manager.peek_snapshot_calls == 1
    assert mood_manager.get_snapshot_calls == 0
    assert mood_manager.legacy_context_calls == 0
    assert mood_manager.snapshot == snapshot


def test_build_memory_context_handles_malformed_mood_snapshot_with_minimal_fallback(memory_client):
    mood_manager = _SnapshotMoodManager({"background": "invalid", "secondary_emotion": None})
    memory_client.mood_manager = mood_manager

    context = asyncio.run(build_memory_context(memory_client, "합성 질문"))

    assert "배경 분위기: 차분하고 중립적인 분위기입니다." in context
    assert "주 감정" not in context
    assert "보조 감정" not in context
    assert "관계 방향: 균형 잡힌 거리를 유지합니다." in context
    assert "허용 stance: brief, cooperative, proactive" in context
    assert "안전 안내, 중지와 취소, 권한 철회, 위험 작업 확인은 기분보다 항상 우선합니다." in context


def test_build_memory_context_treats_v3_activity_as_policy_energy_alias(memory_client):
    mood_manager = _SnapshotMoodManager(
        {
            "background": {"valence": 0.0, "activity": -0.5, "tension": 0.0},
            "relationship": {"affection": 0.0, "trust": 0.0},
            "ruptures": [],
            "primary_emotion": None,
            "secondary_emotion": None,
        }
    )
    memory_client.mood_manager = mood_manager

    context = asyncio.run(build_memory_context(memory_client, "합성 질문"))

    assert "허용 stance: brief, cooperative, decline, limited" in context


def test_build_memory_context_includes_mood_direction_without_memory_manager(memory_client):
    mood_manager = _SnapshotMoodManager(
        {
            "background": {"valence": 0.3, "activity": 0.4, "tension": 0.0},
            "relationship": {"affection": 0.0, "trust": 0.0},
            "ruptures": [],
            "primary_emotion": "joy",
            "secondary_emotion": None,
        }
    )
    memory_client.memory_manager = None
    memory_client.mood_manager = mood_manager

    context = asyncio.run(build_memory_context(memory_client, "합성 질문"))

    assert "[ENE 기분 방향]" in context
    assert "배경 분위기: 밝고 활기 있는 분위기입니다." in context
    assert "주 감정: joy" in context


def test_build_memory_context_skips_mood_snapshot_when_mood_system_is_disabled(memory_client):
    mood_manager = _SnapshotMoodManager(
        {
            "background": {"valence": 0.3, "activity": 0.4, "tension": 0.0},
            "relationship": {"affection": 0.0, "trust": 0.0},
            "ruptures": [],
            "primary_emotion": "joy",
            "secondary_emotion": None,
        }
    )
    memory_client.memory_manager = None
    memory_client.mood_manager = mood_manager
    memory_client.settings["enable_mood_system"] = "false"

    context = asyncio.run(build_memory_context(memory_client, "합성 질문"))

    assert "[ENE 기분 방향]" not in context
    assert mood_manager.peek_snapshot_calls == 0
    assert mood_manager.get_snapshot_calls == 0


@pytest.mark.parametrize(
    "snapshot, exception, detail",
    [
        (_HostileMoodMapping("가상의 최상위 비공개 표식"), "RuntimeError", "가상의 최상위 비공개 표식"),
        ({"background": _HostileMoodMapping("가상의 내부 비공개 표식")}, "RuntimeError", "가상의 내부 비공개 표식"),
        ({"background": {"valence": 10**10000}}, "OverflowError", ""),
    ],
    ids=["top-mapping", "nested-mapping", "huge-integer"],
)
def test_invalid_mood_snapshot_omits_context_and_logs_only_the_exception(memory_client, capsys, snapshot, exception, detail):
    memory_client.memory_manager = None
    memory_client.mood_manager = _SnapshotMoodManager(snapshot)

    assert asyncio.run(build_memory_context(memory_client, "가상 격자를 확인합니다.")) == ""
    captured = capsys.readouterr()
    assert f"exception_class={exception}" in captured.out
    if detail:
        assert detail not in captured.out + captured.err


class _DummyGoalManager:
    def build_context_block(self, language=None):
        return "[ENE 현재 목표]\n- id: goal_20260522_001\n- title: 출시 준비"


class _DummyKnowledgeMapManager:
    def __init__(self, block="[Topic Memory]\n- Project Alpha / status: Synthetic planning note.", error=None):
        self.block = block
        self.error = error
        self.calls = []

    async def async_build_context_block(self, query, top_k=2, language="ko"):
        self.calls.append(
            {
                "query": query,
                "top_k": top_k,
                "language": language,
            }
        )
        if self.error:
            raise self.error
        return self.block


def test_send_message_with_memory_adds_goal_context_to_enhanced_prompt(memory_client):
    memory_client.goal_manager = _DummyGoalManager()
    memory_client.send_message = Mock()

    asyncio.run(memory_client.send_message_with_memory("가상 도형의 진행 상황을 봅니다."))

    prompt = memory_client.send_message.call_args.args[0]
    assert "[ENE 현재 목표]" in prompt
    assert "goal_20260522_001" in prompt


def test_gemini_send_message_with_memory_injects_manual_search_context(monkeypatch):
    class FakeTavilyProvider:
        provider_name = "tavily"

        def __init__(self, api_key, timeout_sec=12):
            self.api_key = api_key
            self.timeout_sec = timeout_sec

        def search(self, query):
            return SearchResponse(
                query=query.query,
                provider=self.provider_name,
                results=[
                    SearchResult(
                        title="Neutral Topic Result",
                        url="https://example.com/neutral-topic",
                        snippet="Synthetic neutral search result.",
                    )
                ],
            )

    class SearchSettings:
        def get(self, key, default=None):
            values = {
                "web_search_enabled": True,
                "web_search_auto_enabled": False,
                "web_search_provider": "tavily",
                "web_search_max_results": 2,
                "web_search_timeout_sec": 5,
                "web_search_api_keys": {"tavily": "synthetic-key"},
            }
            return values.get(key, default)

    captured = {}
    dummy = type("ClientDummy", (), {})()
    dummy.settings = SearchSettings()

    async def _build_memory_context(query, recent_context="", head_pat_count_before_message=None):
        return "Synthetic memory context."

    def _send_message(enhanced_prompt, **_kwargs):
        captured["enhanced_prompt"] = enhanced_prompt
        return "Synthetic response.", "normal", None, [], {}, [], "", {}, [], ""

    clear_web_search_cache()
    monkeypatch.setattr("src.ai.tool_calling.TavilySearchProvider", FakeTavilyProvider)
    dummy._build_memory_context = _build_memory_context
    dummy.send_message = _send_message

    asyncio.run(
        GeminiClient.send_message_with_memory(
            dummy,
            "Original final prompt.",
            latest_user_message="/search neutral topic",
        )
    )

    enhanced_prompt = captured["enhanced_prompt"]
    assert enhanced_prompt.startswith("Synthetic memory context.\n\n[WEB_SEARCH_STATUS]")
    assert "Performed: yes" in enhanced_prompt
    assert "[WEB_SEARCH_RESULTS]" in enhanced_prompt
    assert "Query: neutral topic" in enhanced_prompt
    assert "Synthetic neutral search result." in enhanced_prompt
    assert enhanced_prompt.endswith("Original final prompt.")


def test_gemini_send_message_with_memory_auto_search_uses_one_shot_decision(monkeypatch):
    class FakeTavilyProvider:
        provider_name = "tavily"
        queries = []

        def __init__(self, api_key, timeout_sec=12):
            self.api_key = api_key
            self.timeout_sec = timeout_sec

        def search(self, query):
            self.__class__.queries.append(query)
            return SearchResponse(
                query=query.query,
                provider=self.provider_name,
                results=[
                    SearchResult(
                        title="Neutral Topic Result",
                        url="https://example.com/neutral-topic",
                        snippet="Synthetic neutral search result.",
                    )
                ],
            )

    class SearchSettings:
        def get(self, key, default=None):
            values = {
                "web_search_enabled": True,
                "web_search_auto_enabled": True,
                "web_search_provider": "tavily",
                "web_search_max_results": 2,
                "web_search_timeout_sec": 5,
                "web_search_api_keys": {"tavily": "synthetic-key"},
            }
            return values.get(key, default)

    captured = {}
    decision_calls = []
    visible_history = []
    dummy = type("ClientDummy", (), {})()
    dummy.settings = SearchSettings()

    async def _build_memory_context(query, recent_context="", head_pat_count_before_message=None):
        return "Synthetic memory context."

    def _generate_one_shot_text(prompt, *, request_kind, include_sub_prompt=True, decision_system_prompt):
        decision_calls.append({
            "prompt": prompt,
            "request_kind": request_kind,
            "include_sub_prompt": include_sub_prompt,
        })
        return '{"should_search": true, "query": "neutral release schedule", "reason": "current info"}'

    def _send_message(enhanced_prompt, **_kwargs):
        captured["enhanced_prompt"] = enhanced_prompt
        visible_history.append({"role": "user", "parts": [{"text": enhanced_prompt}]})
        visible_history.append({"role": "model", "parts": [{"text": "Synthetic response."}]})
        return "Synthetic response.", "normal", None, [], {}, [], "", {}, [], ""

    clear_web_search_cache()
    monkeypatch.setattr("src.ai.tool_calling.TavilySearchProvider", FakeTavilyProvider)
    FakeTavilyProvider.queries = []
    dummy._build_memory_context = _build_memory_context
    dummy._generate_one_shot_text = _generate_one_shot_text
    dummy.send_message = _send_message
    dummy.get_conversation_history = lambda: list(visible_history)

    asyncio.run(
        GeminiClient.send_message_with_memory(
            dummy,
            "Original final prompt.",
            latest_user_message="What is the latest neutral release schedule?",
        )
    )

    enhanced_prompt = captured["enhanced_prompt"]
    assert len(decision_calls) == 1
    assert decision_calls[0]["include_sub_prompt"] is False
    assert decision_calls[0]["request_kind"] is LLMRequestKind.DECISION
    assert FakeTavilyProvider.queries[0].query == "neutral release schedule"
    assert "[WEB_SEARCH_RESULTS]" in enhanced_prompt
    assert "Synthetic neutral search result." in enhanced_prompt
    assert enhanced_prompt.endswith("Original final prompt.")
    assert len(dummy.get_conversation_history()) == 2


def test_gemini_send_message_with_memory_auto_no_search_marks_status_and_still_uses_decision_once():
    captured = {}
    decision_calls = []
    visible_history = []
    dummy = type("ClientDummy", (), {})()

    class SearchSettings:
        def get(self, key, default=None):
            values = {
                "web_search_enabled": True,
                "web_search_auto_enabled": True,
                "web_search_provider": "tavily",
                "web_search_api_keys": {"tavily": "synthetic-key"},
            }
            return values.get(key, default)

    async def _build_memory_context(query, recent_context="", head_pat_count_before_message=None):
        return ""

    def _generate_one_shot_text(prompt, *, request_kind, include_sub_prompt=True, decision_system_prompt):
        decision_calls.append({
            "prompt": prompt,
            "request_kind": request_kind,
            "include_sub_prompt": include_sub_prompt,
        })
        return '{"should_search": false, "query": "", "reason": "conversation context is enough"}'

    def _send_message(enhanced_prompt, **_kwargs):
        captured["enhanced_prompt"] = enhanced_prompt
        visible_history.append({"role": "user", "parts": [{"text": enhanced_prompt}]})
        visible_history.append({"role": "model", "parts": [{"text": "Synthetic response."}]})
        return "Synthetic response.", "normal", None, [], {}, [], "", {}, [], ""

    dummy.settings = SearchSettings()
    dummy._build_memory_context = _build_memory_context
    dummy._generate_one_shot_text = _generate_one_shot_text
    dummy.send_message = _send_message
    dummy.get_conversation_history = lambda: list(visible_history)

    asyncio.run(
        GeminiClient.send_message_with_memory(
            dummy,
            "Original final prompt.",
            latest_user_message="Help me outline a neutral short story.",
        )
    )

    enhanced_prompt = captured["enhanced_prompt"]
    assert len(decision_calls) == 1
    assert decision_calls[0]["include_sub_prompt"] is False
    assert decision_calls[0]["request_kind"] is LLMRequestKind.DECISION
    assert "[WEB_SEARCH_STATUS]" in enhanced_prompt
    assert "Performed: no" in enhanced_prompt
    assert "Reason: auto_decision_no_search" in enhanced_prompt
    assert "Decision: conversation context is enough" in enhanced_prompt
    assert "[WEB_SEARCH_RESULTS]" not in enhanced_prompt
    assert enhanced_prompt.endswith("Original final prompt.")
    assert len(dummy.get_conversation_history()) == 2


def test_gemini_chat_config_uses_final_reply_with_legacy_mode(monkeypatch):
    captured = {}
    dummy = types.SimpleNamespace(
        model_name="gemini-synthetic",
        generation_params={"temperature": 0.5, "top_p": 0.8, "max_tokens": 512},
        _runtime_prompt_settings_source=lambda: {},
    )

    def fake_build_runtime_system_prompt(**kwargs):
        captured.update(kwargs)
        return "Synthetic system prompt."

    monkeypatch.setattr(
        "src.ai.llm_client.build_runtime_system_prompt",
        fake_build_runtime_system_prompt,
    )

    config = GeminiClient._build_chat_config(
        dummy,
        include_sub_prompt=True,
        request_kind=LLMRequestKind.FINAL_REPLY,
    )

    assert config["system_instruction"] == "Synthetic system prompt."
    assert captured["request_kind"] is LLMRequestKind.FINAL_REPLY
    assert captured["response_mode"] is ResponseMode.LEGACY_TAGS


def test_gemini_decision_one_shot_uses_models_and_keeps_chat_history(monkeypatch):
    captured_prompt = {}
    model_calls = []
    initial_history = [
        {"role": "user", "parts": [{"text": "Synthetic prior question."}]},
        {"role": "model", "parts": [{"text": "Synthetic prior answer."}]},
    ]

    class FakeModels:
        def generate_content(self, **kwargs):
            model_calls.append(kwargs)
            return types.SimpleNamespace(text='{"decision": "continue"}')

    class FakeChat:
        def __init__(self):
            self.history = deepcopy(initial_history)

        def send_message(self, _message):
            raise AssertionError("일회성 생성은 chat.send_message를 사용하면 안 됩니다.")

    dummy = GeminiClient.__new__(GeminiClient)
    dummy.client = types.SimpleNamespace(models=FakeModels())
    dummy.chat = FakeChat()
    dummy.model_name = "synthetic-model"
    dummy.generation_params = {"temperature": 0.4, "top_p": 0.7, "max_tokens": 256}
    dummy._runtime_prompt_settings_source = lambda: {}

    def fake_build_runtime_system_prompt(**kwargs):
        captured_prompt.update(kwargs)
        return "Synthetic decision system prompt."

    monkeypatch.setattr(
        "src.ai.llm_client.build_runtime_system_prompt",
        fake_build_runtime_system_prompt,
    )
    history_before = deepcopy(dummy.chat.history)

    response_text = GeminiClient._generate_one_shot_text(
        dummy,
        "Synthetic decision input.",
        request_kind=LLMRequestKind.DECISION,
        include_sub_prompt=False,
    )

    assert response_text == '{"decision": "continue"}'
    assert captured_prompt["request_kind"] is LLMRequestKind.DECISION
    assert captured_prompt["include_sub_prompt"] is False
    assert captured_prompt["response_mode"] is ResponseMode.LEGACY_TAGS
    assert len(model_calls) == 1
    assert model_calls[0]["model"] == "synthetic-model"
    assert model_calls[0]["contents"] == "Synthetic decision input."
    assert all(
        key not in model_calls[0]["config"]
        for key in (
            "response_schema",
            "response_json_schema",
            "response_mime_type",
            "tools",
            "tool_config",
        )
    )
    assert dummy.chat.history == history_before


def test_gemini_chat_session_uses_final_reply_request_kind():
    captured = {}
    history = [{"role": "user", "parts": [{"text": "Synthetic prior turn."}]}]

    class FakeChats:
        def create(self, **kwargs):
            captured["create"] = kwargs
            return "synthetic-chat"

    dummy = types.SimpleNamespace(
        model_name="synthetic-model",
        client=types.SimpleNamespace(chats=FakeChats()),
    )

    def fake_build_chat_config(*, include_sub_prompt=True, request_kind):
        captured["config"] = (request_kind, include_sub_prompt)
        return {"system_instruction": "Synthetic system prompt."}

    dummy._build_chat_config = fake_build_chat_config

    assert GeminiClient._create_chat_session(dummy, history=history) == "synthetic-chat"
    assert captured["config"] == (LLMRequestKind.FINAL_REPLY, True)
    assert captured["create"]["history"] == history


def test_gemini_markdown_diary_and_note_requests_use_explicit_kinds():
    calls = []
    dummy = types.SimpleNamespace()

    async def fake_memory_context(_message):
        return "Synthetic memory context."

    def fake_one_shot(_prompt, *, request_kind, include_sub_prompt=True):
        calls.append((request_kind, include_sub_prompt))
        return "Synthetic one-shot response."

    dummy._build_memory_context = fake_memory_context
    dummy._generate_one_shot_text = fake_one_shot
    dummy._parse_response = lambda _response: (
        "Synthetic reply.", "normal", None, [], {}, [], "", {}, [], ""
    )
    dummy._prompt_language = lambda: "ko"

    asyncio.run(GeminiClient.generate_markdown_document(dummy, "Synthetic document request."))
    asyncio.run(GeminiClient.generate_diary_completion_reply(dummy, "Synthetic diary completion."))
    asyncio.run(GeminiClient.generate_note_command_plan(dummy, "Synthetic note plan."))
    asyncio.run(GeminiClient.generate_note_execution_report(dummy, "Synthetic note completion."))

    assert calls == [
        (LLMRequestKind.MARKDOWN, False),
        (LLMRequestKind.PLAIN_TEXT, True),
        (LLMRequestKind.DECISION, False),
        (LLMRequestKind.PLAIN_TEXT, True),
    ]


def test_gemini_send_message_keeps_context_block_out_of_native_history():
    class FakeResponse:
        text = "Synthetic response."

    class FakeChat:
        def __init__(self):
            self.history = []

        def send_message(self, message):
            self.history.append({"role": "user", "parts": [{"text": message}]})
            self.history.append({"role": "model", "parts": [{"text": "Synthetic response."}]})
            return FakeResponse()

    dummy = type("ClientDummy", (), {})()
    dummy.chat = FakeChat()
    dummy._refresh_chat_session_for_runtime_prompt_if_needed = lambda: None
    dummy._log_turn_token_usage = lambda response, label="": None
    dummy._extract_response_text_or_empty = lambda response, label="": response.text
    dummy._parse_response = lambda response_text: (
        "Synthetic response.",
        "normal",
        None,
        [],
        {},
        [],
        "",
        {},
        [],
        "",
    )

    GeminiClient.send_message(
        dummy,
        "[WEB_SEARCH_STATUS]\nPerformed: no\n[/WEB_SEARCH_STATUS]\n\nOriginal final prompt.",
        history_user_content="Original final prompt.",
    )

    assert dummy.chat.history[0]["parts"][0]["text"] == "Original final prompt."


def test_gemini_send_message_rewrites_native_history_before_empty_fallback():
    class FakeResponse:
        text = ""
        prompt_feedback = "blocked-for-test"
        candidates = []
        usage_metadata = None

    class FakeChat:
        def __init__(self):
            self.history = []

        def send_message(self, message):
            self.history.append({"role": "user", "parts": [{"text": message}]})
            return FakeResponse()

    dummy = type("ClientDummy", (), {})()
    dummy.chat = FakeChat()
    dummy.settings = {"enable_ene_thoughts": False}
    dummy._last_token_usage = {}
    dummy._refresh_chat_session_for_runtime_prompt_if_needed = lambda: None
    dummy._log_turn_token_usage = lambda response, label="": None
    dummy._extract_response_text_or_empty = lambda response, label="": ""
    dummy._empty_text_fallback_response = lambda: ("음... 무슨 일이 있었나봐요.", "confused", None, [], {}, [], "", {}, [], "")

    GeminiClient.send_message(
        dummy,
        "[WEB_SEARCH_STATUS]\nPerformed: no\n[/WEB_SEARCH_STATUS]\n\nOriginal final prompt.",
        history_user_content="Original final prompt.",
    )

    assert dummy.chat.history[0]["parts"][0]["text"] == "Original final prompt."


def test_gemini_history_rewrite_ignores_non_text_parts_with_text_attribute():
    class FakePart:
        def __init__(self, text=None, inline_data=None):
            self.text = text
            self.inline_data = inline_data

    dummy = type("ClientDummy", (), {})()
    image_part = FakePart(text=None, inline_data={"data": "QUJD"})
    enhanced_text_part = FakePart(text="[WEB_SEARCH_STATUS]\nPerformed: no\n[/WEB_SEARCH_STATUS]\n\nOriginal final prompt.")
    dummy.chat = type(
        "FakeChat",
        (),
        {"history": [{"role": "user", "parts": [enhanced_text_part, image_part]}]},
    )()

    GeminiClient._replace_latest_user_history_text(dummy, "Original final prompt.")

    assert enhanced_text_part.text == "Original final prompt."
    assert image_part.text is None
    assert image_part.inline_data == {"data": "QUJD"}


def test_gemini_send_message_logs_are_content_free(capsys):
    user_text = "Synthetic Gemini private prompt sentinel"
    raw_response_text = "Synthetic Gemini private response sentinel"
    tts_text = "Synthetic Gemini private TTS sentinel"

    class FakeResponse:
        text = raw_response_text

    class FakeChat:
        def send_message(self, message):
            assert message == user_text
            return FakeResponse()

    dummy = type("ClientDummy", (), {})()
    dummy.chat = FakeChat()
    dummy._refresh_chat_session_for_runtime_prompt_if_needed = lambda: None
    dummy._log_turn_token_usage = lambda response, label="": None
    dummy._extract_response_text_or_empty = lambda response, label="": response.text
    dummy._parse_response = lambda response_text: (
        "Visible synthetic reply.",
        "normal",
        tts_text,
        [],
        {},
        [],
        "",
        {},
        [],
        "",
    )

    GeminiClient.send_message(dummy, user_text)

    captured = capsys.readouterr().out
    assert user_text not in captured
    assert raw_response_text not in captured
    assert tts_text not in captured
    assert "category=final_response" in captured


@pytest.mark.parametrize("has_memory, limit", [(False, 1), (True, 2)], ids=["topic-only", "with-summaries"])
def test_topic_and_goal_context_reach_the_model_with_or_without_saved_memories(memory_client, has_memory, limit):
    if not has_memory:
        memory_client.memory_manager = None
    topics = _DummyKnowledgeMapManager()
    memory_client.goal_manager = _DummyGoalManager()
    memory_client.knowledge_map_manager = topics
    memory_client.settings["max_topic_memory_context"] = limit

    query = "가상 격자의 상태를 알려주세요."
    context = asyncio.run(build_memory_context(memory_client, query))

    assert context.count("[Topic Memory]") == 1
    assert "Synthetic planning note." in context
    assert "[ENE 현재 목표]" in context
    assert context.index("goal_20260522_001") < context.index("[Topic Memory]")
    assert topics.calls == [{"query": query, "top_k": limit, "language": "ko"}]


@pytest.mark.parametrize("limit, query", [(0, "가상 격자"), (2, "  ")], ids=["disabled", "blank-query"])
def test_skipped_topic_lookup_cannot_leak_a_previous_result_into_the_summary(memory_bridge, limit, query):
    bridge = memory_bridge
    topics = _DummyKnowledgeMapManager()
    client = bridge.llm_client
    client.goal_manager = _DummyGoalManager()
    bridge.set_memory_manager(bridge.memory_manager, client, knowledge_map_manager=topics)
    reviews = QSignalSpy(bridge.summary_review_ready)
    bridge.send_to_ai("가상 도형을 정리합니다.")
    assert topics.block in asyncio.run(build_memory_context(client, "가상 도형의 지난 기록"))
    topics.calls.clear()
    client.settings["max_topic_memory_context"] = limit

    context = asyncio.run(build_memory_context(client, query))
    assert "goal_20260522_001" in context
    assert topics.block not in context
    assert topics.calls == []
    bridge.worker.reply("가상 도형을 정리했습니다.")
    bridge.summarize_now()
    _review_payload(reviews)
    assert not client.summarize_conversation.await_args.kwargs.get("loaded_topic_memory_context")
    bridge.cancel_summary_review()


def test_topic_lookup_failure_preserves_goal_context_and_hides_error_details(memory_client, capsys):
    memory_client.memory_manager = None
    memory_client.goal_manager = _DummyGoalManager()
    memory_client.knowledge_map_manager = _DummyKnowledgeMapManager(error=RuntimeError("가상의 비공개 오류 표식"))

    context = asyncio.run(build_memory_context(memory_client, "가상 격자의 상태"))

    assert "goal_20260522_001" in context
    assert "[Topic Memory]" not in context
    output = capsys.readouterr().out
    assert "category=topic_memory_error" in output
    assert "가상의 비공개 오류 표식" not in output


def test_http_goal_context_reaches_the_model_without_a_memory_manager_or_gemini_module(monkeypatch):
    client = OpenAICompatibleClient(
        api_key="synthetic", model_name="synthetic", endpoint="https://example.invalid",
        provider_name="synthetic", settings={}, goal_manager=_DummyGoalManager(),
    )
    client.send_message = Mock()
    monkeypatch.setitem(sys.modules, "src.ai.llm_client", None)

    asyncio.run(client.send_message_with_memory("가상 격자의 상태"))

    prompt = client.send_message.call_args.args[0]
    assert "[ENE 현재 목표]" in prompt
    assert "goal_20260522_001" in prompt


def test_build_memory_context_goal_context_excludes_history_without_memory_manager(memory_client, tmp_path):
    from src.ai.ene_goal_manager import EneGoalManager

    manager = EneGoalManager(state_file=str(tmp_path / "goals.json"), settings={"enable_ene_goals": True})
    initial = manager.add_manual_goal("short_term", "격자 테두리 그리기", "합성 도형")
    manager.complete_goal(initial["active"]["short_term"][0]["id"], "테두리 완료 기록")
    manager.add_manual_goal("short_term", "격자 색 채우기", "합성 도형")
    memory_client.memory_manager = None
    memory_client.goal_manager = manager

    context = asyncio.run(build_memory_context(memory_client, "가상 격자의 상태"))

    assert "격자 색 채우기" in context
    assert "격자 테두리 그리기" not in context
    assert "테두리 완료 기록" not in context


def test_memory_context_limits_profile_to_recent_facts(memory_client, tmp_path):
    profile = UserProfile(tmp_path / "user_profile.json")
    profile.facts = [
        ProfileFact("격자의 왼쪽을 채운다.", "goal", "2031-04-12T09:00:00"),
        ProfileFact("격자의 가운데를 채운다.", "habit", "2031-04-12T08:00:00"),
        ProfileFact("격자의 오른쪽을 채운다.", "preference", "2031-04-12T07:00:00"),
    ]
    memory_client.user_profile = profile
    memory_client.settings["max_profile_facts_in_context"] = 2

    context = asyncio.run(build_memory_context(memory_client, "가상 지도"))

    assert "[goal] : 격자의 왼쪽을 채운다." in context
    assert "[habit] : 격자의 가운데를 채운다." in context
    assert "[preference] : 격자의 오른쪽을 채운다." not in context


def test_memory_context_distinguishes_today_from_the_count_before_this_message(memory_client, tmp_path):
    calendar = CalendarManager(tmp_path / "calendar.json")
    for _ in range(7):
        calendar.increment_head_pat_count()
    memory_client.calendar_manager = calendar

    context = asyncio.run(build_memory_context(memory_client, "가상 도형", head_pat_count_before_message=3))

    assert "- 오늘 쓰다듬은 횟수: 7회" in context
    assert "- 지금 쓰다듬은 횟수: 3회" in context


@pytest.mark.parametrize(
    "language, promise_header, missed, expired, schedule_header, incomplete",
    [
        ("ko", "지나간 대화 약속", "[놓침] 05월 22일 20:00", "[만료] 05월 22일 18:00", "지나간 일정", "[미완료] 05월 21일"),
        ("en", "Overdue Conversation Promises", "[Missed] May 22, 20:00", "[Expired] May 22, 18:00", "Past Due Schedule", "[Incomplete] May 21"),
        ("ja", "過ぎた会話の約束", "[見逃し] 05月22日 20:00", "[期限切れ] 05月22日 18:00", "過ぎた予定", "[未完了] 05月21日"),
    ],
    ids=["ko", "en", "ja"],
)
def test_recent_past_dates_and_statuses_use_the_prompt_language(
    memory_client, tmp_path, monkeypatch, language, promise_header, missed, expired, schedule_header, incomplete,
):
    now = datetime.fromisoformat("2010-05-22T20:30:00+09:00")
    monkeypatch.setattr("src.ai.memory_context_builder.now_for_context", lambda _: now)
    memory_client.settings.update(ui_language=language, prompt_language=language)
    calendar = CalendarManager(tmp_path / "calendar.json")
    calendar.add_event("2010-05-21", "Tile-A", "Grid-A")
    calendar.add_event("2010-05-18", "Tile-B", "Grid-B")
    done = calendar.add_event("2010-05-20", "Tile-Complete")
    calendar.toggle_event_completion(done.id)
    calendar.add_event("2010-05-10", "Tile-Old")
    memory_client.calendar_manager = calendar
    promises = PromiseReminderManager(tmp_path / "promises.json")
    for title, trigger, status in [
        ("Marker-A", "2010-05-22T20:00:00+09:00", "missed"),
        ("Marker-B", "2010-05-22T18:00:00+09:00", "expired"),
        ("Marker-Old", "2010-05-20T18:00:00+09:00", "expired"),
    ]:
        item = promises.add_promise(title=title, trigger_at=trigger, source="user")
        promises.set_status(item.id, status)
    memory_client.promise_manager = promises

    context = asyncio.run(build_memory_context(memory_client, "Tile"))

    assert f"[{promise_header}]" in context
    assert f"- {missed}: Marker-A" in context
    assert f"- {expired}: Marker-B" in context
    assert f"[{schedule_header}]" in context
    assert f"- {incomplete}: Tile-A (Grid-A)" in context
    assert "Tile-B (Grid-B)" in context
    for excluded in ("Tile-Complete", "Tile-Old", "Marker-Old"):
        assert excluded not in context
    if language != "ko":
        assert "월" not in context


@pytest.mark.parametrize(
    "names",
    [("마스터", "에네"), ("조립 담당", "격자 안내자")],
    ids=["default-names", "custom-names"],
)
def test_worker_receives_latest_query_separately_from_recent_visible_turns(offline_chat_bridge, names):
    bridge = offline_chat_bridge
    bridge.settings["memory_search_recent_turns"] = 2
    if names != ("마스터", "에네"):
        bridge.settings.update(user_address_name=names[0], assistant_display_name=names[1])
    for index in range(3):
        _send_turn(bridge, f"{index}번 가상 타일을 놓습니다.", f"{index}번 타일을 놓았습니다.")

    query = "마지막 가상 타일의 방향을 확인합니다."
    current = datetime.fromisoformat("2031-04-12T17:30:00+09:00")
    bridge.submit_chat_request(query, received_at=current)
    options = bridge.worker.request_options
    assert options["latest_user_message"] == query
    recent = options["recent_memory_context"]
    assert query not in recent
    assert "0번" not in recent
    expected = [
        f"[{names[0]}] 1번 가상 타일을 놓습니다.", f"[{names[1]}] 1번 타일을 놓았습니다.",
        f"[{names[0]}] 2번 가상 타일을 놓습니다.", f"[{names[1]}] 2번 타일을 놓았습니다.",
    ]
    assert recent.splitlines()[1::2] == expected
    assert [item["text"] for item in options["recent_memory_messages"]] == [
        line.split("] ", 1)[1] for line in expected
    ]
    assert all(line.startswith("[Message Time: ") for line in recent.splitlines()[::2])
    assert options["memory_search_text"] == f"{recent}\n[Message Time: 2031-04-12 17:30]\n[현재 사용자 메시지] {query}"


def test_worker_receives_dated_current_message_with_empty_history(offline_chat_bridge):
    bridge = offline_chat_bridge
    bridge.settings["memory_search_recent_turns"] = 0
    bridge.submit_chat_request(
        "격자의 첫 칸을 읽습니다.", received_at=datetime.fromisoformat("2031-04-12T17:33:00+09:00"),
    )
    options = bridge.worker.request_options
    assert options["recent_memory_context"] == ""
    assert options["memory_search_text"] == "[Message Time: 2031-04-12 17:33]\n[현재 사용자 메시지] 격자의 첫 칸을 읽습니다."


def test_zero_search_turns_exclude_both_reviewed_and_live_history(memory_bridge):
    bridge = memory_bridge
    reviewed = ["가상 격자의 테두리를 놓습니다.", "격자의 테두리를 표시했습니다."]
    _send_turn(bridge, *reviewed)
    reviews = QSignalSpy(bridge.summary_review_ready)
    bridge.summarize_now()
    bridge.approve_summary_review(json.dumps(_review_payload(reviews), ensure_ascii=False))

    bridge.send_to_ai("가상 격자의 가운데를 칠합니다.")
    previous = bridge.worker.request_options["recent_memory_messages"]
    assert [item["text"] for item in previous] == reviewed
    bridge.worker.reply("격자의 가운데를 표시했습니다.")

    bridge.settings["memory_search_recent_turns"] = 0
    query = "가상 격자의 모서리를 확인합니다."
    bridge.send_to_ai(query)
    options = bridge.worker.request_options

    assert options["recent_memory_context"] == ""
    assert options["recent_memory_messages"] == []
    assert options["latest_user_message"] == query
    timestamp, current = options["memory_search_text"].splitlines()
    assert timestamp.startswith("[Message Time: ")
    assert current == f"[현재 사용자 메시지] {query}"


class _RawChunkMemoryManager:
    def __init__(self):
        self.find_similar_calls = []
        self.find_relevant_raw_chunks_calls = []

    def get_important(self):
        return []

    def get_recent(self, count=5):
        return []

    async def find_similar(self, query, top_k=3, min_similarity=0.5, mark_retrieved=True):
        self.find_similar_calls.append(
            {
                "query": query,
                "top_k": top_k,
                "min_similarity": min_similarity,
            }
        )
        memory = create_memory_entry(summary="가상 격자의 기준색을 청록으로 정한 기록", original_messages=[])
        return [(memory, 0.91)]

    async def find_relevant_raw_chunks(
        self,
        latest_query,
        candidate_memories,
        recent_context="",
        top_k=2,
        chunk_turns=6,
    ):
        self.find_relevant_raw_chunks_calls.append(
            {
                "latest_query": latest_query,
                "candidate_memories": candidate_memories,
                "recent_context": recent_context,
                "top_k": top_k,
                "chunk_turns": chunk_turns,
            }
        )
        return [
            (
                MemoryChunk(
                    memory_id="mem-1",
                    conversation_id="conv-1",
                    start_turn_index=4,
                    end_turn_index=9,
                    text="[user] 가상 도형에 기준색을 칠해\n[assistant] 기준색은 청록이야",
                    messages=[],
                ),
                0.88,
                {"primary_similarity": 0.88, "support_similarity": 0.24},
            )
        ]


class _ActivatedRawChunkMemoryManager(_RawChunkMemoryManager):
    def __init__(self):
        super().__init__()
        self.find_activated_calls = []

    async def find_activated(
        self,
        latest_query,
        recent_context="",
        top_k=3,
        min_similarity=0.5,
        expand_hops=1, mark_retrieved=True):
        self.find_activated_calls.append(
            {
                "latest_query": latest_query,
                "recent_context": recent_context,
                "top_k": top_k,
                "min_similarity": min_similarity,
                "expand_hops": expand_hops,
            }
        )
        memory = create_memory_entry(summary="가상 도형을 네 칸으로 나눈 기록", original_messages=[])
        return [
            MemoryActivationResult(
                memory=memory,
                activation_score=0.97,
                similarity_score=0.82,
                keyword_score=0.5,
                recent_context_score=0.4,
                link_score=0.2,
            )
        ]


class _FailingActivatedMemoryManager(_RawChunkMemoryManager):
    async def find_activated(
        self,
        latest_query,
        recent_context="",
        top_k=3,
        min_similarity=0.5,
        expand_hops=1, mark_retrieved=True):
        raise RuntimeError("activation failed")


class _EmptyActivatedMemoryManager(_RawChunkMemoryManager):
    def __init__(self):
        super().__init__()
        self.find_activated_calls = []

    async def find_activated(
        self,
        latest_query,
        recent_context="",
        top_k=3,
        min_similarity=0.5,
        expand_hops=1, mark_retrieved=True):
        self.find_activated_calls.append(
            {
                "latest_query": latest_query,
                "recent_context": recent_context,
                "top_k": top_k,
                "min_similarity": min_similarity,
                "expand_hops": expand_hops,
            }
        )
        return []


def test_build_memory_context_uses_latest_query_for_similarity_and_includes_raw_chunks(memory_client):
    memory_manager = _RawChunkMemoryManager()
    memory_client.memory_manager = memory_manager
    memory_client.settings.update(
        max_profile_facts_in_context=2,
        max_similar_memories=3,
        min_similarity=0.35,
        max_raw_chunks_in_context=2,
        raw_chunk_turns=6,
    )

    context = asyncio.run(
        build_memory_context(
            memory_client,
            "가상 격자의 기준색은 무엇인가?",
            recent_context="[마스터] 가상 도형에 기준색을 칠해\n[에네] 기준색은 청록이야",
        )
    )

    assert memory_manager.find_similar_calls == [
        {
            "query": "가상 격자의 기준색은 무엇인가?",
            "top_k": 3,
            "min_similarity": 0.35,
        }
    ]
    assert len(memory_manager.find_relevant_raw_chunks_calls) == 1
    assert memory_manager.find_relevant_raw_chunks_calls[0]["latest_query"] == "가상 격자의 기준색은 무엇인가?"
    assert memory_manager.find_relevant_raw_chunks_calls[0]["recent_context"] == "[마스터] 가상 도형에 기준색을 칠해\n[에네] 기준색은 청록이야"
    assert memory_manager.find_relevant_raw_chunks_calls[0]["top_k"] == 2
    assert memory_manager.find_relevant_raw_chunks_calls[0]["chunk_turns"] == 6
    assert len(memory_manager.find_relevant_raw_chunks_calls[0]["candidate_memories"]) == 1
    assert "[관련된 과거 기억]" in context
    assert "가상 격자의 기준색을 청록으로 정한 기록" in context
    assert "[회상된 원문 조각]" in context
    assert "[user] 가상 도형에 기준색을 칠해" in context


def test_build_memory_context_uses_activation_search_when_enabled(memory_client):
    memory_manager = _ActivatedRawChunkMemoryManager()
    memory_client.memory_manager = memory_manager
    memory_client.settings.update(
        memory_activation_enabled=True,
        max_activated_memories=2,
        memory_activation_expand_hops=1,
        max_similar_memories=5,
        min_similarity=0.35,
        max_raw_chunks_in_context=1,
        raw_chunk_turns=4,
    )

    context = asyncio.run(
        build_memory_context(
            memory_client,
            "가상 도형은 몇 칸인가?",
            recent_context="[마스터] 가상 도형의 칸을 확인하자",
        )
    )

    assert memory_manager.find_activated_calls == [
        {
            "latest_query": "가상 도형은 몇 칸인가?",
            "recent_context": "[마스터] 가상 도형의 칸을 확인하자",
            "top_k": 2,
            "min_similarity": 0.35,
            "expand_hops": 1,
        }
    ]
    assert memory_manager.find_similar_calls == []
    assert memory_manager.find_relevant_raw_chunks_calls[0]["candidate_memories"][0][1] == 0.97
    assert memory_manager.find_relevant_raw_chunks_calls[0]["chunk_turns"] == 4
    assert "[관련된 과거 기억]" in context
    assert "가상 도형을 네 칸으로 나눈 기록" in context


def test_build_memory_context_uses_similar_count_when_activation_count_is_unset(memory_client):
    memory_manager = _ActivatedRawChunkMemoryManager()
    memory_client.memory_manager = memory_manager
    memory_client.settings.update(
        memory_activation_enabled=True,
        max_activated_memories=None,
        max_similar_memories=5,
        min_similarity=0.35,
        max_raw_chunks_in_context=0,
    )

    asyncio.run(build_memory_context(memory_client, "가상 도형은 몇 칸인가?"))

    assert memory_manager.find_activated_calls[0]["top_k"] == 5


def test_build_memory_context_uses_find_similar_when_activation_disabled(memory_client):
    memory_manager = _ActivatedRawChunkMemoryManager()
    memory_client.memory_manager = memory_manager
    memory_client.settings.update(
        memory_activation_enabled=False,
        max_similar_memories=3,
        min_similarity=0.35,
        max_raw_chunks_in_context=0,
    )

    context = asyncio.run(build_memory_context(memory_client, "가상 격자의 기준색은 무엇인가?"))

    assert memory_manager.find_activated_calls == []
    assert len(memory_manager.find_similar_calls) == 1
    assert "가상 격자의 기준색을 청록으로 정한 기록" in context


def test_build_memory_context_falls_back_to_similarity_when_activation_raises(memory_client):
    memory_manager = _FailingActivatedMemoryManager()
    memory_client.memory_manager = memory_manager
    memory_client.settings.update(
        memory_activation_enabled=True,
        max_activated_memories=2,
        max_similar_memories=3,
        min_similarity=0.35,
        max_raw_chunks_in_context=1,
        raw_chunk_turns=4,
    )

    context = asyncio.run(
        build_memory_context(
            memory_client,
            "가상 격자의 기준색은 무엇인가?",
            recent_context="[마스터] 가상 도형에 기준색을 칠해",
        )
    )

    assert len(memory_manager.find_similar_calls) == 1
    assert len(memory_manager.find_relevant_raw_chunks_calls) == 1
    assert "[관련된 과거 기억]" in context
    assert "[회상된 원문 조각]" in context


def test_build_memory_context_can_recall_raw_when_activation_returns_empty(memory_client):
    memory_manager = _EmptyActivatedMemoryManager()
    memory_client.memory_manager = memory_manager
    memory_client.settings.update(
        memory_activation_enabled=True,
        max_activated_memories=2,
        max_similar_memories=3,
        min_similarity=0.35,
        max_raw_chunks_in_context=1,
    )

    context = asyncio.run(build_memory_context(memory_client, "가상 도형은 몇 칸인가?"))

    assert len(memory_manager.find_activated_calls) == 1
    assert memory_manager.find_similar_calls == []
    assert len(memory_manager.find_relevant_raw_chunks_calls) == 1
    assert memory_manager.find_relevant_raw_chunks_calls[0]["candidate_memories"] == []
    assert "[관련된 과거 기억]" not in context


def test_reroll_summary_uses_only_topics_from_the_visible_replies(memory_bridge):
    bridge = memory_bridge
    bridge.settings["enable_ene_thoughts"] = True
    client = bridge.llm_client
    topics = _DummyKnowledgeMapManager()
    bridge.set_memory_manager(bridge.memory_manager, client, knowledge_map_manager=topics)
    reviews = QSignalSpy(bridge.summary_review_ready)

    def reply_with_topic(query, reply, topic):
        topics.block = topic
        assert topic in asyncio.run(build_memory_context(client, query))
        bridge.worker.reply(reply)

    first, second = "도형판의 테두리를 확인합니다.", "도형판의 중심을 확인합니다."
    first_reply, final_reply = "테두리는 사각형입니다.", "analysis=user\n중심은 빈 칸입니다."
    bridge.send_to_ai(first)
    reply_with_topic(first, first_reply, "가상 테두리 기록")
    bridge.send_to_ai(second)
    reply_with_topic(second, "중심은 비었습니다.", "교체할 중심 기록")
    bridge.reroll_last_response()
    reply_with_topic(second, final_reply, "확인한 중심 기록")

    assert _history_texts(client) == [first, first_reply, second, final_reply]
    bridge.summarize_now()
    _review_payload(reviews)
    topics_in_summary = client.summarize_conversation.await_args.kwargs["loaded_topic_memory_context"]
    assert topics_in_summary.splitlines() == ["가상 테두리 기록", "확인한 중심 기록"]
    bridge.cancel_summary_review()


def test_reroll_error_displays_message_before_leaving_replace_mode(memory_bridge):
    bridge = memory_bridge
    _send_turn(bridge, "가상 도형을 표시합니다.", "빈 도형을 그렸습니다.")
    events = []
    bridge.reroll_state_changed.connect(lambda active: events.append(("reroll", active)))
    bridge.message_received.connect(lambda *parts: events.append(("message", parts)))

    bridge.reroll_last_response()
    bridge.worker.error_occurred.emit("합성 응답 지연")

    assert events == [
        ("reroll", True),
        ("message", ("음... 무슨 일이 있었나봐요.", "confused", "")),
        ("reroll", False),
    ]


def test_gemini_rebuild_context_from_conversation_prefixes_message_time(memory_client):
    client = memory_client
    assert client.rebuild_context_from_conversation([
        ("user", "파란 가상 구를 놓습니다.", "2031-04-12 10:00"),
        ("assistant", "파란 구를 표시했습니다.", "2031-04-12 10:01"),
    ])
    assert client.get_conversation_history() == [
        {"role": "user", "parts": [{"text": "[Message Time: 2031-04-12 10:00]\n파란 가상 구를 놓습니다."}]},
        {"role": "model", "parts": [{"text": "[Message Time: 2031-04-12 10:01]\n파란 구를 표시했습니다."}]},
    ]

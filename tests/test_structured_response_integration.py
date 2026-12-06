import asyncio
from types import SimpleNamespace

import pytest

from src.ai import prompt as prompt_module
from src.ai.http_llm_common import _CommonMixin
from src.ai.response_protocol import LLMRequestKind, ResponseDeliveryMetadata, ResponseMode
from src.core.bridge import AIWorker, WebBridge
from src.ui.settings_tabs.profile_memory_tab import _request_profile_memory_proposal
from tests.structured_response_fixtures import (
    RecordingRequester,
    envelope_response,
    make_requirements,
    provider_response,
    repair_response,
)
from tests.test_bridge_promise_reminders import build_promise_bridge_dummy


class _PipelineClient:
    """실제 응답 파이프라인의 결과를 작업자의 동기 인터페이스로 전달한다."""

    def __init__(self, outcomes, requirements, mode):
        self.request = RecordingRequester(*outcomes)
        self.requirements = requirements
        self.mode = mode
        self.metadata = ResponseDeliveryMetadata.empty()

    def send_message(self, _message, *, mood_event_context=None):
        result = self.request.run(self.requirements, initial_mode=self.mode)
        self.metadata = result.metadata
        return result.payload

    def get_last_response_delivery_metadata(self):
        return self.metadata

    def get_last_token_usage(self):
        return dict.fromkeys(("input_tokens", "output_tokens", "total_tokens"))


def _run_final_response_flow(*outcomes, requirements, mode=ResponseMode.JSON_SCHEMA, configure=None):
    client = _PipelineClient(outcomes, requirements, mode)
    worker = AIWorker(client, "중립 합성 요청", use_memory=False)
    bridge = build_promise_bridge_dummy()
    bridge.worker = worker
    if configure:
        configure(bridge)

    signals, errors = [], []
    worker.error_occurred.connect(errors.append)
    worker.response_ready.connect(lambda *args: signals.append(args))
    worker.response_ready.connect(
        lambda *args: WebBridge._on_response_ready(bridge, *args, response_worker=worker)
    )
    worker.run()

    assert errors == []
    assert len(signals) == 1
    assert len(signals[0]) == 12
    assert signals[0][11] == ""
    return client, bridge, signals[0]


REPLY = "표본 도형은 삼각형입니다."
THOUGHT = "꼭짓점 세 개를 확인했다."
NATIVE = ResponseMode.JSON_SCHEMA
LEGACY = ResponseMode.LEGACY_TAGS


@pytest.mark.parametrize(
    ("mode", "outcomes", "expected", "repaired"),
    [
        (NATIVE, [envelope_response(reply=REPLY, thought=THOUGHT)], THOUGHT, False),
        (NATIVE, [envelope_response(reply=REPLY), repair_response(thought=THOUGHT)], THOUGHT, True),
        (NATIVE, [envelope_response(reply=REPLY), RuntimeError("synthetic-repair")], "", True),
        (
            LEGACY,
            [provider_response(f"[subconscious]{THOUGHT}[/subconscious]\n{REPLY} [normal]", mode=LEGACY)],
            THOUGHT,
            False,
        ),
        (
            NATIVE,
            [
                envelope_response(reply=REPLY, thought="<think>모의 비공개 값</think>"),
                repair_response(thought=f"[subconscious]{THOUGHT}[/subconscious]"),
            ],
            THOUGHT,
            True,
        ),
    ],
    ids=["native", "repair", "failed-repair", "legacy", "hidden-thought"],
)
def test_worker_delivers_one_visible_reply_and_only_the_public_thought(mode, outcomes, expected, repaired):
    client, bridge, signal = _run_final_response_flow(
        *outcomes,
        requirements=make_requirements(require_thought=True),
        mode=mode,
    )
    assert client.request.phases == (["primary", "repair"] if repaired else ["primary"])
    assert (signal[0], signal[7]) == (REPLY, expected)
    assert bridge.message_received.emitted == [(REPLY, "normal", expected)]
    assert client.metadata.response_mode == mode.value
    assert client.metadata.repair_performed is repaired


@pytest.mark.parametrize(
    ("mode", "response", "authoritative", "expected"),
    [
        (NATIVE, envelope_response(promises=[]), True, []),
        (LEGACY, provider_response(f"{REPLY} [normal]", mode=LEGACY), False, ["user", "assistant"]),
    ],
    ids=["native", "legacy"],
)
def test_only_legacy_empty_promises_trigger_heuristics(mode, response, authoritative, expected):
    calls = []

    def record_candidates(bridge):
        bridge._maybe_store_user_promise_candidates = lambda _items=None: calls.append("user") or []
        bridge._maybe_store_assistant_promise_candidates = lambda _text: calls.append("assistant") or []

    client, _, _ = _run_final_response_flow(
        response,
        requirements=make_requirements(enable_promises=True),
        mode=mode,
        configure=record_candidates,
    )
    assert client.metadata.promises_authoritative is authoritative
    assert calls == expected


def test_retry_and_repair_apply_only_final_side_effect_once():
    discarded = {"date": "2099-07-01", "title": "모의 예비 측정", "description": "폐기"}
    final = {"date": "2099-07-02", "title": "모의 본 측정", "description": "확정"}
    additions = []

    def record_calendar(bridge):
        bridge.settings = SimpleNamespace(config={"enable_schedule_recognition": True})
        bridge.calendar_manager = SimpleNamespace(add_event=lambda **event: additions.append(event))

    client, bridge, _ = _run_final_response_flow(
        envelope_response(reply="", events=[discarded]),
        envelope_response(reply=REPLY, events=[final]),
        repair_response(thought=THOUGHT, events=[discarded]),
        requirements=make_requirements(require_thought=True, enable_events=True),
        configure=record_calendar,
    )

    assert client.request.phases == ["primary", "regenerate", "repair"]
    assert additions == [{**final, "source": "ai_extracted"}]
    assert bridge.message_received.emitted == [(REPLY, "normal", THOUGHT)]


class _OneShotHarness(_CommonMixin):
    """실제 one-shot 호출부와 공통 프롬프트 조립을 함께 기록한다."""

    def __init__(self):
        self.generation_params = {"max_tokens": 1024}
        self.calls = []

    async def _build_memory_context(self, _message):
        return ""

    def _prompt_language(self):
        return "ko"

    def _request_one_shot_raw(
        self,
        _prompt,
        *,
        request_kind,
        include_sub_prompt=True,
    ):
        system_prompt = prompt_module.build_runtime_system_prompt(
            include_sub_prompt=include_sub_prompt,
            request_kind=request_kind,
            response_mode=ResponseMode.JSON_SCHEMA,
        )
        self.calls.append((request_kind, include_sub_prompt, system_prompt))
        if request_kind is LLMRequestKind.SUMMARY:
            return (
                "[SUMMARY]\n- 중립 합성 요약\n\n"
                "[MASTER_INFO]\n- none\n\n"
                "[ENE_INFO]\n- none\n\n"
                "[MEMORY_META]\n- none"
            )
        return "중립 합성 one-shot 출력"

    def _parse_response(self, response_text):
        return (response_text, "normal", None, [], {}, [], "", {}, [], "")


def test_one_shot_flows_never_attach_final_reply_envelope(monkeypatch):
    monkeypatch.setattr(
        prompt_module,
        "get_system_prompt",
        lambda **_kwargs: "중립 합성 시스템 프롬프트",
    )
    harness = _OneShotHarness()

    harness._request_summary_text("중립 합성 요약 요청")

    async def run_async_flows():
        await harness.generate_markdown_document("중립 합성 문서 요청")
        await harness.generate_diary_completion_reply("중립 합성 일기 완료 안내")
        await harness.generate_note_command_plan("중립 합성 노트 계획")
        await harness.generate_note_execution_report("중립 합성 노트 결과")

    asyncio.run(run_async_flows())
    _request_profile_memory_proposal(harness, "중립 합성 기억 정리 요청")

    assert [(kind, include) for kind, include, _prompt in harness.calls] == [
        (LLMRequestKind.SUMMARY, False),
        (LLMRequestKind.MARKDOWN, False),
        (LLMRequestKind.PLAIN_TEXT, True),
        (LLMRequestKind.DECISION, False),
        (LLMRequestKind.PLAIN_TEXT, True),
        (LLMRequestKind.DECISION, False),
    ]
    forbidden_contract_markers = (
        "`reply`",
        "[subconscious]",
        "Final Response Format",
        "정규 응답 구조",
    )
    for _kind, _include, system_prompt in harness.calls:
        assert all(marker not in system_prompt for marker in forbidden_contract_markers)

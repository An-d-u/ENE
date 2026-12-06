import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.ai.llm_client import GeminiClient
from tests.privacy_assertions import assert_private, console_output


class _UnprintableError(RuntimeError):
    def __str__(self):
        print(self.args[0])
        raise RuntimeError("합성 예외의 문자열 변환을 호출했습니다.")


class HostileProviderError(_UnprintableError):
    pass


class HostileSummaryError(_UnprintableError):
    pass


class HostileHistoryError(_UnprintableError):
    pass


def _client():
    client = GeminiClient.__new__(GeminiClient)
    client.settings = {}
    return client


def _legacy_client(response_text="", error=None):
    client = _client()
    response = SimpleNamespace(text=response_text, usage_metadata=None)
    client.chat = SimpleNamespace(send_message=Mock(return_value=response, side_effect=error))
    client._refresh_chat_session_for_runtime_prompt_if_needed = lambda: None
    client._log_turn_token_usage = lambda _response, label="": None
    client._extract_response_text_or_empty = lambda response, label="": response.text
    return client


def test_text_turn_logs_omit_prompt_carrier_and_all_parsed_content(capsys):
    fields = ("prompt", "carrier", "reply", "tts", "event", "analysis", "promise", "thought", "goal", "proactive")
    sentinels = {key: f"SYNTHETIC-GEMINI-PRIVATE-{key.upper()}" for key in fields}
    client = _legacy_client(sentinels["carrier"])
    client._parse_response = lambda _carrier: (
        sentinels["reply"],
        "normal",
        sentinels["tts"],
        [{"title": sentinels["event"]}],
        {"topic": sentinels["analysis"]},
        [{"title": sentinels["promise"]}],
        sentinels["thought"],
        {"title": sentinels["goal"]},
        [{"title": sentinels["proactive"]}],
        "",
    )

    result = client.send_message(sentinels["prompt"])

    assert result[0] == sentinels["reply"]
    assert_private(console_output(capsys), sentinels.values(), contains=("category=final_response", "event_count=1"))


def test_empty_response_diagnostics_omit_sdk_repr_and_log_normalized_categories(
    capsys,
):
    sentinels = {
        "feedback": "SYNTHETIC-GEMINI-PRIVATE-PROMPT-FEEDBACK",
        "finish_message": "SYNTHETIC-GEMINI-PRIVATE-FINISH-MESSAGE",
        "safety": "SYNTHETIC-GEMINI-PRIVATE-SAFETY",
    }
    client = _client()
    response = SimpleNamespace(
        text=None,
        prompt_feedback=SimpleNamespace(
            block_reason=SimpleNamespace(name="SAFETY"),
            detail=sentinels["feedback"],
        ),
        candidates=[
            SimpleNamespace(
                finish_reason=SimpleNamespace(name="MAX_TOKENS"),
                finish_message=sentinels["finish_message"],
                safety_ratings=[sentinels["safety"]],
            )
        ],
    )

    assert client._extract_response_text_or_empty(response, label="최종 응답") == ""

    assert_private(console_output(capsys), sentinels.values(), contains=(
        "category=empty_response", "candidate_count=1", "finish_category=max_tokens", "block_category=safety",
    ))


def test_empty_response_diagnostics_never_invoke_hostile_magic_methods(capsys):
    sentinel = "SYNTHETIC-GEMINI-HOSTILE-MAGIC-METHOD"

    class HostileValue:
        def _fail(self, *_args):
            print(sentinel)
            raise RuntimeError("합성 SDK 값이 표시됐습니다.")

        __repr__ = __str__ = __len__ = __format__ = _fail

    client = _client()
    response = SimpleNamespace(
        text=HostileValue(),
        prompt_feedback=HostileValue(),
        candidates=HostileValue(),
    )

    assert client._extract_response_text_or_empty(response, label=HostileValue()) == ""
    assert sentinel not in console_output(capsys)


@pytest.mark.parametrize(("multimodal", "prompt", "error"), [
    (False, "SYNTHETIC-GEMINI-PRIVATE-ERROR-PROMPT", "SYNTHETIC-GEMINI-PRIVATE-PROVIDER-EXCEPTION"),
    (True, "SYNTHETIC-GEMINI-PRIVATE-IMAGE-PROMPT", "SYNTHETIC-GEMINI-PRIVATE-IMAGE-ERROR"),
], ids=["text", "images"])
def test_provider_error_omits_exception_and_prompt(monkeypatch, capsys, multimodal, prompt, error):
    client = _legacy_client(error=HostileProviderError(error))
    if multimodal:
        client._last_token_usage = {}
        client._response_turn_usage_stack = []
        client._build_memory_context = AsyncMock(return_value="")
        client._create_web_search_decision_provider = lambda: None
        monkeypatch.setattr("PIL.Image.open", lambda _stream: SimpleNamespace(size=(1, 1)))
        images = [{"dataUrl": "data:image/png;base64,QUJD", "name": "synthetic.png"}]
        result = asyncio.run(client.send_message_with_images(prompt, images))
        assert result[0] == "이미지를 처리하는 중에 문제가 생겼어요."
        category = "multimodal_error"
    else:
        with pytest.raises(HostileProviderError):
            client.send_message(prompt)
        category = "provider_error"
    assert_private(console_output(capsys), (prompt, error, "Traceback"), contains=(
        f"category={category}", "exception_class=HostileProviderError",
    ))


@pytest.mark.parametrize("fail", [False, True], ids=["complete", "error"])
def test_summary_logs_omit_summary_and_exception_content(capsys, fail):
    summary = "SYNTHETIC-GEMINI-PRIVATE-SUMMARY"
    error = "SYNTHETIC-GEMINI-PRIVATE-SUMMARY-ERROR"
    client = _client()
    client.user_profile = client.ene_profile = None
    client._request_summary_text = Mock(return_value=summary, side_effect=HostileSummaryError(error) if fail else None)
    client._parse_summary_response_with_topic_memory = lambda _text: (summary, [], [], {}, [])
    result = asyncio.run(client.summarize_conversation([("user", "Synthetic input")]))
    expected_log = ("category=summary_error", "exception_class=HostileSummaryError") if fail else ()
    if fail:
        assert result[0] == "대화 1개 메시지"
    else:
        assert summary in result[0]
    assert_private(console_output(capsys), (summary, error, "Traceback"), contains=expected_log)


@pytest.mark.parametrize("stage", ["rollback_create", "rebuild_create", "history_getter", "history_iter", "role"])
def test_history_errors_never_render_original_exception(capsys, stage):
    secret = ("SYNTHETIC-GEMINI-PRIVATE-HISTORY-ERROR" if stage.endswith("create")
              else f"SYNTHETIC-GEMINI-ROLLBACK-{stage.upper()}")
    fail = Mock(side_effect=HostileHistoryError(secret))

    class HostileHistory:
        def __bool__(self):
            return True

        def __iter__(self):
            return fail()

    class HostileRoleItem:
        role = property(lambda self: fail())

    client = _client()
    client._create_chat_session = fail
    if stage == "rebuild_create":
        assert client.rebuild_context_from_conversation([("user", "Synthetic history content", "2099-01-01 00:00")]) is False
        category = "history_rebuild_error"
    else:
        histories = {
            "rollback_create": lambda: [{"role": "user"}, {"role": "model"}],
            "history_getter": fail,
            "history_iter": HostileHistory,
            "role": lambda: [{"role": "user"}, HostileRoleItem()],
        }
        client.get_conversation_history = histories[stage]
        assert client.rollback_last_assistant_turn() is False
        category = "history_rollback_error"
    fail.assert_called_once()
    output = console_output(capsys)
    assert_private(output, (secret, "Traceback"), contains=(f"category={category}",))
    if stage in {"history_getter", "history_iter", "role"}:
        assert output == "[LLM] category=history_rollback_error\n"


class _HostileGoalDict(dict):
    def _fail(self, *_args):
        print("SYNTHETIC-GEMINI-HOSTILE-GOAL-DICT")
        raise RuntimeError("합성 목표 사전의 표시 메서드를 호출했습니다.")

    __bool__ = __len__ = __str__ = __format__ = __repr__ = _fail


@pytest.mark.parametrize(("goal", "expected_count"), [
    ({}, 0), ({"action": "synthetic"}, 1), ({"action": "synthetic", "title": "neutral"}, 1),
    (True, 0), (["synthetic"], 0), pytest.param(_HostileGoalDict(action="synthetic"), 0, id="dict-subclass"),
])
def test_final_response_goal_count_matches_exact_nonempty_dict(capsys, goal, expected_count):
    payload = ("reply", "normal", None, [], {}, [], "", goal, [], "")
    _client()._log_final_response_metadata(payload, request_kind="text")
    assert_private(console_output(capsys), ("SYNTHETIC-GEMINI-HOSTILE-GOAL-DICT",),
                   contains=(f"goal_count={expected_count}",))


def test_token_usage_log_rejects_untrusted_label_formatting(capsys):
    sentinel = "SYNTHETIC-GEMINI-PRIVATE-TOKEN-LABEL"

    class HostileLabel:
        def __format__(self, _spec):
            print(sentinel)
            raise RuntimeError("label format hook")

        def __str__(self):
            print(sentinel)
            raise RuntimeError("label string hook")

    client = _client()
    client._last_token_usage = None

    client._log_turn_token_usage(
        {
            "usage_metadata": {
                "prompt_token_count": 3,
                "candidates_token_count": 2,
                "total_token_count": 5,
            }
        },
        label=HostileLabel(),
    )

    assert_private(console_output(capsys), (sentinel,), contains=("category=token_usage", "input=3", "output=2", "total=5"))

import asyncio
from dataclasses import fields, replace
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.genai.errors import ClientError

from src.ai import llm_client as llm_client_module, prompt as prompt_module
from src.ai.llm_provider import LLMClientProtocol
from src.ai.response_protocol import (
    LIFE_RECORD_OUTPUT_SCHEMA,
    LIFE_RECORD_SCHEMA_ID,
    LIFE_RECORD_SCHEMA_VERSION,
    LLMRequestKind,
    MAX_SAFE_TOKEN_COUNT,
    OneShotGenerationResult,
    OneShotTokenUsage,
    ResponseCapabilityKey,
    ResponseStatus,
    get_life_record_output_schema,
)
from tests.life_record_http_fixtures import PROMPT, RAW, generate


def test_life_record_request_kind_and_protocol_are_provider_neutral():
    method = LLMClientProtocol.generate_life_record_once
    signature = inspect.signature(method)
    assert LLMRequestKind.LIFE_RECORD.value == "life_record"
    assert inspect.iscoroutinefunction(method)
    assert signature.parameters["prompt"].annotation is str
    assert signature.return_annotation is OneShotGenerationResult


def test_life_record_schema_allows_only_the_exact_output_contract():
    schema = LIFE_RECORD_OUTPUT_SCHEMA
    entries = schema["properties"]["entries"]
    ending = schema["properties"]["ending_state"]
    assert entries["type"] == "array"
    assert (entries["minItems"], entries["maxItems"]) == (1, 24)
    for node, names in (
        (schema, ["entries", "ending_state"]),
        (entries["items"], ["started_at", "ended_at", "place", "activity"]),
        (ending, ["place", "summary"]),
    ):
        assert node["type"] == "object"
        assert list(node["required"]) == list(node["properties"]) == names
        assert node["additionalProperties"] is False
    for node in (entries["items"], ending):
        assert all(field == {"type": "string"} for field in node["properties"].values())


def test_life_record_schema_export_is_read_only_and_getter_returns_fresh_dicts():
    with pytest.raises(TypeError):
        LIFE_RECORD_OUTPUT_SCHEMA["properties"]["entries"]["maxItems"] = 99
    first, second = get_life_record_output_schema(), get_life_record_output_schema()
    first["properties"]["entries"]["maxItems"] = 99
    first["required"].append("synthetic_extra")
    assert first is not second
    assert second["properties"]["entries"]["maxItems"] == 24
    assert (
        second["required"]
        == list(LIFE_RECORD_OUTPUT_SCHEMA["required"])
        == ["entries", "ending_state"]
    )


def test_response_capability_key_requires_request_and_schema_identity():
    assert [field.name for field in fields(ResponseCapabilityKey)] == [
        "provider",
        "wire_format",
        "endpoint_fingerprint",
        "model",
        "request_kind",
        "schema_id",
        "schema_version",
    ]
    prefix = dict(
        provider="gemini",
        wire_format="gemini",
        endpoint_fingerprint="synthetic-endpoint",
        model="synthetic-model",
    )
    with pytest.raises(TypeError):
        ResponseCapabilityKey(**prefix)
    life = ResponseCapabilityKey(
        **prefix,
        request_kind=LLMRequestKind.LIFE_RECORD,
        schema_id=LIFE_RECORD_SCHEMA_ID,
        schema_version=LIFE_RECORD_SCHEMA_VERSION,
    )
    final = replace(
        life,
        request_kind=LLMRequestKind.FINAL_REPLY,
        schema_id="response_envelope",
        schema_version="1",
    )
    cache = {final: "legacy", life: "strict_json"}
    assert (cache[final], cache[life]) == ("legacy", "strict_json")
    for change in (
        {"request_kind": LLMRequestKind.FINAL_REPLY},
        {"schema_id": "other"},
        {"schema_version": "2"},
    ):
        assert replace(life, **change) != life


def test_life_record_system_instruction_is_base_first_and_contract_last(monkeypatch):
    base = "SYNTHETIC-BASE-SYSTEM-SENTINEL\n일반 대화 말투로 답하고 JSON을 사용하지 마세요."
    settings = {"synthetic": True}
    sub, emotion = "SYNTHETIC-SUB-PROMPT", "SYNTHETIC-EMOTION"
    config = Mock(
        return_value={
            "base_system_prompt": base,
            "sub_prompt_body": sub,
            "emotions": ["normal"],
            "emotion_guides": {"normal": emotion},
        }
    )
    monkeypatch.setattr(prompt_module, "load_runtime_prompt_config", config)
    appendices = {
        "build_analysis_system_appendix": "SYNTHETIC-ANALYSIS",
        "build_legacy_response_contract_appendix": "SYNTHETIC-LEGACY",
        "build_structured_response_contract_appendix": "SYNTHETIC-STRUCTURED",
    }
    for name, sentinel in appendices.items():
        monkeypatch.setattr(prompt_module, name, Mock(return_value=sentinel))

    instruction = prompt_module.build_life_record_system_instruction(settings)
    config.assert_called_once_with(settings_source=settings)
    assert instruction.startswith(base + "\n\n")
    assert instruction.rfind("생활 기록 전용 계약") > instruction.rfind(base)
    assert all(word in instruction for word in ("충돌", "JSON", "entries", "ending_state"))
    assert all(sentinel not in instruction for sentinel in (sub, emotion, *appendices.values()))


def test_one_shot_result_preserves_status_finish_reason_and_normalized_usage():
    usage = OneShotTokenUsage(5, 7, 12)
    result = OneShotGenerationResult(RAW, ResponseStatus.INCOMPLETE, "max_tokens", usage)
    assert result.text == RAW
    assert result.status is ResponseStatus.INCOMPLETE
    assert result.finish_reason == "max_tokens"
    assert result.token_usage.total_tokens == 12


def test_one_shot_token_usage_preserves_none_and_safe_integer_boundaries():
    usage = OneShotTokenUsage(None, 0, MAX_SAFE_TOKEN_COUNT)
    assert (usage.input_tokens, usage.output_tokens, usage.total_tokens) == (
        None,
        0,
        MAX_SAFE_TOKEN_COUNT,
    )


@pytest.mark.parametrize("field", ["input_tokens", "output_tokens", "total_tokens"])
@pytest.mark.parametrize("value", [True, -1, MAX_SAFE_TOKEN_COUNT + 1])
def test_one_shot_token_usage_rejects_invalid_counts(field, value):
    counts = dict(input_tokens=None, output_tokens=None, total_tokens=None)
    counts[field] = value
    with pytest.raises(ValueError, match="^invalid_token_usage$"):
        OneShotTokenUsage(**counts)


def _life_client(harness, *responses, settings=None):
    client = harness.client([], repair_responses=responses, settings=settings)
    sdk = client.client
    # 합성 응답 큐를 비동기 SDK 경로에만 연결한다.
    send = AsyncMock(wraps=sdk.models.generate_content)
    sdk.aio = SimpleNamespace(models=SimpleNamespace(generate_content=send))
    sdk.models.generate_content = Mock(side_effect=AssertionError("동기 SDK가 호출됐습니다."))
    return client


@pytest.mark.parametrize("cancel", [False, True], ids=["complete", "cancel"])
def test_gemini_async_transport_progress_and_cancellation(gemini_harness, cancel):
    client = _life_client(gemini_harness)
    send = client.client.aio.models.generate_content

    async def exercise():
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed(**_kwargs):
            started.set()
            await release.wait()
            return gemini_harness.response(RAW)

        send.side_effect = delayed
        task = asyncio.create_task(client.generate_life_record_once(PROMPT))
        await asyncio.wait_for(started.wait(), 2)
        assert not task.done()
        await asyncio.create_task(asyncio.sleep(0))
        assert not task.done()
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.sleep(0)
        else:
            release.set()
            assert (await task).text == RAW

    asyncio.run(exercise())
    send.assert_awaited_once()
    client.client.models.generate_content.assert_not_called()
    if cancel:
        probe = _life_client(gemini_harness, RAW)
        assert generate(probe).text == RAW
        (call,) = gemini_harness.repair_calls
        assert call["config"]["response_json_schema"] == get_life_record_output_schema()


def test_gemini_life_record_native_call_is_historyless_and_uses_current_contract(
    gemini_harness, monkeypatch
):
    second_text = '{"entries":[{}],"ending_state":{}}'
    client = _life_client(
        gemini_harness,
        gemini_harness.response(RAW, input_tokens=5, output_tokens=7),
        gemini_harness.response(second_text, input_tokens=2, output_tokens=3),
        settings={"life_contract_marker": "first"},
    )
    chat = client.chat
    settings_reads = []

    def system(settings):
        marker = settings["life_contract_marker"]
        settings_reads.append(marker)
        return f"SYNTHETIC-SYSTEM-{marker}"

    schema_getter = Mock(wraps=get_life_record_output_schema)
    monkeypatch.setattr(llm_client_module, "build_life_record_system_instruction", system)
    monkeypatch.setattr(llm_client_module, "get_life_record_output_schema", schema_getter)
    for name in ("execute_final_response", "parse_llm_response"):
        monkeypatch.setattr(
            llm_client_module, name, lambda *_, **__: pytest.fail("일반 대화 처리가 호출됐습니다.")
        )

    first = generate(client, "SYNTHETIC-ONE")
    client.settings["life_contract_marker"] = "second"
    second = generate(client, "SYNTHETIC-TWO")
    assert first == OneShotGenerationResult(
        RAW, ResponseStatus.COMPLETE, "stop", OneShotTokenUsage(5, 7, 12)
    )
    assert second == OneShotGenerationResult(
        second_text, ResponseStatus.COMPLETE, "stop", OneShotTokenUsage(2, 3, 5)
    )
    assert settings_reads == ["first", "second"]
    assert schema_getter.call_count == 2
    assert client.chat is chat and chat.get_history_calls == []
    for call, prompt, marker in zip(
        gemini_harness.repair_calls, ["SYNTHETIC-ONE", "SYNTHETIC-TWO"], settings_reads, strict=True
    ):
        assert call["contents"] == prompt
        config = call["config"]
        assert config["system_instruction"] == f"SYNTHETIC-SYSTEM-{marker}"
        assert config["response_mime_type"] == "application/json"
        assert config["response_json_schema"] == get_life_record_output_schema()


@pytest.mark.parametrize(
    "text,finish,status,reason",
    [
        ("SYNTHETIC-PARTIAL", "MAX_TOKENS", ResponseStatus.INCOMPLETE, "max_tokens"),
        ("SYNTHETIC-REFUSAL", "SAFETY", ResponseStatus.REFUSAL, "content_filter"),
        (None, "", ResponseStatus.EMPTY, ""),
        ("SYNTHETIC-UNKNOWN", "OTHER_REASON", ResponseStatus.INCOMPLETE, "other"),
    ],
)
def test_gemini_life_record_preserves_non_complete_status_without_retry(
    gemini_harness, text, finish, status, reason
):
    client = _life_client(gemini_harness, gemini_harness.response(text, finish_reason=finish))
    result = generate(client)
    assert result.status is status
    assert result.finish_reason == reason
    assert len(gemini_harness.repair_calls) == 1


class _CapabilityError(RuntimeError):
    def __init__(self, code, message, usage=None):
        super().__init__(message)
        self.code, self.message, self.usage_metadata = code, message, usage


_UNSUPPORTED = "Unknown parameter: response_json_schema is unsupported"


@pytest.mark.parametrize(
    "error,expected_usage",
    [
        (
            _CapabilityError(
                400,
                _UNSUPPORTED,
                SimpleNamespace(
                    prompt_token_count=2, candidates_token_count=1, total_token_count=3
                ),
            ),
            OneShotTokenUsage(7, 5, 12),
        ),
        (
            ClientError(
                400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": _UNSUPPORTED}}
            ),
            OneShotTokenUsage(None, None, None),
        ),
    ],
    ids=["known-usage", "sdk-unknown-usage"],
)
def test_gemini_life_record_explicit_fallback_preserves_usage_and_caches(
    gemini_harness, error, expected_usage
):
    response = gemini_harness.response(RAW, input_tokens=5, output_tokens=4)
    client = _life_client(gemini_harness, error, response)
    result = generate(client)
    native, fallback = gemini_harness.repair_calls
    assert result.text == RAW
    assert result.token_usage == expected_usage
    assert native["contents"] == fallback["contents"] == PROMPT
    assert native["config"]["system_instruction"] == fallback["config"]["system_instruction"]
    assert native["config"]["response_json_schema"] == get_life_record_output_schema()
    assert {"response_json_schema", "response_mime_type"}.isdisjoint(fallback["config"])

    cached = _life_client(gemini_harness, "SYNTHETIC-CACHED")
    assert "response_json_schema" in gemini_harness.created_configs[0]
    assert generate(cached).text == "SYNTHETIC-CACHED"
    (call,) = gemini_harness.repair_calls
    assert {"response_json_schema", "response_mime_type"}.isdisjoint(call["config"])


def test_gemini_final_reply_fallback_cache_does_not_disable_life_record_native(gemini_harness):
    chat = gemini_harness.client([_CapabilityError(400, _UNSUPPORTED), "SYNTHETIC FINAL [normal]"])
    assert chat.send_message("SYNTHETIC-FINAL-PROMPT")[0] == "SYNTHETIC FINAL"

    assert generate(_life_client(gemini_harness, RAW)).text == RAW
    (call,) = gemini_harness.repair_calls
    assert call["config"]["response_json_schema"] == get_life_record_output_schema()


@pytest.mark.parametrize(
    "code,message",
    [
        (400, "Invalid schema validation for response_json_schema"),
        (429, "response_json_schema request rate exceeded"),
        (500, "response_json_schema upstream failure"),
    ],
)
def test_gemini_life_record_non_capability_errors_are_not_retried(gemini_harness, code, message):
    client = _life_client(gemini_harness, _CapabilityError(code, message))
    with pytest.raises(RuntimeError, match="^life_record_generation_failed$") as raised:
        generate(client)
    assert raised.value.__cause__ is raised.value.__context__ is None
    assert len(gemini_harness.repair_calls) == 1

import asyncio
from dataclasses import replace
import inspect
import threading
import traceback
from typing import get_type_hints

import pytest
import requests

from src.ai import http_llm_common
from src.ai.response_protocol import (
    LIFE_RECORD_SCHEMA_ID,
    LIFE_RECORD_SCHEMA_VERSION,
    LLMRequestKind,
    OneShotGenerationResult,
    OneShotTokenUsage,
    ResponseMode,
    ResponseStatus,
)
from tests.http_structured_fixtures import DummyHTTPResponse
from tests.life_record_http_fixtures import (
    PROMPT,
    RAW,
    SUCCESS_BODY,
    SYSTEM,
    assert_private_context,
    assert_wire_format,
    gateway,
    generate,
    life_client,
    ollama_body,
)
from tests.life_record_http_fixtures import record_life_http as record_life_http


REMOTE_OLLAMA = "https://ollama.example.invalid/api/chat"
UNSUPPORTED_OLLAMA = "The model does not support format"


def _descriptor(client):
    return client._build_life_record_request_descriptor(PROMPT)


def test_life_record_schema_is_chosen_by_wire_format_and_its_own_cache_key(life_http):
    client = life_client("ollama")
    descriptor = _descriptor(client)
    final_key = http_llm_common.build_capability_key(descriptor.profile)
    http_llm_common._HTTP_RESPONSE_CAPABILITY_REGISTRY.mark_legacy(final_key)

    assert descriptor.response_mode is _descriptor(client).response_mode is ResponseMode.JSON_SCHEMA
    assert (
        _descriptor(life_client("ollama", endpoint=REMOTE_OLLAMA)).response_mode
        is ResponseMode.JSON_SCHEMA
    )
    deepseek = life_client(
        "openai_chat", endpoint="https://api.deepseek.com/v1/chat/completions", provider="deepseek"
    )
    assert _descriptor(deepseek).response_mode is ResponseMode.LEGACY_TAGS
    assert descriptor.capability_key.request_kind is LLMRequestKind.LIFE_RECORD
    assert descriptor.capability_key.schema_id == LIFE_RECORD_SCHEMA_ID
    assert descriptor.capability_key.schema_version == LIFE_RECORD_SCHEMA_VERSION
    assert descriptor.request.system_instruction == SYSTEM


@pytest.mark.parametrize(
    "field,other",
    [
        ("request_kind", LLMRequestKind.DECISION),
        ("schema_id", "synthetic_other_schema"),
        ("schema_version", "synthetic-v2"),
    ],
)
def test_life_record_capability_cache_isolated_by_complete_key(field, other):
    client = life_client("ollama")
    descriptor = _descriptor(client)
    registry = http_llm_common._HTTP_RESPONSE_CAPABILITY_REGISTRY
    other_key = replace(descriptor.capability_key, **{field: other})

    registry.mark_legacy(other_key)
    assert _descriptor(client).response_mode is ResponseMode.JSON_SCHEMA
    assert (
        registry.resolve(descriptor.profile, capability_key=other_key) is ResponseMode.LEGACY_TAGS
    )
    http_llm_common.clear_http_response_capability_cache()
    registry.mark_legacy(descriptor.capability_key)
    assert _descriptor(client).response_mode is ResponseMode.LEGACY_TAGS
    assert (
        registry.resolve(descriptor.profile, capability_key=other_key) is ResponseMode.JSON_SCHEMA
    )


@pytest.mark.parametrize(
    "wire,endpoint",
    [
        *(
            (wire, endpoint)
            for wire in (
                "openai_chat",
                "openai_responses",
                "anthropic",
                "mistral",
                "google_cloud",
                "cohere",
            )
            for endpoint in (None, gateway(wire))
        ),
        ("cohere", "https://api.cohere.ai/v1/chat"),
    ],
)
def test_custom_endpoint_uses_selected_wire_for_one_historyless_request(life_http, wire, endpoint):
    client = life_client(wire, provider="custom_api", endpoint=endpoint)
    descriptor = _descriptor(client)
    assert inspect.iscoroutinefunction(client.generate_life_record_once)
    assert get_type_hints(client.generate_life_record_once)["return"] is OneShotGenerationResult
    assert descriptor.response_mode is ResponseMode.JSON_SCHEMA
    assert descriptor.capability_key.request_kind is LLMRequestKind.LIFE_RECORD
    assert descriptor.capability_key.schema_id == LIFE_RECORD_SCHEMA_ID
    assert descriptor.capability_key.schema_version == LIFE_RECORD_SCHEMA_VERSION

    calls = life_http(SUCCESS_BODY[wire]())
    result = generate(client)
    (request,) = calls
    assert request["url"] == client.endpoint.replace("{model}", client.model_name)
    assert_private_context(wire, request["json"])
    assert_wire_format(wire, request["json"], native=True)
    assert result.text == RAW


@pytest.mark.parametrize("legacy", [False, True], ids=["auto", "explicit-legacy"])
def test_remote_ollama_respects_configured_mode(life_http, legacy):
    calls = life_http(ollama_body(prompt_eval_count=4, eval_count=2))
    client = life_client("ollama", endpoint=REMOTE_OLLAMA)
    if legacy:
        client.settings = {"structured_response_mode": "legacy"}
    result = generate(client)
    (request,) = calls
    assert request["url"] == REMOTE_OLLAMA
    assert_private_context("ollama", request["json"])
    assert_wire_format("ollama", request["json"], native=not legacy)
    assert result.text == RAW
    assert result.status is ResponseStatus.COMPLETE
    assert result.token_usage == OneShotTokenUsage(4, 2, None)


# 오류와 성공 응답의 사용량 필드 이름은 각 공급자의 실제 전송 형식을 따른다.
_REJECTION_USAGE = {
    "mistral": (
        {"usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}},
        {"usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9}},
        (7, 5, 12),
    ),
    "google_cloud": (
        {"usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1, "totalTokenCount": 4}},
        {"usageMetadata": {"promptTokenCount": 6, "candidatesTokenCount": 2, "totalTokenCount": 8}},
        (9, 3, 12),
    ),
    "cohere": (
        {"meta": {"billed_units": {"input_tokens": 4, "output_tokens": 1}}},
        {"meta": {"billed_units": {"input_tokens": 7, "output_tokens": 3}}},
        (11, 4, None),
    ),
    "ollama": (
        {"prompt_eval_count": 2, "eval_count": 1},
        {"prompt_eval_count": 5, "eval_count": 4, "total_tokens": 9},
        (7, 5, None),
    ),
}
_REJECTION_DETAILS = {
    "openai_chat": "Unknown parameter: response_format",
    "openai_responses": "Unknown parameter: text.format",
    "anthropic": "Unknown parameter: output_config.format",
    "mistral": "Unknown parameter: response_format",
    "google_cloud": """Unknown name "responseJsonSchema" at 'generationConfig': Cannot find field.""",
    "cohere": "Unknown parameter: response_format",
    "ollama": UNSUPPORTED_OLLAMA,
}


@pytest.mark.parametrize(
    "wire,status",
    [
        *((wire, 400) for wire in _REJECTION_DETAILS),
        *((wire, 422) for wire in ("mistral", "google_cloud", "cohere")),
    ],
)
def test_explicit_native_rejection_retries_once_then_caches_only_life_records(
    life_http, wire, status
):
    first_usage, second_usage, total = _REJECTION_USAGE.get(wire, ({}, {}, (None, None, None)))
    detail = _REJECTION_DETAILS[wire]
    if wire in {"openai_chat", "openai_responses", "anthropic"}:
        rejection = DummyHTTPResponse(status_code=status, text=detail)
    else:
        error = detail if wire == "ollama" else {"message": detail}
        rejection = DummyHTTPResponse({"error": error, **first_usage}, status_code=status)
    calls = life_http(rejection, {**SUCCESS_BODY[wire](), **second_usage}, SUCCESS_BODY[wire]())
    client = life_client(wire)
    registry = http_llm_common._HTTP_RESPONSE_CAPABILITY_REGISTRY
    profile = _descriptor(client).profile
    final_key = http_llm_common.build_capability_key(profile)
    final_mode = registry.resolve(profile, capability_key=final_key)

    result = generate(client)
    assert len(calls) == 2
    assert result.text == RAW
    assert result.token_usage == OneShotTokenUsage(*total)
    assert generate(client).text == RAW
    assert len(calls) == 3
    for request, native in zip(calls, (True, False, False), strict=True):
        assert_private_context(wire, request["json"])
        assert_wire_format(wire, request["json"], native=native)
    assert _descriptor(client).response_mode is ResponseMode.LEGACY_TAGS
    assert registry.resolve(profile, capability_key=final_key) is final_mode
    if wire == "ollama":
        assert final_mode is ResponseMode.JSON_SCHEMA


@pytest.mark.parametrize(
    "wire,error",
    [
        (
            "google_cloud",
            DummyHTTPResponse(
                {
                    "error": {
                        "message": """Unknown name "candidateCount" at 'generationConfig': Cannot find field."""
                    }
                },
                status_code=400,
            ),
        ),
        ("ollama", DummyHTTPResponse(status_code=429, text=UNSUPPORTED_OLLAMA)),
        ("ollama", DummyHTTPResponse(status_code=500, text=UNSUPPORTED_OLLAMA)),
        (
            "ollama",
            DummyHTTPResponse(
                status_code=400, text="invalid schema: unsupported schema keyword format"
            ),
        ),
        ("ollama", DummyHTTPResponse(status_code=400, text="synthetic unrelated bad request")),
    ],
    ids=[
        "google-other-field",
        "ollama-rate-limit",
        "ollama-server",
        "ollama-invalid-schema",
        "ollama-other",
    ],
)
def test_non_capability_errors_do_not_retry_cache_or_expose_detail(life_http, capsys, wire, error):
    client = life_client(wire)
    calls = life_http(error)
    with pytest.raises(RuntimeError, match="^life_record_generation_failed$") as raised:
        generate(client)
    assert len(calls) == 1
    assert_wire_format(wire, calls[0]["json"], native=True)
    assert raised.value.__cause__ is raised.value.__context__ is None
    output = capsys.readouterr()
    visible = "".join(traceback.format_exception(raised.value)) + output.out + output.err
    assert error.text not in visible
    assert _descriptor(client).response_mode is ResponseMode.JSON_SCHEMA


@pytest.mark.parametrize("outcome", ["unsupported", "cancel", "invalid-json"])
def test_concurrent_life_calls_release_waiter_and_share_capability_outcome(
    monkeypatch, capsys, outcome
):
    client = life_client("ollama")
    started, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    native_flags = []
    cancel_sentinel = "SYNTHETIC-RAW-CANCEL-SENTINEL"
    json_sentinel = "SYNTHETIC-RAW-JSON-SENTINEL"
    body_sentinel = "SYNTHETIC-RAW-BODY-SENTINEL"

    class InvalidJSONResponse(DummyHTTPResponse):
        def json(self):
            raise ValueError(json_sentinel)

    def post(url, *, headers, json, timeout):
        with lock:
            native_flags.append("format" in json)
            first = len(native_flags) == 1
        if first:
            started.set()
            assert release.wait(2)
            if outcome == "invalid-json":
                return InvalidJSONResponse(text=body_sentinel)
            detail = (
                f"{cancel_sentinel}: format is not supported"
                if outcome == "cancel"
                else UNSUPPORTED_OLLAMA
            )
            return DummyHTTPResponse(status_code=400, text=detail)
        return DummyHTTPResponse(ollama_body(json["messages"][-1]["content"]))

    monkeypatch.setattr(requests, "post", post)

    async def race():
        owner = asyncio.create_task(client.generate_life_record_once("SYNTHETIC-OWNER"))
        waiter_started = asyncio.Event()

        async def compete():
            waiter_started.set()
            return await client.generate_life_record_once("SYNTHETIC-WAITER")

        try:
            assert await asyncio.to_thread(started.wait, 2)
            waiter = asyncio.create_task(compete())
            await asyncio.wait_for(waiter_started.wait(), 2)
            assert not waiter.done()
            assert native_flags == [True]
            if outcome == "cancel":
                owner.cancel("synthetic-owner-cancel")
                await asyncio.sleep(0)
        finally:
            release.set()
        if outcome == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await owner
        elif outcome == "invalid-json":
            with pytest.raises(RuntimeError, match="^life_record_generation_failed$") as error:
                await owner
            assert error.value.__cause__ is error.value.__context__ is None
        else:
            assert (await owner).text == "SYNTHETIC-OWNER"
        return await asyncio.wait_for(waiter, 3)

    assert asyncio.run(race()).text == "SYNTHETIC-WAITER"
    if outcome == "unsupported":
        assert native_flags == [True, False, False]
        assert _descriptor(client).response_mode is ResponseMode.LEGACY_TAGS
    else:
        assert native_flags == [True, True]
        assert _descriptor(client).response_mode is ResponseMode.JSON_SCHEMA
    output = capsys.readouterr()
    assert all(
        s not in output.out + output.err for s in (cancel_sentinel, json_sentinel, body_sentinel)
    )


@pytest.mark.parametrize(
    "phase", [ResponseMode.JSON_SCHEMA, ResponseMode.LEGACY_TAGS], ids=["native", "fallback"]
)
def test_cancellation_drains_active_http_worker_and_does_not_start_another(phase):
    client = life_client("ollama")
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def requester(descriptor):
        mode = descriptor.response_mode
        calls.append(mode)
        if mode == phase:
            started.set()
            try:
                assert release.wait(2)
            finally:
                finished.set()
        if mode is ResponseMode.JSON_SCHEMA:
            error = DummyHTTPResponse(status_code=400, text=UNSUPPORTED_OLLAMA)
            raise requests.HTTPError("SYNTHETIC-RAW-SENTINEL", response=error)
        return http_llm_common.HTTPStructuredOneShotResponse(
            text=RAW, status=ResponseStatus.COMPLETE
        )

    async def cancel():
        task = asyncio.create_task(client._generate_life_record_once(PROMPT, requester))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            assert task.cancel("synthetic-cancel")
            await asyncio.sleep(0)
            assert not task.done() and not finished.is_set()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError) as error:
            await task
        assert error.value.args == ("synthetic-cancel",)
        assert finished.is_set()

    asyncio.run(cancel())
    expected = (
        [ResponseMode.JSON_SCHEMA]
        if phase is ResponseMode.JSON_SCHEMA
        else [ResponseMode.JSON_SCHEMA, phase]
    )
    assert calls == expected
    assert _descriptor(client).response_mode is phase

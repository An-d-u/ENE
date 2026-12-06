"""생활 기록 HTTP 시험에 쓰는 합성 클라이언트, 응답과 전송 기록."""

import asyncio
from copy import deepcopy
import json
from urllib.parse import urlsplit

import pytest
import requests

from src.ai import http_llm_common
from src.ai.http_llm_clients import (
    AnthropicClient,
    CohereClient,
    GoogleCloudClient,
    MistralClient,
    OllamaClient,
    OpenAICompatibleClient,
    OpenAIResponseAPIClient,
)
from src.ai.response_protocol import LIFE_RECORD_SCHEMA_ID, get_life_record_output_schema
from tests.http_structured_fixtures import DummyHTTPResponse


SYSTEM = "SYNTHETIC-BASE-FIRST\n\nSYNTHETIC-LIFE-CONTRACT-LAST"
PROMPT = "SYNTHETIC-LIFE-RECORD-PROMPT"
RAW = '{"entries":[],"ending_state":{}}'
EXCLUDED = (
    "SYNTHETIC-SUB-PROMPT-SENTINEL",
    "SYNTHETIC-RESPONSE-CONTRACT-SENTINEL",
    "SYNTHETIC-ANALYSIS-SENTINEL",
    "SYNTHETIC-MEMORY-SENTINEL",
)
ENDPOINTS = {
    "openai_chat": "https://api.openai.com/v1/chat/completions",
    "openai_responses": "https://api.openai.com/v1/responses",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "mistral": "https://api.mistral.ai/v1/chat/completions",
    "google_cloud": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    "cohere": "https://api.cohere.com/v1/chat",
    "ollama": "http://127.0.0.1:11434/api/chat",
}
_CLIENTS = {
    "openai_chat": OpenAICompatibleClient,
    "openai_responses": OpenAIResponseAPIClient,
    "anthropic": AnthropicClient,
    "mistral": MistralClient,
    "google_cloud": GoogleCloudClient,
    "cohere": CohereClient,
    "ollama": OllamaClient,
}


def gateway(wire):
    return (
        urlsplit(ENDPOINTS[wire])
        ._replace(scheme="https", netloc="gateway.example.invalid")
        .geturl()
    )


def life_client(wire, *, endpoint=None, provider=None, model="synthetic-model", **options):
    if wire in {"mistral", "google_cloud", "cohere", "ollama"}:
        options.setdefault(
            "generation_params", {"temperature": 0.4, "top_p": 0.8, "max_tokens": 321}
        )
    if wire in {"openai_chat", "openai_responses", "mistral"}:
        options["provider_name"] = provider or ("custom_api" if wire == "mistral" else "openai")
    client = _CLIENTS[wire](
        api_key="synthetic-key", model_name=model, endpoint=endpoint or ENDPOINTS[wire], **options
    )
    if provider is not None and wire == "anthropic":
        client.provider_name = provider
    client._history = [
        {"role": "user", "content": " ".join(EXCLUDED)},
        {"role": "assistant", "content": EXCLUDED[-1]},
    ]
    return client


def generate(client, prompt=PROMPT):
    return asyncio.run(client.generate_life_record_once(prompt))


def chat_body(text=RAW, *, finish="stop", refusal=None):
    message = {"content": text}
    if refusal is not None:
        message["refusal"] = refusal
    return {"choices": [{"message": message, "finish_reason": finish}]}


def responses_body(text=RAW, *, status="completed", refusal=False, reason=None):
    part = (
        {"type": "refusal", "refusal": text} if refusal else {"type": "output_text", "text": text}
    )
    message = {"type": "message", "status": status, "content": [part]}
    body = {"status": status, "output": [message]}
    if reason is not None:
        body["incomplete_details"] = {"reason": reason}
    return body


def anthropic_body(text=RAW, *, stop="end_turn"):
    return {
        "content": [] if text is None else [{"type": "text", "text": text}],
        "stop_reason": stop,
    }


def google_body(finish="STOP"):
    return {"candidates": [{"content": {"parts": [{"text": RAW}]}, "finishReason": finish}]}


def cohere_body():
    return {"text": RAW, "finish_reason": "COMPLETE"}


def ollama_body(text=RAW, *, done=True, reason="stop", **usage):
    return {"message": {"content": text}, "done": done, "done_reason": reason, **usage}


SUCCESS_BODY = {
    "openai_chat": chat_body,
    "openai_responses": responses_body,
    "anthropic": anthropic_body,
    "mistral": chat_body,
    "google_cloud": google_body,
    "cohere": cohere_body,
    "ollama": ollama_body,
}


@pytest.fixture(name="life_http")
def record_life_http(monkeypatch):
    monkeypatch.setattr(http_llm_common, "build_life_record_system_instruction", lambda _: SYSTEM)

    def capture(*outcomes, observe=None):
        calls = []
        responses = iter(outcomes)

        def post(url, *, headers, json, timeout):
            # 일부 시험은 복사하기 전의 본문 객체나 전송 스레드를 관찰한다.
            if observe is not None:
                observe(json)
            calls.append(
                {
                    "url": url,
                    "headers": deepcopy(headers),
                    "json": deepcopy(json),
                    "timeout": timeout,
                }
            )
            outcome = next(responses)
            return DummyHTTPResponse(outcome) if isinstance(outcome, dict) else outcome

        monkeypatch.setattr(requests, "post", post)
        return calls

    return capture


def messages(role="system"):
    return [{"role": role, "content": SYSTEM}, {"role": "user", "content": PROMPT}]


def assert_private_context(wire, payload):
    if wire in {"openai_chat", "mistral", "ollama"}:
        assert payload["messages"] == messages(), (
            f"{wire} 생활 기록 요청의 메시지 구성이 달라졌습니다."
        )
    elif wire == "openai_responses":
        assert payload["instructions"] == SYSTEM
        assert payload["input"] == [
            {"role": "user", "content": [{"type": "input_text", "text": PROMPT}]}
        ]
        assert payload["store"] is False
    elif wire == "anthropic":
        assert payload["system"] == SYSTEM
        assert payload["messages"] == [
            {"role": "user", "content": [{"type": "text", "text": PROMPT}]}
        ]
        assert "tool_choice" not in payload
    elif wire == "google_cloud":
        assert payload["systemInstruction"] == {"parts": [{"text": SYSTEM}]}
        assert payload["contents"] == [{"role": "user", "parts": [{"text": PROMPT}]}]
    else:
        assert wire == "cohere"
        assert (payload["preamble"], payload["message"], payload["chat_history"]) == (
            SYSTEM,
            PROMPT,
            [],
        )
    assert "tools" not in payload
    encoded = json.dumps(payload, ensure_ascii=False)
    assert all(value not in encoded for value in EXCLUDED)
    assert "synthetic-key" not in encoded


def _without_max_items(value):
    if isinstance(value, dict):
        return {key: _without_max_items(item) for key, item in value.items() if key != "maxItems"}
    if isinstance(value, list):
        return [_without_max_items(item) for item in value]
    return value


def expected_schema(wire, schema=None):
    schema = get_life_record_output_schema() if schema is None else schema
    return _without_max_items(schema) if wire == "anthropic" else schema


def assert_wire_format(wire, payload, *, native):
    container = payload["generationConfig"] if wire == "google_cloud" else payload
    key = {
        "openai_chat": "response_format",
        "mistral": "response_format",
        "cohere": "response_format",
        "openai_responses": "text",
        "anthropic": "output_config",
        "google_cloud": "responseJsonSchema",
        "ollama": "format",
    }[wire]
    if wire == "google_cloud":
        assert container.get("responseMimeType") == ("application/json" if native else None)
    if not native:
        assert key not in container, f"{wire} 재시도에 {key} 필드가 남았습니다."
        return
    schema = expected_schema(wire)
    strict = {"name": LIFE_RECORD_SCHEMA_ID, "strict": True, "schema": schema}
    formats = {
        "openai_chat": {"type": "json_schema", "json_schema": strict},
        "mistral": {"type": "json_schema", "json_schema": strict},
        "openai_responses": {"format": {"type": "json_schema", **strict}},
        "anthropic": {"format": {"type": "json_schema", "schema": schema}},
        "google_cloud": schema,
        "cohere": {"type": "json_object", "schema": schema},
        "ollama": schema,
    }
    assert key in container, f"{wire} 요청에 {key} 필드가 없습니다."
    assert container[key] == formats[wire], f"{wire} 생활 기록 스키마 형식이 다릅니다."

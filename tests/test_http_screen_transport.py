import asyncio
import base64
import copy
from io import BytesIO
import json
import sys
from unittest.mock import AsyncMock

import pytest
import requests
from PIL import Image

from src.ai.http_llm_clients import (
    AnthropicClient, CohereClient, GoogleCloudClient, MistralClient,
    OllamaClient, OpenAICompatibleClient, OpenAIResponseAPIClient,
)
from src.ai.llm_provider import LLMProviderConfig, create_llm_client
from src.ai.response_protocol import ChatRequestHTTPError, ImageRequestHTTPError
from src.core.bridge_mixins.screen import ScreenBridgeMixin
from src.core.bridge_workers import AIWorker
from src.core.debug_logging import configure_debug_logging
from src.core.screen_frame import SCREEN_UNAVAILABLE_HINT, ScreenFrame
from tests.http_structured_fixtures import DummyHTTPResponse, legacy_final_reply, native_final_reply, structured_settings


def synthetic_jpeg():
    with BytesIO() as stream:
        Image.new("RGB", (4, 3), "purple").save(stream, format="JPEG")
        return stream.getvalue()


JPEG = synthetic_jpeg()
ENCODED = base64.b64encode(JPEG).decode()
QUESTION = "합성 도형의 색은 무엇인가요?"
ANSWER = "합성 도형은 보라색입니다."
OBSERVATION = '{"speak":false}'
FORMATS = (OpenAICompatibleClient, OpenAIResponseAPIClient, GoogleCloudClient, AnthropicClient, OllamaClient)


def make_client(cls):
    options = {"provider_name": "compat"} if issubclass(cls, OpenAICompatibleClient) else {}
    return cls(
        api_key="synthetic", model_name="synthetic", endpoint="https://example.invalid/api",
        settings=structured_settings(), **options,
    )


def response(wire, text):
    if wire in {"openai_chat", "mistral"}:
        body = {"choices": [{"message": {"content": text}}]}
    elif wire == "openai_responses":
        body = {"output_text": text, "status": "completed", "id": "synthetic-response-id"}
    elif wire == "google_cloud":
        body = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    elif wire == "anthropic":
        body = {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
    elif wire == "ollama":
        body = {"message": {"content": text}, "done": True}
    return DummyHTTPResponse(body)


def assert_current_image(wire, payload):
    if wire == "google_cloud":
        assert payload["contents"][-1]["parts"][-1]["inlineData"] == {"mimeType": "image/jpeg", "data": ENCODED}
    elif wire == "ollama":
        assert payload["messages"][-1]["images"] == [ENCODED]
    elif wire == "anthropic":
        assert payload["messages"][-1]["content"][-1]["source"] == {
            "type": "base64", "media_type": "image/jpeg", "data": ENCODED,
        }
    elif wire == "openai_responses":
        assert payload["input"][-1]["content"][-1]["image_url"] == "data:image/jpeg;base64," + ENCODED
        assert payload["store"] is False
        assert "previous_response_id" not in payload
    else:
        assert payload["messages"][-1]["content"][-1]["image_url"]["url"] == "data:image/jpeg;base64," + ENCODED


@pytest.mark.parametrize("api_format", ["openai_compatible", "openai_response_api", "google_cloud", "anthropic", "ollama"])
def test_screen_question_only_attaches_at_current_transmission(monkeypatch, api_format):
    client = create_llm_client(
        LLMProviderConfig(provider="custom_api", model_name="synthetic-future", api_key="synthetic"),
        settings=structured_settings(custom_api_format=api_format, custom_api_url="https://example.invalid/api",
                                     ollama_image_input_enabled=True, structured_response_mode="legacy"),
    )
    bridge = ScreenBridgeMixin()
    bridge.llm_client = client
    assert json.loads(bridge.get_screen_share_state())["available"] is (sys.platform == "win32")
    client._history = [{"role": "user", "content": "합성 이전 질문"}]
    wire = []
    context = AsyncMock(return_value=(QUESTION + " 합성 기억", None))
    monkeypatch.setattr(client, "_build_searchable_message", context)

    def post(url, **kwargs):
        wire.append(copy.deepcopy(kwargs))
        summary = "[visual_summary]합성 도형은 원형이다.[/visual_summary]" if len(wire) == 1 else ""
        return response(client.wire_format, legacy_final_reply(ANSWER) + summary)

    monkeypatch.setattr(requests, "post", post)
    worker = AIWorker(
        client, QUESTION, screen_frame=ScreenFrame(JPEG, lambda: True), latest_user_message="합성 최근 질문",
        include_life_record_context=True, request_device="pc",
    )
    replies, errors = [], []
    worker.response_ready.connect(lambda text, *_: replies.append(text))
    worker.error_occurred.connect(errors.append)
    worker.run()
    assert replies == [ANSWER] and not errors
    assert client.get_last_response_delivery_metadata().visual_summary.endswith("합성 도형은 원형이다.")
    assert context.await_args.kwargs["latest_user_message"] == "합성 최근 질문"
    assert context.await_args.kwargs["include_life_record_context"] is True
    assert wire[0]["allow_redirects"] is False
    assert_current_image(client.wire_format, wire[0]["json"])
    for text in ("합성 이전 질문", "합성 기억", QUESTION):
        assert text in str(wire[0]["json"])
    assert client.get_conversation_history()[-2:] == [
        {"role": "user", "content": QUESTION}, {"role": "assistant", "content": ANSWER},
    ]
    assert ENCODED not in str(vars(client))
    client.send_message("합성 후속 질문")
    assert len(wire) == 2
    assert ENCODED not in str(wire[-1])
    assert "synthetic-response-id" not in str(wire[-1])


@pytest.mark.parametrize("api_format", [
    "openai_compatible", "openai_response_api", "anthropic", "google_cloud", "mistral", "ollama",
])
def test_custom_manual_image_reaches_sender_and_returns_server_reason(monkeypatch, capsys, tmp_path, api_format):
    key = "x" if api_format == "mistral" else "synthetic-image-credential"
    client = create_llm_client(
        LLMProviderConfig(provider="custom_api", model_name="synthetic-unverified", api_key=key),
        settings=structured_settings(custom_api_format=api_format, custom_api_url="https://example.invalid/api",
                                     ollama_image_input_enabled=True, structured_response_mode="legacy"),
    )
    client._history = [{"role": "user", "content": "합성 이전 질문"}]
    images = [{"dataUrl": "data:image/jpeg;base64," + ENCODED}]
    reason = "합성 타일의 maximum pixel size는 3입니다."
    wire = []

    def post(url, **kwargs):
        wire.append(kwargs["json"])
        if len(wire) == 1:
            detail = f"{reason} {key}는 확인했습니다. {images[0]['dataUrl']} {ENCODED} {ENCODED[:40]}…"
            error = detail if api_format == "ollama" else {"message": detail}
            return DummyHTTPResponse({"error": error, "debug": "합성 내부 기록"}, status_code=422)
        return response(client.wire_format, legacy_final_reply(ANSWER))

    monkeypatch.setattr(requests, "post", post)
    worker = AIWorker(client, QUESTION, images=images)
    replies, errors = [], []
    worker.response_ready.connect(lambda text, *_: replies.append(text))
    worker.error_occurred.connect(errors.append)
    configure_debug_logging({"debug_mode": True}, root=tmp_path)
    try:
        worker.run()
    finally:
        configure_debug_logging({"debug_mode": False}, root=tmp_path)
    assert len(wire) == 1
    assert_current_image(client.wire_format, wire[0])
    assert len(errors) == 1 and not replies
    assert errors[0].startswith("image_request_error:HTTP 422")
    assert reason in errors[0]
    assert f"{key}는" not in errors[0]
    for private in (ENCODED[:22], ENCODED[-22:], "합성 내부 기록"):
        assert private not in errors[0]
    assert reason not in capsys.readouterr().out
    log, = tmp_path.rglob("*.jsonl")
    events = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    result, = [event for event in events if event["event"] == "result"]
    assert result["status"] == "error" and result["status_code"] == 422
    assert reason in result["error_body"] and "합성 내부 기록" in result["error_body"]
    assert all(value not in str(events) for value in (ENCODED[:22], ENCODED[-22:], f"{key}는"))
    assert client.get_conversation_history() == [{"role": "user", "content": "합성 이전 질문"}]

    worker.run()
    assert len(wire) == 2 and len(errors) == 1 and replies == [ANSWER]
    assert_current_image(client.wire_format, wire[1])


@pytest.mark.parametrize(("provider", "status"), [
    ("openai", 401), ("openrouter", 403), ("anthropic", 429), ("ollama", 503),
])
def test_named_provider_forwards_manual_image_http_status_and_detail(monkeypatch, provider, status):
    client = create_llm_client(
        LLMProviderConfig(provider=provider, api_key="synthetic-wire-key", model_name="synthetic-manual"),
        settings=structured_settings(ollama_image_input_enabled=True, structured_response_mode="legacy"),
    )
    detail = "합성 요청을 지금 처리할 수 없습니다."
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return DummyHTTPResponse({"error": {"message": detail}}, status_code=status)

    monkeypatch.setattr(requests, "post", post)
    errors = []
    worker = AIWorker(client, QUESTION, images=[{"dataUrl": "data:image/jpeg;base64," + ENCODED}])
    worker.error_occurred.connect(errors.append)
    worker.run()
    assert len(sent) == 1
    assert_current_image(client.wire_format, sent[0])
    assert errors == [f"image_request_error:HTTP {status} — {detail}"]


@pytest.mark.parametrize(("api_format", "status"), [
    ("openai_compatible", 401), ("openai_response_api", 403), ("anthropic", 429),
    ("cohere", 404), ("ollama", 503), ("mistral", 422), ("google_cloud", 400),
])
def test_text_http_error_preserves_status_and_scrubs_reflected_credentials(monkeypatch, tmp_path, api_format, status):
    key = "synthetic-demo-credential"
    reason = "합성 격자 모델에 대한 서버 안내입니다."
    client = create_llm_client(
        LLMProviderConfig(provider="custom_api", api_key=key, model_name="demo-grid"),
        settings=structured_settings(custom_api_format=api_format, custom_api_url="https://example.invalid/v1"),
    )
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return DummyHTTPResponse({"error": {"message": f"{reason} Bearer {key}"}}, status_code=status)

    monkeypatch.setattr(requests, "post", post)
    configure_debug_logging({"debug_mode": True}, root=tmp_path)
    try:
        with pytest.raises(ChatRequestHTTPError) as failure:
            client.send_message(QUESTION)
    finally:
        configure_debug_logging({"debug_mode": False}, root=tmp_path)

    assert len(sent) == 1 and client.get_conversation_history() == []
    public = failure.value.public_message()
    assert public.startswith(f"chat_request_error:HTTP {status}") and reason in public
    log, = tmp_path.rglob("*.jsonl")
    body = json.loads(log.read_text("utf-8").splitlines()[-1])["error_body"]
    assert reason in body and key not in body and key not in public


def test_manual_image_schema_downgrade_reaches_legacy_sender(monkeypatch):
    client = create_llm_client(
        LLMProviderConfig(provider="openai", api_key="synthetic", model_name="synthetic-image-downgrade"),
        settings=structured_settings(),
    )
    sent = []

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        if len(sent) == 1:
            return DummyHTTPResponse({"error": {"message": "Unknown parameter: text.format"}}, status_code=400)
        return response(client.wire_format, legacy_final_reply(ANSWER))

    monkeypatch.setattr(requests, "post", post)
    result = asyncio.run(client.send_message_with_images(QUESTION, [{"dataUrl": "data:image/jpeg;base64," + ENCODED}]))
    assert result[0] == ANSWER
    assert len(sent) == 2 and "text" in sent[0] and "text" not in sent[1]
    for payload in sent:
        assert_current_image(client.wire_format, payload)


def test_manual_image_error_masks_transport_credentials_and_earlier_attachment(monkeypatch, tmp_path):
    client = make_client(OpenAICompatibleClient)
    prior = base64.b64encode(b"synthetic previous attachment for transport testing").decode()
    client._history = [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + prior}},
    ]}]
    reason = "합성 도형의 너비 정보를 확인해 주세요."
    transport_key = "demo-transport-credential"

    def post(url, **kwargs):
        assert prior in str(kwargs["json"]) and ENCODED in str(kwargs["json"])
        failure = DummyHTTPResponse(
            {"message": f"{reason} {transport_key} {prior[12:34]} {ENCODED[84:121]}",
             "details": {prior: "합성 형식 정보"}}, status_code=422,
        )
        failure.request = requests.Request("POST", url, headers={"Authorization": f"Basic {transport_key}"}).prepare()
        return failure

    monkeypatch.setattr(requests, "post", post)
    configure_debug_logging({"debug_mode": True}, root=tmp_path)
    try:
        with pytest.raises(ImageRequestHTTPError) as error:
            asyncio.run(client.send_message_with_images(QUESTION, [{"dataUrl": "data:image/jpeg;base64," + ENCODED}]))
    finally:
        configure_debug_logging({"debug_mode": False}, root=tmp_path)
    assert error.value.__context__ is None
    log, = tmp_path.rglob("*.jsonl")
    error_body = json.loads(log.read_text("utf-8").splitlines()[-1])["error_body"]
    for visible in (error.value.public_message(), error_body):
        assert reason in visible
        assert all(secret not in visible for secret in (transport_key, prior[12:34], ENCODED[84:121]))


@pytest.mark.parametrize(("body", "text", "content_type", "detail"), [
    (None, "<html>합성 프록시 페이지</html>", "text/html", ""),
    (None, "합성 타일 한도를 넘었습니다.\n합성 프록시 진단", "text/plain; charset=utf-8", "합성 타일 한도를 넘었습니다."),
    ("합성 타일 색상이 지원되지 않습니다.", "", "application/json", "합성 타일 색상이 지원되지 않습니다."),
    ({"detail": [{"msg": "합성 타일 너비가 부족합니다.", "input": "합성 비공개 입력"}]},
     "", "application/json", "합성 타일 너비가 부족합니다."),
])
def test_image_rejection_extracts_one_message_or_only_http_status(monkeypatch, body, text, content_type, detail):
    client = create_llm_client(LLMProviderConfig(provider="custom_api", api_key="synthetic"))
    response = DummyHTTPResponse(body, status_code=413, text=text)
    response.headers = {"Content-Type": content_type}
    monkeypatch.setattr(requests, "post", lambda *a, **kw: response)
    errors = []
    worker = AIWorker(client, QUESTION, images=[{"dataUrl": "data:image/jpeg;base64," + ENCODED}])
    worker.error_occurred.connect(errors.append)
    worker.run()
    assert errors == ["image_request_error:HTTP 413" + (f" — {detail}" if detail else "")]


@pytest.mark.parametrize("cls", FORMATS)
def test_screen_observation_uses_an_isolated_single_request(monkeypatch, cls):
    client = make_client(cls)
    client._history = [{"role": "user", "content": "합성 대화 비공개"}]
    client._last_request_context_fingerprint = {"prior": 1}
    state = copy.deepcopy(vars(client))
    wire = []

    def post(url, **kwargs):
        wire.append(copy.deepcopy(kwargs["json"]))
        return response(client.wire_format, OBSERVATION)

    monkeypatch.setattr(requests, "post", post)
    assert client.observe_screen_once("합성 관찰", ScreenFrame(JPEG, lambda: True)) == OBSERVATION
    assert len(wire) == 1
    assert_current_image(client.wire_format, wire[0])
    assert "합성 관찰" in str(wire[0])
    assert "합성 대화 비공개" not in str(wire[0])
    assert vars(client) == state
    assert client.observe_screen_once("합성 관찰", ScreenFrame(JPEG, lambda: False)) == ""
    assert len(wire) == 1


@pytest.mark.parametrize("cls", FORMATS)
def test_legacy_retry_after_revocation_sends_only_text_and_hint(monkeypatch, cls):
    client = make_client(cls)
    client.settings["structured_response_mode"] = "legacy"
    frame = ScreenFrame(JPEG, lambda: True)
    wire = []

    def post(url, **kwargs):
        wire.append(copy.deepcopy(kwargs["json"]))
        frame.close()
        return response(client.wire_format, "" if len(wire) == 1 else legacy_final_reply(ANSWER))

    monkeypatch.setattr(requests, "post", post)
    assert asyncio.run(client.send_screen_question(QUESTION, frame))[0] == ANSWER
    assert len(wire) == 2
    assert_current_image(client.wire_format, wire[0])
    assert ENCODED not in str(wire[1])
    assert SCREEN_UNAVAILABLE_HINT in str(wire[1])
    assert client.get_conversation_history()[0]["content"] == QUESTION


def test_revoke_while_preparing_wire_cancels_observation_and_degrades_question(monkeypatch):
    client = make_client(OpenAICompatibleClient)
    wire = []

    def post(url, **kwargs):
        wire.append(kwargs["json"])
        return response(client.wire_format, legacy_final_reply(ANSWER))

    def expiring_frame():
        valid = iter((True, False))
        return ScreenFrame(JPEG, lambda: next(valid, False))

    monkeypatch.setattr(requests, "post", post)
    assert client.observe_screen_once("합성 관찰", expiring_frame()) == ""
    assert not wire
    asyncio.run(client.send_screen_question(QUESTION, expiring_frame()))
    assert ENCODED not in str(wire)
    assert SCREEN_UNAVAILABLE_HINT in str(wire)


@pytest.mark.parametrize("image_source", ["screen", "history"])
def test_image_error_cannot_echo_original_bytes_into_diagnostics(monkeypatch, tmp_path, image_source):
    client = make_client(OpenAICompatibleClient)
    configure_debug_logging({"debug_mode": True}, root=tmp_path)
    detail = "합성 이미지 처리 작업이 대기 중입니다."
    monkeypatch.setattr(requests, "post", lambda *a, **kw: DummyHTTPResponse(
        {"message": f"{detail} {ENCODED} {ENCODED[75:102]}"}, status_code=503,
    ))
    try:
        with pytest.raises(requests.HTTPError) as error:
            if image_source == "history":
                client._history = [{"role": "user", "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + ENCODED}},
                ]}]
                client.send_message(QUESTION)
            else:
                asyncio.run(client.send_screen_question(QUESTION, ScreenFrame(JPEG, lambda: True)))
    finally:
        configure_debug_logging({"debug_mode": False}, root=tmp_path)
    assert ENCODED not in str(error.value)
    logs = list(tmp_path.rglob("*.jsonl"))
    if image_source == "history":
        log, = logs
        result = json.loads(log.read_text("utf-8").splitlines()[-1])
        assert result["status_code"] == 503 and detail in result["error_body"]
        assert ENCODED[:22] not in result["error_body"] and ENCODED[75:102] not in result["error_body"]
    else:
        assert not logs


def test_observation_http_failure_is_silent_and_keeps_history(monkeypatch):
    client = make_client(OpenAICompatibleClient)
    monkeypatch.setattr(requests, "post", lambda *a, **kw: DummyHTTPResponse(status_code=500))
    assert client.observe_screen_once("합성 관찰", ScreenFrame(JPEG, lambda: True)) == ""
    assert client.get_conversation_history() == []


@pytest.mark.parametrize("downgrade", (False, True), ids=["repair", "downgrade"])
def test_screen_rechecks_permission_for_native_schema_followup(monkeypatch, downgrade):
    client = make_client(OpenAIResponseAPIClient)
    client.endpoint = "https://api.openai.com/v1/responses"
    client.model_name = "synthetic-screen-schema-" + str(downgrade)
    client.settings["enable_ene_thoughts"] = not downgrade
    frame = ScreenFrame(JPEG, lambda: True)
    wire = []

    def post(url, **kwargs):
        wire.append(copy.deepcopy(kwargs["json"]))
        if len(wire) == 1:
            frame.close()
            if downgrade:
                return DummyHTTPResponse({"error": {"message": "Unknown parameter: text.format"}}, status_code=400)
            return response(client.wire_format, native_final_reply(ANSWER))
        return response(client.wire_format, legacy_final_reply(ANSWER) if downgrade else '{"thought":"합성 보완"}')

    monkeypatch.setattr(requests, "post", post)
    result = asyncio.run(client.send_screen_question(QUESTION, frame))
    assert result[0] == ANSWER
    assert "text" in wire[0]
    assert_current_image(client.wire_format, wire[0])
    if downgrade:
        assert "text" not in wire[1]
    else:
        assert result[6] == "합성 보완"
    assert len(wire) == 2
    assert SCREEN_UNAVAILABLE_HINT in str(wire[1])
    assert ENCODED not in str(wire[1])


@pytest.mark.parametrize("cls", FORMATS)
def test_supported_wire_formats_also_obey_model_image_capability(cls):
    client = make_client(cls)
    assert client.supports_screen_input
    client.supports_image_input = False
    assert not client.supports_screen_input


@pytest.mark.parametrize("cls", (CohereClient, MistralClient))
def test_wire_formats_without_screen_transport_do_not_offer_screen(cls):
    assert not getattr(make_client(cls), "supports_screen_input", False)


@pytest.mark.parametrize(("provider", "metadata", "allowed"), [
    ("openrouter", {"data": {"architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}}}, True),
    ("openrouter", {"data": {"architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}}}, False),
    ("openrouter", {"data": {"architecture": {"input_modalities": ["image"], "output_modalities": ["audio"]}}}, False),
    ("anthropic", {"capabilities": {"image_input": {"supported": False}}}, False),
    ("anthropic", {}, True),
    ("openrouter", None, True),
])
def test_screen_uses_provider_information_when_available(monkeypatch, provider, metadata, allowed):
    queried, sent = [], []

    def lookup(url, **kwargs):
        queried.append(url)
        if metadata is None:
            raise requests.Timeout()
        return DummyHTTPResponse(metadata)

    monkeypatch.setattr(requests, "get", lookup)
    model = "synthetic/future" if provider == "openrouter" else "synthetic-future"
    client = create_llm_client(LLMProviderConfig(provider=provider, api_key="synthetic", model_name=model))

    def post(url, **kwargs):
        sent.append(kwargs["json"])
        return response(client.wire_format, OBSERVATION)

    monkeypatch.setattr(requests, "post", post)
    for _ in range(2):
        assert client.observe_screen_once(QUESTION, ScreenFrame(JPEG, lambda: True)) == (OBSERVATION if allowed else "")
    assert len(queried) == 1
    assert len(sent) == (2 if allowed else 0)
    for payload in sent:
        assert_current_image(client.wire_format, payload)


def _search_reply(wire, number=1):
    calls = [{"id": f"grid-{i}", "name": "web_search", "arguments": '{"query":"synthetic tile catalogue"}'}
             for i in range(number)]
    if wire == "openai_chat":
        msg = {"role": "assistant", "content": None, "reasoning_details": [{"type": "reasoning.encrypted", "data": "opaque-grid"}],
               "tool_calls": [{"type": "function", "id": c["id"], "function": {
                   "name": c["name"], "arguments": c["arguments"]}} for c in calls]}
        return {"choices": [{"finish_reason": "tool_calls", "message": msg}]}
    if wire == "openai_responses":
        return {"status": "completed", "output": [
            {"type": "reasoning", "id": "rs-grid", "summary": [], "encrypted_content": "opaque-grid"},
            *[{"type": "function_call", "call_id": c["id"], "name": c["name"], "arguments": c["arguments"]} for c in calls],
        ]}
    return {"stop_reason": "tool_use", "content": [
        {"type": "thinking", "thinking": "합성 분류", "signature": "opaque-grid"},
        *[{"type": "tool_use", "id": c["id"], "name": c["name"], "input": json.loads(c["arguments"])} for c in calls],
    ]}


@pytest.mark.parametrize("provider", ["openrouter", "openai", "anthropic"])
def test_local_search_http_rounds_keep_usage_and_private_history(monkeypatch, provider):
    client = create_llm_client(LLMProviderConfig(provider=provider, api_key="synthetic", model_name="synthetic-grid"),
                               settings=structured_settings(web_search_enabled=True, web_search_api_keys={"tavily": "demo"}))
    wire, posts, searches, progress = client.wire_format, [], [], []
    fetching = False

    def post(url, **kwargs):
        payload = copy.deepcopy(kwargs["json"])
        if url == "https://api.tavily.com/search":
            searches.append(payload["query"])
            return DummyHTTPResponse({"results": [{"url": "https://example.invalid/grid", "title": "합성 색 목록"}]})
        posts.append(payload)
        tool_turn = fetching and "tools" in payload
        data = _search_reply(wire) if tool_turn else response(wire, native_final_reply(ANSWER)).json()
        a, b = (2, 3) if tool_turn else (5, 7)
        data["usage"] = ({"prompt_tokens": a, "completion_tokens": b, "total_tokens": a + b} if wire == "openai_chat"
                         else {"input_tokens": a, "output_tokens": b, "total_tokens": a + b})
        return DummyHTTPResponse(data)

    monkeypatch.setattr(requests, "post", post)
    assert client.send_message("가상 격자를 설명해 줘.")[0] == ANSWER
    assert len(posts) == 1 and not searches
    declaration, = posts[0]["tools"]
    if wire == "anthropic":
        assert "type" not in declaration and declaration["name"] == "web_search"
        assert posts[0]["tool_choice"]["type"] == "auto"
    else:
        assert declaration["type"] == "function" and posts[0]["tool_choice"] == "auto"
        assert declaration.get("function", declaration)["name"] == "web_search"
    if wire == "openai_responses":
        assert posts[0]["store"] is False and "reasoning.encrypted_content" in posts[0]["include"]
    fetching = True
    for source in ("fresh", "cache"):
        posts.clear()
        if provider == "openrouter":
            reply = asyncio.run(client.send_message_with_memory(QUESTION, progress_callback=progress.append))
        elif provider == "openai":
            reply = asyncio.run(client.send_message_with_images(QUESTION, [{"dataUrl": "data:image/jpeg;base64," + ENCODED}],
                                                                 progress_callback=progress.append))
        else:
            monkeypatch.setattr(client, "_allows_screen_input", lambda **kw: True)
            frame = ScreenFrame(JPEG, lambda: True)
            reply = asyncio.run(client.send_screen_question(QUESTION, frame, progress_callback=progress.append))
            frame.close()
        assert reply[0] == ANSWER and len(posts) == 2
        assert {"tools", "tool_choice", "parallel_tool_calls", "previous_response_id"}.isdisjoint(posts[1])
        second = str(posts[1])
        assert "grid-0" in second and "opaque-grid" in second and f"SearchContextSource: {source}" in second
        assert searches == ["synthetic tile catalogue"] and progress == ["searching", "thinking"]
        assert client.get_last_token_usage() == {"input_tokens": 7, "output_tokens": 10, "total_tokens": 17}
        if provider == "anthropic":
            assert ENCODED in str(posts[0]) and ENCODED in second
        history = client.get_conversation_history()
        assert QUESTION in str(history[-2]) and history[-1]["content"] == ANSWER
        assert all(token not in str(history) for token in ("[WEB_SEARCH_", "opaque-grid", "grid-0"))


@pytest.mark.parametrize("wire", ["openai_chat", "openai_responses", "anthropic"])
def test_extra_function_calls_receive_a_result_without_executing_twice(wire):
    from unittest.mock import Mock
    from src.ai.http_web_search import search_continuation

    key = "input" if wire == "openai_responses" else "messages"
    payload = {key: [{"role": "user", "content": "합성 도형"}]}
    turn = Mock()
    turn.execute.return_value = "합성 검색 결과"
    followup = search_continuation(payload, _search_reply(wire, 2), wire, turn)
    turn.execute.assert_called_once()
    transcript = followup[key][1:]
    results = (transcript[-1]["content"] if wire == "anthropic" else
               [item for item in transcript if item.get("type") == "function_call_output" or item.get("role") == "tool"])
    assert [next(item[k] for k in ("tool_call_id", "call_id", "tool_use_id") if k in item)
            for item in results] == ["grid-0", "grid-1"]
    assert len(payload[key]) == 1


def test_screen_revoked_after_tool_request_discards_the_query(monkeypatch):
    client = create_llm_client(LLMProviderConfig(provider="anthropic", api_key="synthetic", model_name="synthetic-grid"),
                               settings=structured_settings(web_search_enabled=True, web_search_api_keys={"tavily": "demo"}))
    monkeypatch.setattr(client, "_allows_screen_input", lambda **kw: True)
    frame, posts = ScreenFrame(JPEG, lambda: True), []

    def post(url, **kwargs):
        assert url == client.endpoint
        posts.append(copy.deepcopy(kwargs["json"]))
        if len(posts) == 1:
            frame.close()
            return DummyHTTPResponse(_search_reply(client.wire_format))
        return response(client.wire_format, native_final_reply(ANSWER))

    monkeypatch.setattr(requests, "post", post)
    assert asyncio.run(client.send_screen_question(QUESTION, frame))[0] == ANSWER
    assert len(posts) == 2 and ENCODED in str(posts[0]) and SCREEN_UNAVAILABLE_HINT in str(posts[1])
    assert "tools" not in posts[1] and all(v not in str(posts[1]) for v in (ENCODED, "opaque-grid", "grid-0"))

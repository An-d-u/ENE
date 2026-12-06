"""합성 HTTP 전송으로 Gemini SDK의 화면 권한 및 이력 경계를 검증한다."""

import asyncio
import base64
import io
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from google import genai
from google.genai import types
import httpx
from PIL import Image
import pytest

from src.ai.llm_client import GeminiClient
from src.ai.response_protocol import ImageRequestHTTPError, ProviderRefusalError
from src.core.debug_logging import configure_debug_logging
from src.core.screen_frame import SCREEN_UNAVAILABLE_HINT, ScreenFrame
from tests.structured_response_fixtures import valid_envelope_json


def jpeg():
    buffer = io.BytesIO()
    Image.new("RGB", (3, 2), "navy").save(buffer, format="JPEG")
    return buffer.getvalue()


def response(text, tokens=None):
    data = {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [{"text": text}]}}]}
    if tokens is not None:
        data["usageMetadata"] = {"promptTokenCount": tokens[0], "candidatesTokenCount": tokens[1], "totalTokenCount": sum(tokens)}
    return httpx.Response(200, json=data)


@pytest.fixture
def sdk(monkeypatch):
    requests = []
    real_client = genai.Client
    clients = []

    def make(handler=None):
        def handle(request):
            body = json.loads(request.content)
            requests.append(body)
            if handler:
                return handler(body)
            return response(valid_envelope_json(reply="가상 기호 응답"))

        def create_client(**kwargs):
            options = {**kwargs["http_options"],
                       "client_args": {**kwargs["http_options"].get("client_args", {}),
                                       "transport": httpx.MockTransport(handle)},
                       "retry_options": {"attempts": 3, "initial_delay": 0.001}}
            return real_client(**{**kwargs, "http_options": options})

        monkeypatch.setattr(genai, "Client", create_client)
        monkeypatch.setattr("src.ai.llm_client.build_runtime_system_prompt", lambda **kwargs: "합성 역할 지침")
        client = GeminiClient("synthetic-key", model_name="gemini-synthetic", settings={
            "ui_language": "ko", "tts_language": "ko", "structured_response_mode": "auto",
            "enable_response_analysis": False, "enable_schedule_recognition": False,
            "enable_conversation_promises": False, "enable_ene_goals": False,
            "enable_ene_thoughts": False, "enable_proactive_conversation": False,
            "enable_synthetic_gestures": False, "enable_web_search": False,
        })
        clients.append(client)
        return client, requests

    yield make
    for client in clients:
        client.client.close()


def search_client(sdk, handle, monkeypatch, search=None):
    from src.ai.search_tool import SearchResponse, SearchResult, TavilySearchProvider

    def local_search(_provider, query):
        if search:
            search(query.query)
        return SearchResponse(query.query, "tavily", [SearchResult("합성 자료", "https://example.org/sample")])

    monkeypatch.setattr(TavilySearchProvider, "search", local_search)
    client, requests = sdk(handle)
    client.settings.update(web_search_enabled=True, web_search_auto_enabled=True,
                           web_search_api_keys={"tavily": "synthetic-key"})
    return client, requests


def gemini_tool_response(finish="STOP"):
    return httpx.Response(200, json={"candidates": [{"finishReason": finish, "content": {
        "role": "model", "parts": [{"thoughtSignature": "YWJj", "functionCall": {
            "name": "web_search", "id": "search-1", "args": {"query": "synthetic prism"}}}]}}],
        "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 4, "totalTokenCount": 11}})


@pytest.mark.parametrize("entry", ["direct", "memory", "images", "screen"])
def test_function_search_uses_one_or_two_sdk_requests_and_commits_only_visible_history(sdk, monkeypatch, entry):
    lookups, progress = [], []
    def handle(body):
        if len(requests) in (2, 4):
            data = gemini_tool_response().json()
            data["candidates"][0]["content"]["parts"].append({"functionCall": {
                "id": "search-2", "name": "web_search", "args": {"query": "second prism"}}})
            return httpx.Response(200, json=data)
        return response(valid_envelope_json(reply="합성 결과"), (3, 2))

    client, requests = search_client(sdk, handle, monkeypatch, lookups.append)
    def send():
        if entry == "direct":
            return client.send_message("합성 질문")
        if entry == "memory":
            return asyncio.run(client.send_message_with_memory("합성 질문", progress_callback=progress.append))
        if entry == "images":
            url = "data:image/jpeg;base64," + base64.b64encode(jpeg()).decode()
            return asyncio.run(client.send_message_with_images("합성 질문", [{"dataUrl": url}], progress_callback=progress.append))
        return asyncio.run(client.send_screen_question("합성 질문", ScreenFrame(jpeg(), lambda: True), progress_callback=progress.append))

    assert send()[0] == "합성 결과" and len(requests) == 1
    assert send()[0] == "합성 결과" and len(requests) == 3
    for body in requests[:2]:
        declarations, = body["tools"]
        function, = declarations["functionDeclarations"]
        assert declarations.keys() == {"functionDeclarations"} and function["name"] == "web_search"
        assert body["toolConfig"]["functionCallingConfig"]["mode"] == "AUTO"
    final = requests[2]
    assert "tools" not in final and "toolConfig" not in final
    assert final["generationConfig"]["responseMimeType"] == "application/json"
    model, result = final["contents"][-2:]
    assert model["parts"][0]["thoughtSignature"] == "YWJj"
    answer = result["parts"][0]["functionResponse"]
    assert (answer["name"], answer["id"]) == ("web_search", "search-1")
    assert "[WEB_SEARCH_RESULTS]" in str(answer["response"])
    second = result["parts"][1]["functionResponse"]
    assert second["id"] == "search-2" and "search_round_limit" in str(second["response"])
    assert lookups == ["synthetic prism"]
    if entry != "direct":
        assert progress == ["searching", "thinking"]
    assert client.get_last_token_usage() == {"input_tokens": 10, "output_tokens": 6, "total_tokens": 16}
    for curated in (False, True):
        history = client.chat.get_history(curated=curated)
        assert len(history) == 4
        assert [h.parts[-1].text for h in history] == ["합성 질문", "합성 결과"] * 2
        assert all(not p.function_call and not p.function_response for h in history for p in h.parts)
        assert bool(history[-2].parts[0].inline_data) == (entry == "images")
    if entry == "memory":
        assert send()[0] == "합성 결과" and len(requests) == 5
        assert lookups == ["synthetic prism"] and progress == ["searching", "thinking"]
        assert not any(part.get("functionCall") or part.get("functionResponse")
                       for turn in requests[3]["contents"] for part in turn["parts"])


@pytest.mark.parametrize("revoke", ["model", "search", "serialize"])
def test_revoking_screen_before_tool_or_final_strips_the_entire_screen_exchange(sdk, monkeypatch, revoke):
    allowed, lookups = [True], []
    def handle(body):
        if len(requests) == 1:
            if revoke == "model":
                allowed[0] = False
            return gemini_tool_response()
        return response(valid_envelope_json())
    def lookup(query):
        lookups.append(query)
        if revoke == "search":
            allowed[0] = False

    client, requests = search_client(sdk, handle, monkeypatch, lookup)
    if revoke == "serialize":
        from_bytes = types.Part.from_bytes
        def serialize(**kwargs):
            part = from_bytes(**kwargs)
            if requests:
                allowed[0] = False
            return part
        monkeypatch.setattr(types.Part, "from_bytes", staticmethod(serialize))
    asyncio.run(client.send_screen_question("합성 질문", ScreenFrame(jpeg(), lambda: allowed[0])))
    assert len(requests) == 2 and lookups == ([] if revoke == "model" else ["synthetic prism"])
    final = json.dumps(requests[1], ensure_ascii=False)
    assert SCREEN_UNAVAILABLE_HINT in final
    assert not any(marker in final for marker in ("inlineData", "functionCall", "functionResponse", "YWJj", "synthetic prism"))


@pytest.mark.parametrize("revoke", ["initial", "decision", "search"])
def test_screen_rejecting_functions_checks_permission_during_fallback(sdk, monkeypatch, revoke):
    allowed, lookups, decisions = [True], [], []
    def handle(body):
        if "tools" in body:
            if revoke == "initial":
                allowed[0] = False
            return httpx.Response(400, json={"error": {"code": 400, "message": "Tools and JSON schema cannot be combined."}})
        if body["generationConfig"].get("temperature") == 0:
            decisions.append(body)
            if revoke == "decision":
                allowed[0] = False
            return response('{"should_search":true,"query":"synthetic fallback","reason":"synthetic"}')
        return response(valid_envelope_json())

    def search(query):
        lookups.append(query)
        allowed[0] = False
    client, requests = search_client(sdk, handle, monkeypatch, search)
    asyncio.run(client.send_screen_question("합성 입력", ScreenFrame(jpeg(), lambda: allowed[0])))
    assert len(decisions) == int(revoke != "initial")
    assert lookups == (["synthetic fallback"] if revoke == "search" else [])
    final = json.dumps(requests[-1], ensure_ascii=False)
    assert SCREEN_UNAVAILABLE_HINT in final
    assert all(x not in final for x in ("inlineData", "synthetic fallback", "[WEB_SEARCH_"))


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "SAFETY"])
def test_incomplete_or_blocked_function_calls_never_search(sdk, monkeypatch, finish):
    lookups = []
    def handle(body):
        return gemini_tool_response(finish) if len(requests) == 1 else response(valid_envelope_json())
    client, requests = search_client(sdk, handle, monkeypatch, lookups.append)
    if finish == "SAFETY":
        with pytest.raises(ProviderRefusalError):
            client.send_message("합성 입력")
    else:
        assert client.send_message("합성 입력")[0]
    assert not lookups
    assert all("tools" not in body for body in requests[1:])


@pytest.mark.parametrize("unsupported", [
    "Function calling and response_mime_type application/json cannot be used together.",
    "Function calling is not supported for this model.", None,
])
def test_explicit_combination_rejection_keeps_schema_and_caches_the_decision_path(sdk, monkeypatch, unsupported):
    def handle(body):
        if "tools" in body:
            return httpx.Response(400, json={"error": {"code": 400, "message": unsupported}})
        if body["generationConfig"].get("temperature") == 0:
            return response('{"should_search":false,"query":"","reason":"synthetic"}', (2, 1))
        return response(valid_envelope_json(), (3, 2))

    client, requests = search_client(sdk, handle, monkeypatch)
    if unsupported is None:
        client.model_name = "gemini-2.5-flash"
    for _ in range(2):
        assert client.send_message("가상 대화")[0]
        assert client.get_last_token_usage() == {"input_tokens": 5, "output_tokens": 3, "total_tokens": 8}
    assert ["tools" in body for body in requests] == ([True] if unsupported else []) + [False] * 4
    for body in requests[-4::2]:
        assert body["generationConfig"]["temperature"] == 0
        assert "합성 역할 지침" not in str(body["systemInstruction"])
    for body in requests[-3::2]:
        assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert len(client.chat.get_history()) == 4


def test_screen_question_only_sends_jpeg_once_and_preserves_user_turn(sdk, monkeypatch, tmp_path):
    client, requests = sdk()
    pixels = jpeg()
    marker = base64.urlsafe_b64encode(pixels).decode("ascii")
    context_ready = False

    async def memory(query, **kwargs):
        nonlocal context_ready
        assert query == "가상 격자"
        assert kwargs["memory_request_id"] == "synthetic-turn"
        context_ready = True
        return "합성 도형 문맥"

    monkeypatch.setattr(client, "_build_memory_context", memory)
    configure_debug_logging({"debug_mode": True}, root=tmp_path)
    try:
        client.send_message("가상의 이전 질문")
        result = asyncio.run(client.send_screen_question(
            "가상 격자", ScreenFrame(pixels, lambda: context_ready), latest_user_message="가상 격자",
            request_device="pc", memory_request_id="synthetic-turn",
        ))
        assert len(result) == 11 and result[0] == "가상 기호 응답"
        question = requests[1]
        assert question["contents"][0]["parts"] == [{"text": "가상의 이전 질문"}]
        instruction = question["systemInstruction"]["parts"][0]["text"]
        assert instruction.startswith("합성 역할 지침") and "visual_summary" in instruction
        parts = question["contents"][-1]["parts"]
        attachments = [p["inlineData"] for p in parts if "inlineData" in p]
        assert len(attachments) == 1
        assert types.Blob.model_validate(attachments[0]).mime_type == "image/jpeg"
        assert attachments[0]["data"] == marker
        assert "합성 도형 문맥" in parts[-1]["text"] and "PC" in parts[-1]["text"]
        for curated in (True, False):
            history = client.chat.get_history(curated=curated)
            assert history[-2].parts[0].text == "가상 격자"
            assert len(history[-2].parts) == 1
        client.send_message("가상의 다음 질문")
        assert marker not in json.dumps(requests[-1])
        assert client.rollback_last_assistant_turn()
        assert client.rollback_last_assistant_turn()
        client.send_message("가상 격자")
        assert marker not in json.dumps(requests[-1])
    finally:
        configure_debug_logging({}, root=tmp_path)
    logs = list((tmp_path / "log").glob("*.jsonl"))
    assert logs
    for log in logs:
        text = log.read_text(encoding="utf-8")
        assert marker not in text and base64.b64encode(pixels).decode("ascii") not in text


def test_screen_regeneration_checks_revoked_guard_and_sends_hint(sdk):
    available = True
    calls = 0

    def handle(body):
        nonlocal available, calls
        calls += 1
        if calls == 1:
            available = False
            return response("형식 오류")
        return response(valid_envelope_json())

    client, requests = sdk(handle)
    result = asyncio.run(client.send_screen_question("합성 재시도", ScreenFrame(jpeg(), lambda: available)))
    assert result[0] and calls == 2
    assert "inlineData" in requests[0]["contents"][-1]["parts"][0]
    assert "inlineData" not in str(requests[1])
    assert SCREEN_UNAVAILABLE_HINT in requests[1]["contents"][-1]["parts"][0]["text"]
    assert SCREEN_UNAVAILABLE_HINT not in str(client.get_conversation_history())


def test_gemini_keeps_visual_summary_separate_from_visible_history(sdk):
    marker = "합성 도형은 왼쪽에 있다."
    body = json.loads(valid_envelope_json())
    body["visual_summary"] = marker
    client, requests = sdk(lambda _: response(json.dumps(body)))
    result = asyncio.run(client.send_screen_question("도형", ScreenFrame(jpeg(), lambda: True)))
    assert len(requests) == 1 and marker not in str(result)
    assert client.get_last_response_delivery_metadata().visual_summary.endswith(marker)
    assert marker not in str(client.get_conversation_history())


def test_missing_screen_preserves_the_prior_manual_attachment(sdk):
    client, requests = sdk()
    manual = io.BytesIO()
    Image.new("RGB", (2, 2), "green").save(manual, format="PNG")
    url = "data:image/png;base64," + base64.b64encode(manual.getvalue()).decode("ascii")
    asyncio.run(client.send_message_with_images("가상 파일", [{"dataUrl": url}]))
    asyncio.run(client.send_screen_question("빈 장면", None))
    client.send_message("가상 후속 입력")
    assert len(requests) == 3
    for body in requests:
        attachments = [part["inlineData"] for turn in body["contents"] for part in turn["parts"]
                       if "inlineData" in part]
        assert len(attachments) == 1
        assert types.Blob.model_validate(attachments[0]).mime_type == "image/png"
        assert base64.urlsafe_b64decode(attachments[0]["data"]) == manual.getvalue()
    assert SCREEN_UNAVAILABLE_HINT in requests[1]["contents"][-1]["parts"][-1]["text"]
    assert SCREEN_UNAVAILABLE_HINT not in str(requests[2])


def test_screen_http_errors_do_not_replay_serialized_pixels(sdk):
    def unavailable(body):
        return httpx.Response(503, json={"error": {"code": 503, "message": "합성 오류"}})

    client, requests = sdk(unavailable)
    with pytest.raises(genai.errors.ServerError):
        asyncio.run(client.send_screen_question("합성 사각형", ScreenFrame(jpeg(), lambda: True)))
    assert len(requests) == 1
    assert not client.get_conversation_history()


@pytest.mark.parametrize("status", [307, 308])
@pytest.mark.parametrize("observation", [False, True])
def test_screen_redirects_stop_at_the_original_request(sdk, status, observation):
    def redirect(body):
        if len(requests) == 1:
            return httpx.Response(status, headers={"Location": "https://example.invalid/synthetic-route"})
        return response(valid_envelope_json())

    client, requests = sdk(redirect)
    frame = ScreenFrame(jpeg(), lambda: True)
    if observation:
        assert client.observe_screen_once("합성 표식", frame) == ""
    else:
        with pytest.raises(genai.errors.APIError) as error:
            asyncio.run(client.send_screen_question("합성 표식", frame))
        assert error.value.code == status
    assert len(requests) == 1 and not client.get_conversation_history()


def test_observation_is_stateless_while_user_request_runs(sdk):
    started, release = Event(), Event()
    raw = '{"speak":false}'

    def handle(body):
        turn = body["contents"][-1]["parts"]
        if any(part.get("text") == "가상 관찰" for part in turn):
            started.set()
            assert release.wait(5)
            return response(raw)
        return response(valid_envelope_json(reply="가상 대화 응답"))

    client, requests = sdk(handle)
    frame = ScreenFrame(jpeg(), lambda: True)
    with ThreadPoolExecutor() as pool:
        observation = pool.submit(client.observe_screen_once, "가상 관찰", frame)
        try:
            assert started.wait(5)
            assert client.send_message("가상 도형 질문")[0] == "가상 대화 응답"
            history = client.get_conversation_history()
            diagnostics = client.get_last_response_diagnostics()
        finally:
            release.set()
        assert observation.result(timeout=5) == raw
    assert client.get_conversation_history() == history
    assert client.get_last_response_diagnostics() == diagnostics
    assert len(requests[0]["contents"]) == 1
    assert "inlineData" in str(requests[0]) and "systemInstruction" not in requests[0]
    assert "가상 관찰" not in str(requests[1]) and "inlineData" not in str(requests[1])
    frame.close()
    assert client.observe_screen_once("가상 관찰", frame) == ""
    assert len(requests) == 2


@pytest.mark.parametrize("after_search", [False, True])
def test_manual_image_exposes_http_reason_without_reflected_image_or_credentials(sdk, monkeypatch, tmp_path, after_search):
    fragments = []
    def reject(body):
        if after_search and "tools" in body:
            return gemini_tool_response()
        data = next(p["inlineData"]["data"] for h in body["contents"] for p in h["parts"] if "inlineData" in p)
        fragments.append(data[12:36])
        message = f"합성 격자 크기를 확인하세요. {fragments[-1]} Bearer sample:user-secret"
        return httpx.Response(422, json={"error": {"code": 422, "message": message}})

    client, calls = search_client(sdk, reject, monkeypatch) if after_search else sdk(reject)
    image = {"dataUrl": "data:image/jpeg;base64," + base64.b64encode(jpeg()).decode()}
    configure_debug_logging({"debug_mode": True}, root=tmp_path)
    try:
        with pytest.raises(ImageRequestHTTPError) as error:
            asyncio.run(client.send_message_with_images("가상의 격자를 읽어 줘.", [image]))
    finally:
        configure_debug_logging({"debug_mode": False}, root=tmp_path)
    public = error.value.public_message()
    logged = next(tmp_path.rglob("*.jsonl")).read_text("utf-8")
    assert len(calls) == 1 + after_search and public.startswith("image_request_error:HTTP 422")
    assert all("합성 격자 크기" in text and fragments[0] not in text and "user-secret" not in text
               for text in (public, logged))

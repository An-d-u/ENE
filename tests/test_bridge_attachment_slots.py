import base64
import json
from io import BytesIO

import pytest
import requests
from PIL import Image
from PyQt6.QtCore import QEvent

from src.ai.llm_provider import LLMProviderConfig, create_llm_client
from src.core.bridge import WebBridge
from src.core.bridge_mixins import chat_flow
from src.core.bridge_workers import AIWorker
from src.core.i18n import get_i18n
from tests.http_structured_fixtures import DummyHTTPResponse, structured_settings


JS_CALLABLE_BRIDGE_METHODS = {
    "delete_message_attachment",
    "delete_promise_reminder",
    "edit_last_user_message",
    "get_live2d_parameter_overrides",
    "get_mood_snapshot_json",
    "get_obs_tree_json",
    "increment_head_pat_count_from_js",
    "open_settings_dialog",
    "open_settings_dialog_section",
    "preview_attachments",
    "refresh_obs_tree",
    "request_goal_items",
    "request_promise_items",
    "reroll_last_response",
    "save_chat_panel_height",
    "save_live2d_parameter_overrides",
    "send_to_ai",
    "send_to_ai_with_attachments",
    "set_obs_file_checked",
    "summarize_now",
    "toggle_obs_panel",
}


def _qwebchannel_method_names(bridge: WebBridge) -> set[str]:
    meta = bridge.metaObject()
    return {
        bytes(meta.method(index).name()).decode("utf-8")
        for index in range(meta.methodCount())
    }


def test_attachment_send_slot_is_exposed_to_qwebchannel(bridge):
    meta = bridge.metaObject()

    assert meta.indexOfMethod(b"send_to_ai_with_attachments(QString,QString)") >= 0


def _tile_attachment():
    image = BytesIO()
    Image.new("RGB", (4, 3)).save(image, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(image.getvalue()).decode("ascii")
    return {"id": "tile-1", "name": "tile.png", "type": "image/png", "dataUrl": data_url}


def test_attachment_preview_and_send_recover_after_invalid_preview_and_unavailable_client(bridge):
    attachment = _tile_attachment()
    payload = json.dumps([attachment])
    previews = []
    bridge.attachment_preview_ready.connect(lambda raw: previews.append(json.loads(raw)))
    bridge.preview_attachments("{")
    bridge.preview_attachments(payload)
    invalid, recovered = previews
    assert invalid == []
    item, = recovered
    assert (item["id"], item["status"], item["width"], item["height"]) == ("tile-1", "ready", 4, 3)
    assert item["tokenEstimate"] > 0

    notices = []
    bridge.message_received.connect(lambda text, *_: notices.append(text))
    client, bridge.llm_client = bridge.llm_client, None
    message = "합성 타일의 색상표"
    bridge.send_to_ai_with_attachments(message, payload)
    assert len(notices) == 1 and notices[0]
    assert json.loads(bridge.get_companion_chat_state())["messages"] == []

    bridge.llm_client = client
    admission = bridge.send_to_ai_with_attachments(message, payload)
    assert admission.state == "accepted"
    record, = json.loads(bridge.get_companion_chat_state())["messages"]
    assert (record["id"], record["text"]) == (admission.message_id, message)
    sent, = record["attachments"]
    assert {key: sent[key] for key in attachment} == attachment


_TEST_CREDENTIAL = "synthetic-tile-credential"


@pytest.fixture
def custom_api_bridge(offline_chat_bridge, monkeypatch):
    bridge = offline_chat_bridge
    monkeypatch.setattr(get_i18n(), "language", "ko")
    bridge.llm_client = create_llm_client(
        LLMProviderConfig(provider="custom_api", model_name="synthetic-canvas", api_key=_TEST_CREDENTIAL),
        settings=structured_settings(custom_api_format="openai_compatible", custom_api_url="https://example.invalid/v1"),
    )
    monkeypatch.setattr(chat_flow, "AIWorker", AIWorker)
    return bridge


@pytest.mark.parametrize(("status", "notice", "extensions"), [
    (422, "이미지 첨부", "py json csv log"), (401, "인증", "js ts tsx jsx"),
    (403, "권한", "yaml yml toml xml"), (429, "한도", "sql html css sh"),
    (503, "서버 오류", "bat ini c cpp"), (404, "API 요청", "h rs go java"),
])
def test_custom_api_receives_mixed_attachments_and_reports_http_cause(
    custom_api_bridge, qt_application, monkeypatch, status, notice, extensions,
):
    bridge = custom_api_bridge
    received = []
    reason = "합성 캔버스에서 보낸 진단 문장입니다."

    def post(url, *, json, **kwargs):
        received.append(json["messages"][-1]["content"])
        return DummyHTTPResponse({"error": {"message": reason}}, status_code=status)

    monkeypatch.setattr(requests, "post", post)
    snippets = {"xml": "<tile/>", "html": "<p>tile</p>", "csv": "x,y\r\n7,9", "json": '{"tile":4}'}
    samples = {f"tile.{ext.upper()}": f"    {snippets.get(ext, 'tile_' + ext)}  \r\n" for ext in extensions.split()}
    attachments = [
        {"id": name, "name": name, "type": "", "dataUrl": "data:;base64," + base64.b64encode(text.encode()).decode("ascii")}
        for name, text in samples.items()
    ]
    attachments.append(_tile_attachment())
    admission = bridge.send_to_ai_with_attachments("합성 타일과 배치 파일", json.dumps(attachments))
    assert admission.state == "accepted"
    assert bridge.worker.wait(5000)
    qt_application.sendPostedEvents(None, QEvent.Type.MetaCall)

    content, = received
    text = "\n".join(part["text"] for part in content if part["type"] == "text")
    assert all(sample in text for sample in samples.values())
    assert any(part["type"] == "image_url" and part["image_url"]["url"].startswith("data:image/") for part in content)
    assistant = json.loads(bridge.get_companion_chat_state())["messages"][-1]
    assert assistant["role"] == "assistant" and reason in assistant["text"] and notice in assistant["text"]
    shared = bridge.chat_state.public_transcript.capture().messages[-1]
    assert shared.id == assistant["id"] and f"HTTP {status}" in shared.text and notice in shared.text
    assert reason not in shared.text


@pytest.mark.parametrize(("status", "language", "notice"), [
    (400, "ko", "대화 요청"), (413, "ko", "대화 요청"), (415, "en", "chat request"), (422, "ja", "チャット"),
    (401, "ko", "인증"), (403, "ko", "권한"), (404, "ko", "모델"), (429, "ko", "한도"),
    (503, "ko", "서버 오류"), (418, "ko", "API 요청에 실패"),
])
def test_text_http_error_shows_cause_and_keeps_provider_detail_on_pc(
    custom_api_bridge, qt_application, monkeypatch, status, language, notice,
):
    bridge = custom_api_bridge
    monkeypatch.setattr(get_i18n(), "language", language)
    detail = "합성 도형 진단입니다."
    raw_field = "합성 비공개 로그 필드"
    response = DummyHTTPResponse(
        {"error": {"message": f"{detail} {_TEST_CREDENTIAL}", "input": raw_field}}, status_code=status,
    )
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: response)

    assert bridge.send_to_ai("합성 격자에 칸을 추가합니다.").state == "accepted"
    assert bridge.worker.wait(5000)
    qt_application.sendPostedEvents(None, QEvent.Type.MetaCall)

    pc = json.loads(bridge.get_companion_chat_state())["messages"][-1]
    shared = bridge.chat_state.public_transcript.capture().messages[-1]
    assert pc["id"] == shared.id and shared.role == "assistant"
    assert f"HTTP {status}" in shared.text and notice in shared.text and "이미지" not in shared.text
    if status == 404:
        assert "경로" in shared.text
    assert pc["text"].startswith(shared.text) and detail in pc["text"]
    assert detail not in shared.text and _TEST_CREDENTIAL not in pc["text"] and raw_field not in pc["text"]


def test_manual_summary_slot_is_exposed_to_qwebchannel(bridge):
    meta = bridge.metaObject()

    assert meta.indexOfMethod(b"summarize_now()") >= 0


def test_live2d_parameter_slots_are_exposed_with_exact_qwebchannel_signatures(bridge):
    meta = bridge.metaObject()

    assert meta.indexOfMethod(b"get_live2d_parameter_overrides(QString)") >= 0
    assert meta.indexOfMethod(b"save_live2d_parameter_overrides(QString,QString)") >= 0


def test_js_callable_bridge_methods_are_exposed_to_qwebchannel(bridge):
    exposed_methods = _qwebchannel_method_names(bridge)

    assert sorted(JS_CALLABLE_BRIDGE_METHODS - exposed_methods) == []

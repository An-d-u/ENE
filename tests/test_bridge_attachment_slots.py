import base64
import json
from io import BytesIO

import requests
from PIL import Image
from PyQt6.QtCore import QEvent

from src.ai.llm_provider import LLMProviderConfig, create_llm_client
from src.core.bridge import WebBridge
from src.core.bridge_mixins import chat_flow
from src.core.bridge_workers import AIWorker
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


def test_custom_api_receives_mixed_attachments_and_shows_rejection_in_chat(offline_chat_bridge, qt_application, monkeypatch):
    bridge = offline_chat_bridge
    bridge.llm_client = create_llm_client(
        LLMProviderConfig(provider="custom_api", model_name="synthetic-canvas", api_key="synthetic"),
        settings=structured_settings(custom_api_format="openai_compatible", custom_api_url="https://example.invalid/v1"),
    )
    monkeypatch.setattr(chat_flow, "AIWorker", AIWorker)
    received = []
    reason = "합성 캔버스 서버는 가로 8픽셀 이상의 타일을 받습니다."

    def post(url, *, json, **kwargs):
        received.append(json["messages"][-1]["content"])
        return DummyHTTPResponse({"error": {"message": reason}}, status_code=422)

    monkeypatch.setattr(requests, "post", post)
    samples = {
        "tiles.PY": "    tile_count = 4  \n", "layout.json": '{"shape":"hexagon"}',
        "grid.csv": "x,y\r\n7,9\r\n", "draw.log": "tile rendered #17",
    }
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
    assert assistant["role"] == "assistant" and reason in assistant["text"] and "422" in assistant["text"]
    shared = bridge.chat_state.public_transcript.capture().messages[-1]
    assert shared.id == assistant["id"] and "422" in shared.text and reason not in shared.text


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

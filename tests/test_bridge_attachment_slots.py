import base64
import json
from io import BytesIO

from PIL import Image

from src.core.bridge import WebBridge
from tests.test_companion_bridge_transcript import bridge  # noqa: F401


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


def test_attachment_send_slot_is_exposed_to_qwebchannel():
    bridge = WebBridge()
    meta = bridge.metaObject()

    assert meta.indexOfMethod(b"send_to_ai_with_attachments(QString,QString)") >= 0


def test_attachment_preview_and_send_recover_after_invalid_preview_and_unavailable_client(bridge):
    image = BytesIO()
    Image.new("RGB", (4, 3)).save(image, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(image.getvalue()).decode("ascii")
    attachment = {"id": "tile-1", "name": "tile.png", "type": "image/png", "dataUrl": data_url}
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


def test_manual_summary_slot_is_exposed_to_qwebchannel():
    bridge = WebBridge()
    meta = bridge.metaObject()

    assert meta.indexOfMethod(b"summarize_now()") >= 0


def test_live2d_parameter_slots_are_exposed_with_exact_qwebchannel_signatures():
    bridge = WebBridge()
    meta = bridge.metaObject()

    assert meta.indexOfMethod(b"get_live2d_parameter_overrides(QString)") >= 0
    assert meta.indexOfMethod(b"save_live2d_parameter_overrides(QString,QString)") >= 0


def test_js_callable_bridge_methods_are_exposed_to_qwebchannel():
    bridge = WebBridge()
    exposed_methods = _qwebchannel_method_names(bridge)

    assert sorted(JS_CALLABLE_BRIDGE_METHODS - exposed_methods) == []

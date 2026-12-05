from pathlib import Path
import re

from tests.test_chat_dom_runtime import run_dom_case


ROOT = Path(__file__).resolve().parents[1]
INDEX_PATH = ROOT / "assets" / "web" / "index.html"
SCRIPT_PATH = ROOT / "assets" / "web" / "script.js"
SETTINGS_BEHAVIOR_TAB_PATH = ROOT / "src" / "ui" / "settings_tabs" / "behavior_tab.py"
SELECT_TEXT_FILE = """
const picker = document.getElementById('image-input');
async function selectTextFile(name) {
    const requested = new Promise(resolve => {
        bridge.preview_attachments = raw => resolve(JSON.parse(raw));
    });
    picker.files = [new File(['ABC'], name, {type: 'text/plain'})];
    picker.dispatchEvent({type: 'change'});
    return requested;
}
"""


def _script_text() -> str:
    html = INDEX_PATH.read_text(encoding="utf-8-sig")
    script_paths = re.findall(r'<script src="([^"]+\.js)"></script>', html)
    runtime_paths = [
        path for path in script_paths
        if not path.startswith("lib/") and not path.startswith("qrc:")
    ]
    if runtime_paths:
        return "\n".join((INDEX_PATH.parent / path).read_text(encoding="utf-8-sig") for path in runtime_paths)
    return SCRIPT_PATH.read_text(encoding="utf-8-sig")


def test_attachment_input_accepts_documents_and_images():
    html = INDEX_PATH.read_text(encoding="utf-8-sig")
    assert 'accept="image/*,.txt,.md,.pdf,.docx"' in html


def test_attachment_button_uses_svg_icon_instead_of_emoji():
    html = INDEX_PATH.read_text(encoding="utf-8-sig")
    assert 'id="attach-button"' in html
    assert 'class="lucide-icon"' in html
    assert "aria-label=\"파일 첨부\"" in html
    assert "📎" not in html


def test_selected_attachment_survives_rejection_and_is_sent_with_the_edited_draft():
    result = run_dom_case(SELECT_TEXT_FILE + """
const preview = document.getElementById('image-preview-container');
const input = document.getElementById('chat-input');
const send = document.getElementById('send-button');
await selectTextFile('tiles.txt');
const [keep, removed] = await selectTextFile('spare.txt');
preview.querySelectorAll('button')[1].click();
bridge.attachment_preview_ready.emit(JSON.stringify([
    {id: removed.id, tokenEstimate: 99}, {id: keep.id, tokenEstimate: 17}
]));
input.value = '합성 도형 초안';
send.click();
const pending = send.disabled;
send.click();
const attempts = calls.length;
calls[0].callback({state: 'rejected', code: 'busy'});
const recovered = [input.value, preview.textContent, send.disabled];
input.value = '합성 도형 수정본';
input.dispatchEvent({type: 'input'});
send.click();
calls[1].callback({state: 'accepted'});
result = {keep, pending, attempts, recovered, cleared: [input.value, preview.textContent],
    requests: calls.map(call => call.payload)};
""", "--chat-input")
    preview = result["keep"]
    assert preview["id"]
    assert preview["name"] == "tiles.txt"
    assert preview["type"] == "text/plain"
    assert preview["dataUrl"] == "data:text/plain;base64,QUJD"
    assert result["pending"] and result["attempts"] == 1
    draft, visible, disabled = result["recovered"]
    assert (draft, disabled) == ("합성 도형 초안", False)
    assert "tiles.txt" in visible and "17" in visible and "spare.txt" not in visible
    first, retry = result["requests"]
    assert [first["text"], retry["text"]] == ["합성 도형 초안", "합성 도형 수정본"]
    assert first["request_id"] != retry["request_id"]
    for request in (first, retry):
        assert len(request["attachments"]) == 1
        attachment = request["attachments"][0]
        for field in ("id", "name", "type", "dataUrl"):
            assert attachment[field] == preview[field]
        assert attachment["category"] == "document"
        assert attachment["messageId"]
    assert result["cleared"] == ["", ""]


def test_attachment_without_text_reaches_legacy_bridge():
    result = run_dom_case(SELECT_TEXT_FILE + """
const [selected] = await selectTextFile('shapes.txt');
const delivered = new Promise(resolve => {
    bridge.send_to_ai_with_attachments = (text, raw) => resolve([text, JSON.parse(raw)]);
});
document.getElementById('send-button').click();
result = {selected, delivered: await delivered};
""", "--chat-input", "--legacy-bridge")
    text, attachments = result["delivered"]
    assert text == ""
    assert len(attachments) == 1
    assert attachments[0]["id"] == result["selected"]["id"]
    assert attachments[0]["name"] == "shapes.txt"
    assert attachments[0]["dataUrl"] == "data:text/plain;base64,QUJD"


def test_attachment_delete_confirm_markup_exists():
    html = INDEX_PATH.read_text(encoding="utf-8-sig")
    assert 'id="attachment-delete-confirm-overlay"' in html
    assert 'id="attachment-delete-confirm-body"' in html
    assert 'id="attachment-delete-confirm-no"' in html
    assert 'id="attachment-delete-confirm-yes"' in html


def test_image_lightbox_markup_exists():
    html = INDEX_PATH.read_text(encoding="utf-8-sig")
    assert 'id="image-lightbox-overlay"' in html
    assert 'id="image-lightbox-image"' in html
    assert 'id="image-lightbox-close"' in html


def test_script_uses_svg_reroll_icon_instead_of_unicode():
    script = _script_text()
    assert "createLucideIcon('rotate-ccw')" in script
    assert "textContent = '⟲'" not in script


def test_script_contains_token_usage_bubble_hooks():
    script = _script_text()
    assert "window.setTokenUsageBubbleEnabled" in script
    assert "showTokenUsageBubble" in script
    assert "window.pyBridge.token_usage_ready.connect" in script


def test_script_contains_message_time_helpers_and_meta_rail():
    script = _script_text()
    assert "function formatMessageTime" in script
    assert "function ensureMessageMetaRail" in script
    assert "className = 'message-time'" in script


def test_script_persists_message_timestamp_for_meta_rail_refresh():
    script = _script_text()
    assert "messageDiv.dataset.messageTimestamp" in script
    assert "rail.dataset.timestamp" in script
    assert "lastAssistantMessageEl.dataset.messageTimestamp" in script
    assert "lastUserMessageEl.dataset.messageTimestamp" in script


def test_html_and_settings_include_token_usage_ui():
    html = INDEX_PATH.read_text(encoding="utf-8-sig")
    settings_behavior_tab = SETTINGS_BEHAVIOR_TAB_PATH.read_text(encoding="utf-8-sig")

    assert 'id="token-usage-bubble"' in html
    assert "대화 토큰 확인" in settings_behavior_tab


def test_loading_indicator_uses_plain_typing_row_and_reparents_only_while_pending():
    html = INDEX_PATH.read_text(encoding="utf-8-sig")
    script = _script_text()

    assert 'id="loading-indicator" class="message assistant"' in html
    assert 'class="message-bubble typing-bubble"' not in html
    assert "chatMessages.appendChild(loadingIndicator);" in script
    assert "loadingIndicatorAnchor.insertBefore(loadingIndicator, imagePreviewContainer);" in script

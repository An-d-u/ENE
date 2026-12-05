from tests.chat_dom import run_dom_case


SELECT_TEXT_FILE = """
const picker = document.getElementById('image-input');
async function selectTextFile(name, type = 'text/plain') {
    const requested = new Promise(resolve => {
        bridge.preview_attachments = raw => resolve(JSON.parse(raw));
    });
    picker.files = [new File(['ABC'], name, {type})];
    picker.dispatchEvent({type: 'change'});
    return requested;
}
"""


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
const [selected] = await selectTextFile('shapes.XML', 'image/svg+xml');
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
    assert attachments[0]["name"] == "shapes.XML" and attachments[0]["category"] == "document"
    assert attachments[0]["type"] == result["selected"]["type"] == "application/xml"
    assert attachments[0]["dataUrl"] == "data:image/svg+xml;base64,QUJD"

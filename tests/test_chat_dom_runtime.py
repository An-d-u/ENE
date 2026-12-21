"""실제 PC 채팅 런타임을 연결해 생성 표시 순서와 연속 재생성을 검증한다."""

from tests.chat_dom import run_dom_case


def test_capture_retry_dialog_waits_for_explicit_choice_and_preserves_edit_on_dismiss():
    result = run_dom_case("""
currentUiStrings.summaryConfirm = {yes:'예', no:'아니오'};
currentUiStrings.sceneRetry = {title:'이미지 재전송', body:'합성 선택 안내'};
currentUiStrings.thoughts.close = '닫기';
bridge.can_retry_screen = callback => callback(true);
bridge.edit_companion_message = bridge.reroll_companion_message;
const runtime = window.eneCompanionChat;
const head = {server_epoch:'epoch', conversation_id:'conversation', conversation_revision:2, event_seq:2};
runtime.applySnapshot({...head, messages:[
    {id:'u', role:'user', text:'합성 요청', displayed_at:'2099-01-01T00:00:00Z'},
    {id:'a', role:'assistant', text:'합성 답변', displayed_at:'2099-01-01T00:00:01Z'}]});
await new Promise(resolve => setTimeout(resolve, 0));
const dialog = () => document.querySelector('.scene-retry-dialog');
chatMessages.querySelector('.message-reroll-btn').click();
if (!dialog()) { result = 'missing dialog'; return; }
const before = calls.length;
dialog().querySelector('.scene-retry-yes').click();
const reuse = calls[0].payload;
calls[0].callback({state:'completed'});
const user = chatMessages.querySelector('.user');
openInlineEdit(user);
const draft = user.querySelector('.inline-edit-input');
draft.value = '합성 수정본';
user.querySelector('.inline-edit-save').click();
dialog().close();
const cancelled = calls.length === 1 && draft.isConnected && !isRequestPending;
user.querySelector('.inline-edit-save').click();
dialog().querySelector('.scene-retry-no').click();
const fresh = calls[1].payload;
calls[1].callback({state:'completed'});
bridge.can_retry_screen = callback => callback(false);
chatMessages.querySelector('.message-reroll-btn').click();
result = [before, reuse.scene_mode, reuse.target_message_id, cancelled, fresh.scene_mode,
          fresh.target_message_id, fresh.text, Boolean(dialog()), 'scene_mode' in calls[2].payload];
""")
    assert result == [0, "reuse", "a", True, "fresh", "u", "합성 수정본", False, False]


def test_pending_indicator_stays_after_messages_appended_during_generation():
    result = run_dom_case("""
setRequestPending(true);
addMessage('가상 도형을 배치합니다.', 'user');
setRequestPending(true);
result = {last: chatMessages.lastElementChild.id, visible: loadingIndicator.style.display};
""")
    assert result == {"last": "loading-indicator", "visible": "inline-flex"}


def test_visual_summary_disclosure_survives_disabled_thoughts_and_clears_on_replace():
    result = run_dom_case("""
thoughtFeatureEnabled = false;
currentUiStrings.visualSummary = '본 장면';
const runtime = window.eneCompanionChat;
const head = {server_epoch:'epoch', conversation_id:'conversation'};
const message = {id:'visual-a', role:'assistant', text:'합성 답변', thought:'다른 메모',
    visual_summary:'<합성 도형>', displayed_at:'2099-01-01T00:00:00Z'};
runtime.applySnapshot({...head, conversation_revision:1, event_seq:1, messages:[message]});
await new Promise(resolve => setTimeout(resolve, 0));
const button = chatMessages.querySelector('.visual-summary-btn');
if (!button) { result = 'no scene icon'; return; }
const label = button.title;
const before = Boolean(chatMessages.querySelector('dialog'));
button.click();
const dialog = chatMessages.querySelector('dialog');
const opened = dialog.open;
const body = dialog.querySelector('.visual-summary-body').textContent;
const thought = Boolean(chatMessages.querySelector('.message-thought-btn'));
runtime.applyEvent({...head, op:'replace', event_seq:2, conversation_revision:2,
    message:{...message, visual_summary:''}});
await new Promise(resolve => setTimeout(resolve, 0));
result = [label, before, opened, body, thought,
    Boolean(chatMessages.querySelector('dialog')), Boolean(chatMessages.querySelector('.visual-summary-btn'))];
""")
    assert result == ["본 장면", False, True, "<합성 도형>", False, False, False]


def test_scene_icon_stays_between_thought_and_reroll_and_belongs_only_to_its_reply():
    result = run_dom_case("""
currentUiStrings.visualSummary = '본 장면';
const add = (role, summary) => addMessage('합성 표본', role, [], new Date(), {thought:'합성 생각', visualSummary:summary});
const earlier = add('assistant', '먼저 표시한 표본');
const user = add('user', '사용자 메시지의 합성 값');
const blank = add('assistant', '   ');
const latest = add('assistant', '나중에 표시한 표본');
await new Promise(resolve => setTimeout(resolve, 0));
const order = () => latest.querySelectorAll('button').map(b => b.className);
const initial = order();
window.setThoughtFeatureEnabled(false);
const noThought = order();
window.setThoughtFeatureEnabled(true);
const button = earlier.querySelector('.visual-summary-btn');
if (!button) { result = 'no earlier icon'; return; }
button.click();
const dialog = earlier.querySelector('dialog');
const own = dialog.querySelector('.visual-summary-body').textContent;
dialog.querySelector('button').click();
result = {initial, noThought, restored:order(), own, closed:!earlier.querySelector('dialog'),
    icons:chatMessages.querySelectorAll('.visual-summary-btn').length,
    ignored:!user.querySelector('.visual-summary-btn') && !blank.querySelector('.visual-summary-btn')};
""")
    both = ["message-thought-btn", "visual-summary-btn", "message-reroll-btn"]
    assert result == {"initial": both, "noThought": both[1:], "restored": both,
                      "own": "먼저 표시한 표본", "closed": True, "icons": 2, "ignored": True}


def test_response_motion_runs_for_each_reply_and_reroll_and_skips_history():
    result = run_dom_case("""
const events = [];
changeExpression = (emotion, options) => events.push([emotion, options.responseMotion]);
const runtime = window.eneCompanionChat;
const head = {server_epoch:'epoch', conversation_id:'conversation'};
const message = {id:'sample-a', role:'assistant', text:'가상 표본', emotion:'smile', displayed_at:'2099-01-01T00:00:00Z'};
runtime.applySnapshot({...head, conversation_revision:1, event_seq:1, messages:[message]});
const newer = {...message, id:'sample-b'};
const append = {...head, conversation_revision:2, event_seq:2, op:'append', message:newer};
runtime.applyEvent(append);
runtime.applyEvent(append);
runtime.applyEvent({...append, conversation_revision:3, event_seq:3, op:'replace'});
result = events;
""")
    assert result == [["smile", False], ["smile", True], ["smile", True]]


def test_message_append_keeps_pending_indicator_last_without_another_status_event():
    result = run_dom_case("""
setRequestPending(true);
addMessage('가상 안내를 표시합니다.', 'assistant', [], new Date(), {excludeFromReroll: true});
const last = chatMessages.lastElementChild.id;
setRequestPending(false);
result = {last, hidden: loadingIndicator.style.display, returned: loadingIndicator.parentElement === loadingIndicatorAnchor};
""")
    assert result == {"last": "loading-indicator", "hidden": "none", "returned": True}


def test_pending_indicator_never_becomes_a_reroll_target():
    result = run_dom_case("""
setRequestPending(true);
updateRerollButtonState();
const beforeNotice = {hasAssistant: hasAssistantMessage, noTarget: lastAssistantMessageEl === null};
addMessage('가상 안내를 표시합니다.', 'assistant', [], new Date(), {excludeFromReroll: true});
result = {beforeNotice, hasAssistant: hasAssistantMessage, noTarget: lastAssistantMessageEl === null,
    buttons: chatMessages.querySelectorAll('.message-reroll-btn').length};
""")
    assert result == {
        "beforeNotice": {"hasAssistant": False, "noTarget": True},
        "hasAssistant": False,
        "noTarget": True,
        "buttons": 0,
    }


def test_first_response_keeps_reroll_button_when_pending_indicator_is_last():
    result = run_dom_case("""
const head = {server_epoch: 'epoch', conversation_id: 'conversation'};
window.eneCompanionChat.setBackendPending(true);
window.eneCompanionChat.applyEvent({...head, conversation_revision: 1, event_seq: 1, op: 'append',
    message: {id: 'user-1', role: 'user', text: '가상 도형을 배치합니다.', displayed_at: '2099-01-01T10:00:00Z'},
    processing: {phase: 'generating'}});
window.eneCompanionChat.applyEvent({...head, conversation_revision: 2, event_seq: 2, op: 'append',
    message: {id: 'assistant-1', role: 'assistant', text: '가상 도형을 배치했습니다.',
        thought: '도형의 순서를 정리합니다.', displayed_at: '2099-01-01T10:00:01Z'},
    processing: {phase: 'generating'}});
const during = {indicatorLast: chatMessages.lastElementChild === loadingIndicator,
    target: lastAssistantMessageEl?.dataset.messageId ?? null,
    disabled: chatMessages.querySelector('.message-reroll-btn')?.disabled ?? null};
window.eneCompanionChat.applyEvent({...head, conversation_revision: 2, event_seq: 3,
    op: 'processing', processing: {phase: 'idle'}});
window.eneCompanionChat.setBackendPending(false);
await new Promise(resolve => setTimeout(resolve, 0));
const button = chatMessages.querySelector('.message-reroll-btn');
result = {during, buttons: chatMessages.querySelectorAll('.message-reroll-btn').length,
    disabled: button?.disabled ?? null, target: button?.closest('.message')?.dataset.messageId ?? null,
    thoughts: chatMessages.querySelectorAll('.message-thought-btn').length,
    returned: loadingIndicator.parentElement === loadingIndicatorAnchor};
""")
    assert result == {
        "during": {
            "indicatorLast": True,
            "target": "assistant-1",
            "disabled": True,
        },
        "buttons": 1,
        "disabled": False,
        "target": "assistant-1",
        "thoughts": 1,
        "returned": True,
    }


def test_reroll_button_survives_repeated_replacements():
    result = run_dom_case("""
const head = {server_epoch: 'epoch', conversation_id: 'conversation'};
window.eneCompanionChat.applySnapshot({...head, conversation_revision: 2, event_seq: 2, messages: [
    {id: 'user-1', role: 'user', text: '가상 도형을 배치합니다.', displayed_at: '2099-01-01T10:00:00Z'},
    {id: 'assistant-1', role: 'assistant', text: '가상 도형을 배치했습니다.',
        thought: '도형의 순서를 정리합니다.', displayed_at: '2099-01-01T10:00:01Z'},
], processing: {phase: 'idle'}});
await new Promise(resolve => setTimeout(resolve, 0));
const rounds = [];
for (let index = 0; index < 3; index++) {
    const button = chatMessages.querySelector('.message-reroll-btn');
    if (!button || button.disabled) break;
    button.click();
    calls[index].callback({state: 'accepted'});
    window.eneCompanionChat.setBackendPending(true);
    window.eneCompanionChat.applyEvent({...head, conversation_revision: 3 + index, event_seq: 3 + index * 2, op: 'replace',
        message: {id: 'assistant-1', text: '가상 도형의 새 배치 ' + index}, processing: {phase: 'generating'}});
    const during = {indicatorLast: chatMessages.lastElementChild === loadingIndicator,
        target: lastAssistantMessageEl?.dataset.messageId ?? null};
    window.eneCompanionChat.applyEvent({...head, conversation_revision: 3 + index, event_seq: 4 + index * 2,
        op: 'processing', processing: {phase: 'idle'}});
    bridge.chat_admission_result.emit({request_id: calls[index].payload.request_id, state: 'completed'});
    window.eneCompanionChat.setBackendPending(false);
    await new Promise(resolve => setTimeout(resolve, 0));
    const buttons = chatMessages.querySelectorAll('.message-reroll-btn');
    rounds.push({during, buttons: buttons.length, disabled: buttons[0]?.disabled ?? null,
        target: buttons[0]?.closest('.message')?.dataset.messageId ?? null,
        thoughts: chatMessages.querySelectorAll('.message-thought-btn').length});
}
result = {rounds, targets: calls.map(call => call.payload.target_message_id),
    revisions: calls.map(call => call.payload.expected_revision)};
""")
    assert result == {
        "rounds": [
            {
                "during": {"indicatorLast": True, "target": "assistant-1"},
                "buttons": 1,
                "disabled": False,
                "target": "assistant-1",
                "thoughts": 1,
            }
        ] * 3,
        "targets": ["assistant-1"] * 3,
        "revisions": [2, 3, 4],
    }

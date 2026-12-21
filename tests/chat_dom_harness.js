// 브라우저 API 경계만 대체하고 메시지·버튼·요청 상태는 실제 런타임을 실행한다.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const {File} = require('node:buffer');

class Element {
    constructor(tagName = 'div') {
        this.tagName = tagName.toUpperCase();
        this.children = [];
        this.parentElement = null;
        this.dataset = {};
        this.style = {};
        this.attributes = {};
        this.className = '';
        this.value = '';
        this.disabled = false;
        this.listeners = {};
        this.classList = {
            contains: name => this.className.split(/\s+/).includes(name),
            add: name => { if (!this.classList.contains(name)) this.className += ` ${name}`; },
            remove: name => { this.className = this.className.split(/\s+/).filter(item => item !== name).join(' '); },
            toggle: (name, enabled) => enabled ? this.classList.add(name) : this.classList.remove(name),
        };
    }
    get lastElementChild() { return this.children.at(-1) || null; }
    get isConnected() { return this === body || Boolean(this.parentElement?.isConnected); }
    appendChild(child) { child.remove(); this.children.push(child); child.parentElement = this; return child; }
    insertBefore(child, anchor) {
        if (!anchor) return this.appendChild(child);
        if (!this.children.includes(anchor)) throw Error('잘못된 DOM 기준 노드');
        child.remove(); this.children.splice(this.children.indexOf(anchor), 0, child); child.parentElement = this;
        return child;
    }
    remove() {
        if (this.parentElement) this.parentElement.children.splice(this.parentElement.children.indexOf(this), 1);
        this.parentElement = null;
    }
    contains(child) { return child === this || this.children.some(node => node.contains(child)); }
    set innerHTML(value) { this.children.slice().forEach(child => child.remove()); this._text = ''; this._html = value; }
    get innerHTML() { return this._html || ''; }
    set textContent(value) { this.innerHTML = ''; this._text = String(value); }
    get textContent() { return (this._text || '') + this.children.map(child => child.textContent).join(''); }
    setAttribute(name, value) {
        this.attributes[name] = String(value);
        if (name === 'id') this.id = String(value);
        if (name === 'class') this.className = String(value);
        if (name.startsWith('data-')) {
            this.dataset[name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = String(value);
        }
    }
    addEventListener(name, callback) {
        const previous = this.listeners[name];
        this.listeners[name] = previous ? event => { previous(event); callback(event); } : callback;
    }
    dispatchEvent(event) {
        event.target = this;
        this.listeners[event.type]?.(event);
        this[`on${event.type}`]?.(event);
    }
    click() {
        if (!this.disabled) this.dispatchEvent({type: 'click', preventDefault() {}, stopPropagation() {}});
    }
    showModal() { this.open = true; }
    close() { this.open = false; this.listeners.close?.(); }
    focus() { context.document.activeElement = this; }
    setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
    matches(selector) {
        const not = selector.match(/:not\((.+)\)$/);
        if (not) return this.matches(selector.slice(0, not.index)) && !this.matches(not[1]);
        const attribute = selector.match(/^\[data-([\w-]+)="([^"]+)"\]$/);
        if (attribute) return this.dataset[attribute[1].replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] === attribute[2];
        if (selector.startsWith('#')) return this.id === selector.slice(1);
        if (selector.startsWith('.')) return selector.slice(1).split('.').every(name => this.classList.contains(name));
        return this.tagName.toLowerCase() === selector;
    }
    closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector) || null; }
    querySelectorAll(selector) {
        const parts = selector.split(/\s+(?![^\[]*\])/);
        if (parts.length > 1) return this.querySelectorAll(parts[0]).flatMap(node => node.querySelectorAll(parts.slice(1).join(' ')));
        return this.children.flatMap(child => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

const body = new Element('body');
const elements = {};
const web = path.join(__dirname, '..', 'assets', 'web');
const html = fs.readFileSync(path.join(web, 'index.html'), 'utf8');
const screenShareIds = Array.from(html.matchAll(/id="(screen-share-[\w-]+)"/g), match => match[1]);
for (const id of ['chat-container', 'chat-messages', 'chat-input', 'send-button', 'attach-button', 'image-input', 'loading-indicator', 'image-preview-container', 'toast-container', 'floating-actions-toggle', ...screenShareIds]) {
    // 선택 조건에 영향을 주는 분류와 data 속성을 실제 HTML에서 가져온다.
    const openingTag = html.match(new RegExp(`<([a-z][\\w-]*)\\b[^>]*\\bid="${id}"[^>]*>`, 'i'));
    if (!openingTag) throw Error(`채팅 HTML 요소를 찾을 수 없음: ${id}`);
    const node = elements[id] = new Element(openingTag[1]);
    for (const [, name, value] of openingTag[0].matchAll(/([\w-]+)="([^"]*)"/g)) {
        node.setAttribute(name, value);
    }
    body.appendChild(node);
}
for (const id of ['chat-messages', 'loading-indicator', 'image-preview-container']) elements['chat-container'].appendChild(elements[id]);
const label = new Element('span'); label.className = 'typing-text'; elements['loading-indicator'].appendChild(label);
const signal = () => ({callbacks: [], connect(callback) {this.callbacks.push(callback);}, emit(...values) {this.callbacks.forEach(callback => callback(...values));}});
const calls = [];
const bridge = {
    screenCalls: [], screen_share_state_changed: signal(),
    get_screen_share_state(callback) { this.screenStateCallback = callback; },
    configure_screen_share(question, observe) { this.screenCalls.push([question, observe]); },
    stop_screen_share() { this.screenCalls.push('stop'); },
    chat_display_event: signal(), chat_admission_result: signal(),
    message_received: signal(), expression_changed: signal(), request_pending_changed: signal(), attachment_preview_ready: signal(),
    get_companion_chat_state(callback) { callback(JSON.stringify({server_epoch: 'epoch', conversation_id: 'conversation', conversation_revision: 0, event_seq: 0, messages: [], processing: {phase: 'idle'}})); },
    submit_pc_chat(raw, callback) { calls.push({payload: JSON.parse(raw), callback}); },
    reroll_companion_message(raw, callback) { calls.push({payload: JSON.parse(raw), callback}); },
    reroll_last_response() {}, edit_last_user_message() {},
};
const options = typeof caseOptions === 'undefined' ? process.argv : caseOptions;
if (options.includes('--legacy-bridge')) delete bridge.submit_pc_chat;
let nextId = 1;
const timers = new Set();
function browserTimeout(callback, delay) {
    const timer = setTimeout(callback, delay);
    timers.add(timer);
    return timer;
}
const context = {
    console: {...console, log() {}}, document: {body, getElementById: id => elements[id] || null, querySelector: selector => body.querySelector(selector), createElement: tag => new Element(tag), addEventListener: body.addEventListener.bind(body)},
    window: {pyBridge: bridge, crypto: {randomUUID: () => `request-${nextId++}`}, setTimeout: browserTimeout, clearTimeout},
    File, FileReader: class {
        async readAsDataURL(file) {
            this.result = `data:${file.type};base64,${Buffer.from(await file.arrayBuffer()).toString('base64')}`;
            this.onload({target: this});
        }
    },
    QWebChannel: function (_transport, callback) { callback({objects: {bridge}}); },
    qt: {webChannelTransport: {}}, requestMoodSnapshot() {},
    DEFAULT_UI_STRINGS: {loading: '합성 대기 표시'},
    cancelPendingPatEmotionRestore() {}, changeExpression() {}, autoResizeTextarea() {}, updateAttachmentPreview() {},
    dispatchBridgeCall(task, failure) { try { task(); } catch (error) { if (failure) failure(error); else throw error; } },
    setTimeout: browserTimeout, clearTimeout, result: null, calls, bridge,
};
vm.createContext(context);
if (html.includes('src="runtime_screen_share.js"')) {
    vm.runInContext(fs.readFileSync(path.join(web, 'runtime_screen_share.js'), 'utf8'), context, {filename: 'runtime_screen_share.js'});
}
const scripts = ['runtime_chat_state.js', 'runtime_attachments.js', 'runtime_chat_panel_controls.js', 'runtime_message_helpers.js', 'runtime_message_rendering.js', 'runtime_companion_chat.js'];
if (options.includes('--chat-input')) scripts.push('runtime_chat_flow.js');
for (const name of scripts) {
    vm.runInContext(fs.readFileSync(path.join(web, name), 'utf8'), context, {filename: name});
}
vm.runInContext(`
    currentUiStrings = {loading: '합성 대기 표시', thoughts: {show: '보기', hide: '숨기기'}};
    typingEffectEnabled = false;
`, context);
// 공개 메시지뿐 아니라 일반 오류 신호도 실제 PC 연결 코드를 거치게 한다.
vm.runInContext(fs.readFileSync(path.join(web, 'runtime_bridge.js'), 'utf8'), context, {filename: 'runtime_bridge.js'});
const source = typeof caseSource === 'undefined' ? fs.readFileSync(0, 'utf8') : caseSource;
const result = vm.runInContext(`(async () => { ${source} })()`, context)
    .then(() => context.result).finally(() => timers.forEach(clearTimeout));
if (typeof caseSource === 'undefined') {
    result.then(value => process.stdout.write(JSON.stringify(value))).catch(error => { console.error(error); process.exitCode = 1; });
}
result;

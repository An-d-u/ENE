"""임시 웹 자산을 앱과 같은 Qt 브라우저에서 여는 독립 실행 도구."""

import json
from pathlib import Path
import sys

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QEventLoop, QObject, QPointF, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineUrlRequestInterceptor
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication


class Bridge(QObject):
    message_received = pyqtSignal(str, str, str)
    expression_changed = pyqtSignal(str)
    gesture_requested = pyqtSignal(str)
    mouth_pose_update = pyqtSignal(str)
    lip_sync_update = pyqtSignal(float)
    chat_display_event = pyqtSignal(str)
    request_pending_changed = pyqtSignal(bool)
    request_pending_stage_changed = pyqtSignal(str)
    mood_changed = pyqtSignal(str, float, float, float, float, str)
    promise_items_updated = pyqtSignal(str)
    promise_notice = pyqtSignal(str)
    life_record_items_updated = pyqtSignal(str)
    life_record_notice = pyqtSignal(str)
    token_usage_ready = pyqtSignal(str)
    summary_review_ready = pyqtSignal(str)
    summary_review_saved = pyqtSignal()

    def __init__(self, case, view, parent, loop):
        super().__init__(parent)
        self.case = case
        self.view = view
        self.calls = []
        self.loop = loop
        self.result = {}

    @pyqtSlot(str)
    def finishCase(self, raw):
        self.result = json.loads(raw)
        self.loop.quit()

    @pyqtSlot(int, int)
    def resizeViewport(self, width, height):
        self.view.resize(width, height)

    @pyqtSlot(str, 'QVariantList')
    def deliver(self, signal, args):
        getattr(self, signal).emit(*args)

    @pyqtSlot(result=int)
    def recordedCount(self):
        return len(self.calls)

    @pyqtSlot(result="QVariantList")
    def recordedCalls(self):
        return self.calls

    @pyqtSlot(str, str)
    def request_life_records_for_date(self, date, request_id):
        self.calls.append(["life-list", date, request_id])

    @pyqtSlot(str)
    def regenerate_latest_life_record(self, record_id):
        self.calls.append(["life-regenerate", record_id])

    @pyqtSlot(str)
    def open_settings_dialog_section(self, section):
        self.calls.append(["settings", section])

    @pyqtSlot(str)
    def pressKey(self, key):
        QTest.keyClick(self.view.focusProxy(), Qt.Key[f"Key_{key}"])

    @pyqtSlot(float, float)
    def movePointer(self, x, y):
        target = self.view.focusProxy()
        position = QPointF(x, y)
        event = QMouseEvent(QEvent.Type.MouseMove, position, target.mapToGlobal(position),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(target, event)

    @pyqtSlot(result=str)
    def get_companion_chat_state(self):
        return json.dumps({
            "server_epoch": "sample", "conversation_id": "shapes", "conversation_revision": 1,
            "event_seq": 1, "messages": self.case.get("messages", []),
        })

    @pyqtSlot(str, result=str)
    def submit_pc_chat(self, raw):
        self.calls.append(["send", json.loads(raw)["text"]])
        return '{"state":"completed"}'

    @pyqtSlot(str)
    def edit_last_user_message(self, text):
        self.calls.append(["legacy-edit", text])

    @pyqtSlot()
    def reroll_last_response(self):
        self.calls.append(["legacy-reroll"])

    @pyqtSlot(str, str)
    def delete_message_attachment(self, message_id, attachment_id):
        self.calls.append(["delete", message_id, attachment_id])

    @pyqtSlot(str)
    def save_chat_panel_height(self, value):
        self.calls.append(["height", int(value)])

    @pyqtSlot()
    def summarize_now(self):
        self.calls.append(["summarize"])

    @pyqtSlot()
    def regenerate_summary_review(self):
        self.calls.append(["regenerate"])

    @pyqtSlot()
    def cancel_summary_review(self):
        self.calls.append(["cancel"])

    @pyqtSlot(str)
    def approve_summary_review(self, raw):
        self.calls.append(["approve", json.loads(raw)])

    @pyqtSlot(result=str)
    def get_mood_snapshot_json(self):
        return json.dumps(self.case["mood"]) if "mood" in self.case else ""

    @pyqtSlot(str)
    def setMoodFixture(self, raw):
        self.case["mood"] = json.loads(raw)

    @pyqtSlot(bool, result=str)
    def reset_mood_state(self, confirmed):
        self.calls.append(["mood-reset", confirmed])
        return "{}"

    @pyqtSlot()
    def toggle_obs_panel(self):
        self.calls.append(["note-panel"])


class LocalAssets(QWebEngineUrlRequestInterceptor):
    def __init__(self, directory, parent):
        super().__init__(parent)
        self.directory = directory

    def interceptRequest(self, info):
        url = info.requestUrl()
        if url.scheme() in {"qrc", "data", "about"}:
            return
        if not url.isLocalFile() or not Path(url.toLocalFile()).resolve().is_relative_to(self.directory):
            info.block(True)


class Page(QWebEnginePage):
    scriptFailed = pyqtSignal()

    def chooseFiles(self, mode, old_files, accepted_types):
        self.picker_filters.append(list(accepted_types))
        return self.chosen_files if mode == self.FileSelectionMode.FileSelectOpenMultiple else self.chosen_files[:1]

    def javaScriptConfirm(self, origin, message):
        self.confirmations.append(message)
        return False

    def javaScriptConsoleMessage(self, level, message, line, source):
        self.logs.append(message)
        if level == self.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            self.errors.append(f"{Path(source).name}:{line} {message}")
            self.scriptFailed.emit()


def run_page(case):
    path = Path(case["entry"]).resolve()
    loop = QEventLoop()
    profile = QWebEngineProfile()
    interceptor = LocalAssets(path.parent, profile)
    profile.setUrlRequestInterceptor(interceptor)
    view = QWebEngineView()
    page = Page(profile, view)
    page.logs, page.errors, page.confirmations = [], [], []
    page.picker_filters, page.chosen_files = [], case.get("files", [])
    errors = QWebEngineScript()
    errors.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    errors.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    # Qt는 객체 인자를 흔히 "[object Object]"로 전달한다. 원문을 보관하지 않고 합성 표본의 표지만 기록한다.
    console_probe = """
        (() => {
            const markers = Object.entries(MARKERS);
            const found = new Set();
            Object.defineProperty(window, 'chatTestConsoleFields', {get: () => [...found].sort()});
            if (!markers.length) return;
            function inspect(args) {
                const pending = [...args], seen = new WeakSet();
                while (pending.length) {
                    const value = pending.pop();
                    if (typeof value === 'string') {
                        for (const [field, sample] of markers) if (value.includes(sample)) found.add(field);
                    } else if (value && typeof value === 'object' && !seen.has(value)) {
                        seen.add(value);
                        const prototype = Object.getPrototypeOf(value);
                        if (!Array.isArray(value) && prototype !== Object.prototype && prototype !== null) continue;
                        for (const key of Object.getOwnPropertyNames(value)) {
                            const field = Object.getOwnPropertyDescriptor(value, key);
                            pending.push(key);
                            if (field && Object.hasOwn(field, 'value')) pending.push(field.value);
                        }
                    }
                }
            }
            for (const name of ['log','info','warn','error','debug','dir','table','trace','group','groupCollapsed','assert']) {
                const original = console[name];
                console[name] = function (...args) {
                    const result = Reflect.apply(original, this, args);
                    if (name !== 'assert' || !args[0]) {
                        // 접근자를 실행하거나 관찰 오류를 앱 콘솔 호출의 예외로 바꾸지 않는다.
                        try { inspect(args); } catch (_) {}
                    }
                    return result;
                };
            }
        })();
    """.replace("MARKERS", json.dumps(case.get("private_samples", {})))
    errors.setSourceCode(console_probe + """
        addEventListener('error', event => {
            if (event.target instanceof HTMLScriptElement || event.target instanceof HTMLLinkElement)
                console.error('웹 자산 로드 실패', event.target.src || event.target.href);
        }, true);
        addEventListener('unhandledrejection', event => console.error(String(event.reason)));
    """)
    page.scripts().insert(errors)
    view.setPage(page)
    view.resize(*case["viewport"])
    channel = QWebChannel(page)
    bridge = Bridge(case, view, channel, loop)
    channel.registerObject("bridge", bridge)
    page.setWebChannel(channel)

    # 브리지 슬롯의 콜백은 별도 이벤트로 돌아오므로 실제 화면 변화를 기다린다.
    prelude = """
        const $ = selector => document.querySelector(selector);
        const wait = async (condition, description) => {
            const until = performance.now() + 5000;
            while (!await condition()) {
                if (performance.now() >= until) throw Error(description);
                await new Promise(resolve => setTimeout(resolve, 10));
            }
        };
        const visible = node => !!node && node.checkVisibility({visibilityProperty:true, opacityProperty:true});
        const hit = node => {
            const r = node.getBoundingClientRect();
            return visible(node) && node.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
        };
        await wait(() => window.pyBridge, 'Qt 브리지 연결 시간 초과');
        const emit = (signal, ...args) => pyBridge.deliver(signal, args);
    """
    inputs = "const fixture = " + json.dumps(case.get("fixture")) + ";"
    source = "(async () => {" + prelude + inputs + case["script"] + """})().then(
        value => ({value, consoleFields:window.chatTestConsoleFields}),
        error => ({error: String(error), stack: error.stack})
    ).then(reply => {
        if (window.pyBridge) pyBridge.finishCase(JSON.stringify(reply));
        else console.error(reply.error);
    });"""

    def run_case(ok):
        if not ok:
            bridge.result["error"] = "배포 HTML을 열지 못했습니다."
            loop.quit()
            return
        page.runJavaScript(source)

    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(loop.quit)
    page.loadFinished.connect(run_case)
    page.scriptFailed.connect(loop.quit)
    view.show()
    page.load(QUrl.fromLocalFile(str(path)))
    watchdog.start(30000)
    loop.exec()
    watchdog.stop()
    result = bridge.result
    if not result and not page.errors:
        result["error"] = "브라우저 응답 시간 초과"
    result.update(calls=bridge.calls, errors=page.errors, logs=page.logs, confirmations=page.confirmations,
                  picker_filters=page.picker_filters)
    sip.delete(view)
    sip.delete(profile)
    return result


if __name__ == "__main__":
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(["ene-chat-ui-test"])
    app.setQuitOnLastWindowClosed(False)
    for line in sys.stdin:
        print(json.dumps(run_page(json.loads(line))), flush=True)

"""사용자가 고른 Windows 창이나 모니터의 공유 세션을 관리한다."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass, field
import os
import sys
from struct import Struct
from threading import Lock
from time import monotonic

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QImage, QWindow
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem,
                             QTabWidget, QVBoxLayout, QWidget)

from .i18n import tr
from .screen_monitors import Monitor, MonitorSelection, WindowsMonitors


# WTSINFOEXW의 Level 뒤에는 64비트 정렬 union이 온다. ID·연결 상태·잠금 상태까지만 읽는다.
_WTS_INFO_PREFIX = Struct("@I0QIII")
_RETRY_INTERVAL = 0.5
_RESUME_GRACE = 2.5


@dataclass(frozen=True)
class _Target:
    hwnd: int
    pid: int
    tid: int
    title: str = field(repr=False)


class _Windows:
    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("이 환경에서는 창을 공유할 수 없습니다.")
        user = ctypes.WinDLL("user32", use_last_error=True)
        self.monitors = WindowsMonitors(user)
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        ptr = ctypes.POINTER

        def bind(dll, name, result, *args):
            fn = getattr(dll, name)
            fn.argtypes, fn.restype = args, result
            return fn

        self.power_info = bind(ctypes.WinDLL("powrprof"), "CallNtPowerInformation", wt.LONG,
                               ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD)
        self.enum = bind(user, "EnumWindows", wt.BOOL, self.callback, wt.LPARAM)
        self.owner = bind(user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ptr(wt.DWORD))
        self.visible = bind(user, "IsWindowVisible", wt.BOOL, wt.HWND)
        self.iconic = bind(user, "IsIconic", wt.BOOL, wt.HWND)
        self.root = bind(user, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)
        self.style = bind(user, "GetWindowLongW", wt.LONG, wt.HWND, ctypes.c_int)
        self.shell = bind(user, "GetShellWindow", wt.HWND)
        self.desktop = bind(user, "GetDesktopWindow", wt.HWND)
        self.get_text = bind(user, "GetWindowTextW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
        self.get_class = bind(user, "GetClassNameW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
        self.attribute = bind(dwm, "DwmGetWindowAttribute", wt.LONG, wt.HWND, wt.DWORD,
                              ptr(wt.DWORD), wt.DWORD)
        self.thread_id = bind(kernel, "GetCurrentThreadId", wt.DWORD)
        self.thread_desktop = bind(user, "GetThreadDesktop", wt.HANDLE, wt.DWORD)
        self.object_info = bind(user, "GetUserObjectInformationW", wt.BOOL, wt.HANDLE,
                                ctypes.c_int, ptr(wt.BOOL), wt.DWORD, ptr(wt.DWORD))
        self.query_session = bind(wts, "WTSQuerySessionInformationW", wt.BOOL, wt.HANDLE,
                                  wt.DWORD, ctypes.c_int, ptr(ctypes.c_void_p), ptr(wt.DWORD))
        self.free = bind(wts, "WTSFreeMemory", None, ctypes.c_void_p)
        self.register = bind(wts, "WTSRegisterSessionNotification", wt.BOOL, wt.HWND, wt.DWORD)
        self.unregister = bind(wts, "WTSUnRegisterSessionNotification", wt.BOOL, wt.HWND)
        self.event_proc = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG,
                                             wt.LONG, wt.DWORD, wt.DWORD)
        self.hook = bind(user, "SetWinEventHook", wt.HANDLE, wt.DWORD, wt.DWORD, wt.HANDLE,
                         self.event_proc, wt.DWORD, wt.DWORD, wt.DWORD)
        self.unhook = bind(user, "UnhookWinEvent", wt.BOOL, wt.HANDLE)

    def interactive(self):
        # 현재 스레드의 데스크톱이 입력을 받는지 확인한다. 보안 데스크톱도 차단된다.
        receiving, size = wt.BOOL(), wt.DWORD()
        desk = self.thread_desktop(self.thread_id())
        if not desk or not self.object_info(desk, 6, ctypes.byref(receiving),
                                            ctypes.sizeof(receiving), ctypes.byref(size)):
            return False
        if not receiving.value:
            return False
        data = ctypes.c_void_p()
        if not self.query_session(None, 0xFFFFFFFF, 8, ctypes.byref(data), ctypes.byref(size)):
            return False
        try:
            return bool(data.value and size.value == 4 and wt.DWORD.from_address(data.value).value == 0)
        finally:
            self.free(data)

    def session_unlocked(self):
        data, size = ctypes.c_void_p(), wt.DWORD()
        if not self.query_session(None, 0xFFFFFFFF, 25, ctypes.byref(data), ctypes.byref(size)):
            return False
        try:
            if not data.value or size.value < _WTS_INFO_PREFIX.size:
                return False
            level, _, state, flags = _WTS_INFO_PREFIX.unpack(ctypes.string_at(data, _WTS_INFO_PREFIX.size))
            return level == 1 and state == 0 and flags == 1
        finally:
            self.free(data)

    def last_wake(self):
        ticks = ctypes.c_uint64()
        if self.power_info(14, None, 0, ctypes.byref(ticks), ctypes.sizeof(ticks)) == 0:
            return ticks.value
        return None

    def eligible(self, hwnd):
        if not self.visible(hwnd) or self.root(hwnd, 2) != hwnd:
            return False
        if hwnd in (self.shell(), self.desktop()) or self.style(hwnd, -20) & 0x80:
            return False
        name = ctypes.create_unicode_buffer(256)
        if not self.get_class(hwnd, name, len(name)) or name.value in {
            "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
        }:
            return False
        cloaked = wt.DWORD()
        return (self.attribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0
                and not cloaked.value)

    def targets(self):
        targets = []

        @self.callback
        def collect(hwnd, _):
            pid = wt.DWORD()
            tid = self.owner(hwnd, ctypes.byref(pid))
            if tid and pid.value != os.getpid() and self.eligible(hwnd) and not self.iconic(hwnd):
                title = ctypes.create_unicode_buffer(512)
                if self.get_text(hwnd, title, len(title)) and title.value.strip():
                    targets.append(_Target(hwnd, pid.value, tid, title.value.strip()))
            return True

        if self.interactive():
            targets.extend(self.monitors.options())
            self.enum(collect, 0)
        return targets

    def status(self, target):
        if not self.interactive():
            return "locked"
        if isinstance(target, MonitorSelection):
            valid = all(self.monitors.info(m.handle) == (m.device, m.rect) for m in target.monitors)
            return "ready" if valid else "closed"
        pid = wt.DWORD()
        tid = self.owner(target.hwnd, ctypes.byref(pid))
        if not tid or tid != target.tid or pid.value != target.pid:
            return "closed"
        if self.iconic(target.hwnd):
            return "minimized"
        return "ready" if self.eligible(target.hwnd) else "closed"


class _SessionEvents(QWidget):
    """GUI가 바쁘거나 절전 중에 폴링이 멈춰도 이전 세션을 무효화한다."""

    def __init__(self, api, invalidate, session_change):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.api, self.invalidate, self.session_change = api, invalidate, session_change
        self._hooks = []
        self.hwnd = int(self.winId())
        if not api.register(self.hwnd, 0):
            self.deleteLater()
            raise RuntimeError("Windows 세션 상태를 감시할 수 없습니다.")
        # UAC 전환은 세션 잠금 메시지가 아니다. 짧은 데스크톱 전환도 이전 프레임을 폐기한다.
        @api.event_proc
        def desktop_switched(*_):
            if self.session_change:
                self.session_change("desktop", None)

        self._desktop_switched = desktop_switched
        hook = api.hook(0x0020, 0x0020, None, desktop_switched, 0, 0, 0)
        if hook:
            self._hooks.append(hook)

    def watch(self, target, minimized):
        # 선택한 소유 스레드에서 발생한 창 파괴와 최소화 시작만 GUI 스레드로 받는다.
        @self.api.event_proc
        def changed(_hook, event, hwnd, obj, child, _thread, _time):
            if hwnd == target.hwnd and self.invalidate:
                if event == 0x0016:
                    minimized()
                elif event == 0x8001 and obj == 0 and child == 0:
                    self.invalidate()

        self._callback = changed
        for event in (0x0016, 0x8001):
            hook = self.api.hook(event, event, None, changed, target.pid, target.tid, 0)
            if not hook:
                raise RuntimeError("창의 수명을 확인할 수 없습니다.")
            self._hooks.append(hook)

    def nativeEvent(self, kind, message):
        msg = wt.MSG.from_address(int(message))
        if self.invalidate:
            if msg.message == 0x02B1 and msg.wParam in (2, 4, 6):
                self.invalidate()
            elif msg.message == 0x02B1 and msg.wParam in (7, 8):
                self.session_change("lock", msg.wParam == 7)
            elif msg.message == 0x0218 and msg.wParam in (4, 7, 18):
                self.session_change("sleep", msg.wParam == 4)
        return False, 0

    def close(self):
        self.invalidate = self.session_change = None
        for hook in self._hooks:
            self.api.unhook(hook)
        self.api.unregister(self.hwnd)
        self.deleteLater()


def _pick(parent, targets):
    dialog = QDialog(parent if isinstance(parent, QWidget) else None)
    dialog.setWindowTitle(tr("screen.select_source"))
    dialog.resize(480, 340)
    layout = QVBoxLayout(dialog)
    monitors = [t for t in targets if isinstance(t, Monitor)]
    windows = [t for t in targets if isinstance(t, _Target)]
    tabs = QTabWidget()
    displays = QListWidget()
    displays.setAccessibleName(tr("screen.displays"))
    for monitor in monitors:
        item = QListWidgetItem(f"{monitor.title} · {monitor.rect.width()} × {monitor.rect.height()}", displays)
        item.setCheckState(Qt.CheckState.Unchecked)
    listing = QListWidget()
    listing.setAccessibleName(tr("screen.windows"))
    for window in windows:
        listing.addItem(window.title)
    if monitors:
        tabs.addTab(displays, tr("screen.displays"))
    if windows:
        tabs.addTab(listing, tr("screen.windows"))
    if tabs.count():
        layout.addWidget(tabs)
    else:
        layout.addWidget(QLabel(tr("screen.no_sources")))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("settings.footer.cancel"))
    ok = buttons.button(QDialogButtonBox.StandardButton.Ok)

    def selection():
        if tabs.currentWidget() is displays:
            checked = tuple(m for i, m in enumerate(monitors)
                            if displays.item(i).checkState() == Qt.CheckState.Checked)
            return MonitorSelection(checked) if checked else None
        if tabs.currentWidget() is listing and listing.currentRow() >= 0:
            return windows[listing.currentRow()]
        return None

    def update_ok(*_):
        ok.setEnabled(selection() is not None)

    update_ok()
    displays.itemChanged.connect(update_ok)
    listing.currentRowChanged.connect(update_ok)
    tabs.currentChanged.connect(update_ok)
    listing.itemDoubleClicked.connect(dialog.accept)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return selection()
    return None


def _window_image(frame):
    from PyQt6.QtMultimedia import QVideoFrameFormat

    # Windows Qt의 WinRT 창 표면은 RGBX이고 GDI 캡처는 BGRX다.
    if not frame.isValid() or frame.pixelFormat() != QVideoFrameFormat.PixelFormat.Format_RGBX8888:
        return None
    if frame.width() * frame.height() > 64_000_000:
        return None
    image = frame.toImage()
    return image if not image.isNull() else None


class _WindowStream:
    def __init__(self, target, failed):
        from PyQt6.QtMultimedia import QCapturableWindow, QMediaCaptureSession, QVideoSink, QWindowCapture

        if os.environ.setdefault("QT_WINDOW_CAPTURE_BACKEND", "uwp").lower() != "uwp":
            raise RuntimeError("Windows Graphics Capture가 필요합니다.")
        self.window = QWindow.fromWinId(target.hwnd)
        if self.window is None:
            raise RuntimeError("선택한 창을 열 수 없습니다.")
        selected = QCapturableWindow(self.window)
        if not selected.isValid():
            self.window.deleteLater()
            raise RuntimeError("선택한 창이 닫혔습니다.")
        self.session = QMediaCaptureSession()
        self.capture = QWindowCapture(self.session)
        self.sink = QVideoSink(self.session)
        self.session.setVideoSink(self.sink)
        self.session.setWindowCapture(self.capture)
        self.capture.setWindow(selected)
        self.capture.errorOccurred.connect(failed, Qt.ConnectionType.QueuedConnection)
        self.capture.start()
        if not self.capture.isActive():
            self.close()
            raise RuntimeError("선택한 창을 캡처할 수 없습니다.")

    def image(self):
        return _window_image(self.sink.videoFrame())

    def close(self):
        self.capture.stop()
        self.session.setWindowCapture(None)
        self.session.setVideoSink(None)
        self.session.deleteLater()
        self.window.deleteLater()


class ScreenShare(QObject):
    changed = pyqtSignal()
    _pause_pending = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._api = _Windows()
        self._target = self._stream = self._events = None
        self._paused = self.question = self.observe = False
        self._session_blocks = {}
        self._resume_until = self._retry_after = 0.0
        self._epoch_lock = Lock()
        self._pause_pending.connect(self._finish_pause, Qt.ConnectionType.QueuedConnection)
        self._observation_allowed = True
        self.generation = self.question_epoch = self.observe_epoch = 0
        self.error = ""
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.validate)
        QGuiApplication.instance().screenRemoved.connect(self._screen_removed)

    def _screen_removed(self, screen):
        if isinstance(self._target, MonitorSelection) and any(
                m.screen is screen for m in self._target.monitors):
            self.stop()

    @property
    def title(self):
        return self._target.title if self._target else ""

    def choose(self, parent_widget):
        self.stop()
        epoch = self.generation
        self._events = _SessionEvents(self._api, self.stop, self._session_changed)
        try:
            targets = self._api.targets()
            target = _pick(parent_widget, targets)
            if self.generation == epoch and target and self._api.status(target) == "ready":
                if isinstance(target, MonitorSelection):
                    screens = QGuiApplication.screens()
                    if not all(m.screen in screens for m in target.monitors):
                        return False
                else:
                    self._events.watch(target, self._pause_capture)
                self._target = target
                self._timer.start()
                self.changed.emit()
                return True
        finally:
            if self._target is None:
                self.stop()
        return False

    def _close_stream(self):
        stream, self._stream = self._stream, None
        if stream:
            stream.close()

    def _mark_paused(self, generation, *, transition=False):
        # 전송 스레드가 먼저 잠금을 봐도 GUI가 복구되기 전에 이전 세대를 즉시 폐기한다.
        with self._epoch_lock:
            if self._target is None or generation != self.generation or (self._paused and not transition):
                return False
            self._paused = True
            self._resume_until = self._retry_after = 0.0
            self.generation += 1
            return True

    def _finish_pause(self):
        if self._paused:
            self._close_stream()
            self.changed.emit()

    def _pause_capture(self, *, transition=False):
        self._resume_until = self._retry_after = 0.0
        if self._mark_paused(self.generation, transition=transition) or (self._paused and self._stream):
            self._finish_pause()

    def _session_changed(self, reason, blocked):
        if self._target is None:
            self.generation += 1  # 대상 선택 창이 열린 사이의 전환도 무효화한다.
            return
        if blocked is False:
            if reason in self._session_blocks:
                del self._session_blocks[reason]
                self.validate()
            return
        if blocked:
            if reason in self._session_blocks:
                return
            self._session_blocks[reason] = None if reason == "sleep" else monotonic() + _RETRY_INTERVAL
        self._pause_capture(transition=True)
        if reason == "sleep" and reason in self._session_blocks:
            self._session_blocks[reason] = self._api.last_wake()

    def _session_blocked(self):
        if self._session_blocks and self._api.interactive():
            # 두 알림 사이에도 입력 데스크톱은 잠시 활성일 수 있다. OS가 확인한 복귀만 인정한다.
            if ("lock" in self._session_blocks and monotonic() >= self._session_blocks["lock"]
                    and self._api.session_unlocked()):
                del self._session_blocks["lock"]
            previous = self._session_blocks.get("sleep")
            if previous is not None and (wake := self._api.last_wake()) is not None and wake > previous:
                del self._session_blocks["sleep"]
        return bool(self._session_blocks)

    def _start_stream(self):
        epoch = self.generation

        def failed(*_):
            if epoch == self.generation:
                state = self._api.status(self._target)
                if epoch != self.generation:
                    return
                if state in {"locked", "minimized"}:
                    self._pause_capture()
                elif state != "ready":
                    self.stop()
                elif monotonic() < self._resume_until:
                    with self._epoch_lock:
                        self._paused = True
                        self.generation += 1
                    self._retry_after = monotonic() + _RETRY_INTERVAL
                    self._finish_pause()
                else:
                    self.stop()
                    self.error = "capture_unavailable"
                    self.changed.emit()

        try:
            stream = _WindowStream(self._target, failed)
            if epoch == self.generation and not self._session_blocks:
                self._stream = stream
            else:
                stream.close()
        except (ImportError, OSError, RuntimeError):
            failed()

    def set_modes(self, question: bool, observe: bool):
        if not (question or observe):
            self.stop()
            return
        if not self._target:
            return
        if question != self.question:
            self.question_epoch += 1
        if observe != self.observe:
            self.observe_epoch += 1
        self.question, self.observe = question, observe
        self.validate()
        self.changed.emit()

    def set_observation_allowed(self, allowed: bool):
        """자동 관찰만 켜져 있으면 현재 대화 기기가 바뀔 때 창 스트림도 닫는다."""
        if allowed != self._observation_allowed:
            self._observation_allowed = allowed
            self.validate()

    def validate(self) -> bool:
        """GUI에서 만료된 캡처를 폐기하고 복원된 창에는 새 스트림을 연다."""
        if self._target is None or self._session_blocked():
            return False
        epoch = self.generation
        state = self._api.status(self._target)
        if state in {"locked", "minimized"}:
            self._pause_capture()
            return False
        if state != "ready":
            self.stop()
            return False
        if isinstance(self._target, MonitorSelection):
            screens = QGuiApplication.screens()
            if any(m.current_scale(screens) is None for m in self._target.monitors):
                self.stop()
                return False
        if self._paused:
            self._close_stream()
        if not self.question and not (self.observe and self._observation_allowed):
            if self._stream:
                self.generation += 1
                self._close_stream()
            return False
        if not isinstance(self._target, MonitorSelection) and not self._stream:
            now = monotonic()
            if now < self._retry_after:
                return False
            if self._paused and not self._resume_until:
                self._resume_until = now + _RESUME_GRACE
            self._start_stream()
            if not self._stream:
                return False
        if self._paused:
            with self._epoch_lock:
                if self.generation != epoch:
                    return False
                self._paused = False
            self.changed.emit()
        return True

    def can_send(self, generation: int) -> bool:
        """전송 직전의 중단은 즉시 반영하고 Qt 스트림 정리는 GUI에 맡긴다."""
        target = self._target
        if (target is None or generation != self.generation or self._paused
                or not (self.question or self.observe)):
            return False
        state = self._api.status(target)
        if state in {"locked", "minimized"} and self._mark_paused(generation):
            self._pause_pending.emit()
        return (state == "ready" and target is self._target and generation == self.generation
                and not self._paused and not self._session_blocks)

    def snapshot(self) -> QImage | None:
        if not self.validate():
            return None
        generation = self.generation
        target = self._target
        if isinstance(target, MonitorSelection):
            image = target.image(authorized=lambda: self.can_send(generation))
        else:
            if not self.can_send(generation):
                return None
            image = self._stream.image()
        if image is None or image.isNull() or not self.can_send(generation):
            return None
        self._resume_until = self._retry_after = 0.0
        if max(image.width(), image.height()) > 1280:
            return image.scaled(1280, 1280, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
        return image.copy()

    def stop(self):
        with self._epoch_lock:
            self.generation += 1
            self._target = None
            self._paused = False
        self.question_epoch += int(self.question)
        self.observe_epoch += int(self.observe)
        self.question = self.observe = False
        self._session_blocks.clear()
        self._resume_until = self._retry_after = 0.0
        self.error = ""
        self._timer.stop()
        self._close_stream()
        events, self._events = self._events, None
        if events:
            events.close()
        self.changed.emit()

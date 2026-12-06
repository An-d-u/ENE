import os
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage


@pytest.fixture
def capture(monkeypatch):
    from src.core import screen_share as mod

    class Windows:
        state = "ready"
        starts = 0
        stops = 0
        reads = 0
        wake = 1
        unlocked = True

        def interactive(self):
            return self.state != "locked"

        def last_wake(self):
            return self.wake

        def session_unlocked(self):
            return self.unlocked

        def status(self, target):
            return self.state

        def targets(self):
            return [first, second]

    class Events:
        nativeEvent = mod._SessionEvents.nativeEvent

        def __init__(self, api, invalidate, session_change=None):
            self.invalidate, self.session_change = invalidate, session_change

        def notify(self, message, param):
            import ctypes
            from ctypes import wintypes
            native = wintypes.MSG(message=message, wParam=param)
            self.nativeEvent(None, ctypes.addressof(native))

        def close(self):
            pass

        def watch(self, target, minimized):
            self.selected = target
            self.minimized = minimized

    class Stream:
        def __init__(self, target, failed):
            self.hwnd = target.hwnd
            self.failed = failed
            api.starts += 1

        def image(self):
            api.reads += 1
            image = QImage(3200, 1600, QImage.Format.Format_RGB32)
            image.fill(QColor("green"))
            return image

        def close(self):
            api.stops += 1

    first = mod._Target(3, 11, 17, "합성 창")
    second = mod._Target(9, 11, 17, "합성 창")
    api = Windows()
    monkeypatch.setattr(mod, "_Windows", lambda: api)
    monkeypatch.setattr(mod, "_SessionEvents", Events)
    monkeypatch.setattr(mod, "_WindowStream", Stream)
    monkeypatch.setattr(mod, "_pick", lambda parent, targets: targets[1])
    share = mod.ScreenShare()
    yield share, api, second
    share.stop()


def test_selection_preserves_identity_and_waits_for_mode(capture):
    share, api, selected = capture
    assert share.choose(None)
    assert share.title == selected.title
    assert share.snapshot() is None and not share.can_send(share.generation)
    assert api.starts == 0
    share.set_modes(True, False)
    assert share._stream.hwnd == selected.hwnd
    frame = share.snapshot()
    assert 0 < frame.width() <= 1280 and frame.height() == frame.width() // 2
    frame.fill(Qt.GlobalColor.red)
    assert share.snapshot().pixelColor(0, 0) == QColor("green")


def test_modes_have_independent_epochs_and_stop_releases_resources(capture):
    share, api, _ = capture
    share.choose(None)
    share.set_modes(True, True)
    gen, q_epoch, o_epoch = share.generation, share.question_epoch, share.observe_epoch
    share.set_modes(False, True)
    assert share.generation == gen and not share.question and share.observe
    assert share.question_epoch != q_epoch and share.observe_epoch == o_epoch
    assert api.starts == 1 and not api.stops
    share.set_modes(False, False)
    assert api.stops == 1 and not share.title and not share.can_send(gen)
    assert share.observe_epoch != o_epoch and not share.observe


@pytest.mark.parametrize("state", ["locked", "closed", "minimized"])
def test_worker_guard_and_snapshot_reject_stale_window_immediately(capture, state):
    share, api, _ = capture
    share.choose(None)
    share.set_modes(True, True)
    gen = share.generation
    assert share.can_send(gen)
    api.state = state
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert not pool.submit(share.can_send, gen).result()
    assert share.snapshot() is None
    assert share.generation != gen and api.stops == 1
    assert api.reads == 0
    if state != "closed":
        api.state = "ready"
        assert share.snapshot() is not None and api.starts == 2 and not share.can_send(gen)
    else:
        assert not share.title and not share.observe and not share.question


def test_late_capture_error_cannot_cancel_new_session(capture):
    share, api, _ = capture
    share.choose(None)
    share.set_modes(True, False)
    old = share._stream
    old_generation = share.generation
    share.stop()
    share.choose(None)
    share.set_modes(True, False)
    old.failed()
    assert share.question and not share.can_send(old_generation)
    share._events.invalidate()
    assert not share.title and not share.question


def test_cancel_and_no_selection_never_activate_capture(capture, monkeypatch):
    from src.core import screen_share as mod

    share, api, _ = capture
    monkeypatch.setattr(mod, "_pick", lambda *_: None)
    assert not share.choose(None)
    share.set_modes(True, True)
    assert not share.question and not share.observe and not api.starts


def test_brief_minimize_between_polls_expires_the_previous_frame(capture):
    share, api, selected = capture
    share.choose(None)
    share.set_modes(False, True)
    epoch = share.generation
    assert share._events.selected == selected
    share._events.minimized()
    assert not share.can_send(epoch)
    assert share.validate() and api.starts == 2
    assert not share.can_send(epoch)


@pytest.mark.parametrize("wake,state", [(7, "ready"), (18, "ready"), (18, "closed")])
def test_overlapping_session_lock_and_sleep_block_capture_until_target_rechecked(capture, wake, state):
    from types import SimpleNamespace
    from src.core.bridge_mixins.screen import ScreenBridgeMixin
    share, api, _ = capture
    share.choose(None)
    share.set_modes(True, True)
    epoch, notify = share.generation, share._events.notify
    frame = ScreenBridgeMixin._screen_frame_for(SimpleNamespace(_screen_share=share), "question", share.snapshot())
    assert frame.read() and api.reads == 1
    notify(0x02B1, 7)
    for message, code in ((0x0218, 4), (0x02B1, 8)):
        notify(message, code)
        assert share.generation > epoch and not share.can_send(share.generation)
        assert share.snapshot() is None and frame.read() is None and api.reads == api.stops == 1
    api.state = state
    notify(0x0218, wake)
    assert (share.snapshot() is not None) == (state == "ready")
    assert share.question == share.observe == bool(share.title) == (state == "ready")
    assert not share.can_send(epoch) and frame.read() is None


@pytest.mark.parametrize("recovers", [True, False])
def test_resume_retries_transient_window_surface_without_restarting_on_duplicate_wakes(capture, monkeypatch, recovers):
    from src.core import screen_share as mod

    share, api, _ = capture
    clock = [100.0]
    monkeypatch.setattr(mod, "monotonic", lambda: clock[0], raising=False)
    share.choose(None)
    share.set_modes(True, False)
    epoch, notify, factory = share.generation, share._events.notify, mod._WindowStream
    notify(0x0218, 4)
    attempts = []

    def start(target, failed):
        attempts.append(failed)
        if not recovers or len(attempts) == 1:
            raise RuntimeError("합성 표면 준비 중")
        return factory(target, failed)

    monkeypatch.setattr(mod, "_WindowStream", start)
    notify(0x0218, 18)
    notify(0x0218, 7)
    assert share.title and share.snapshot() is None and len(attempts) == 1
    assert not share.can_send(share.generation) and not share.can_send(epoch) and not api.reads
    clock[0] += 0.6
    assert (share.snapshot() is not None) == recovers and len(attempts) == 2
    attempts[0]()  # 폐기된 시도의 비동기 오류
    if recovers:
        notify(0x0218, 7)
        assert share.snapshot() is not None and api.starts == 2 and not share.error
    else:
        clock[0] += 10
        assert share.snapshot() is None and not share.title and share.error == "capture_unavailable"


@pytest.mark.parametrize("reason", ["sleep", "lock"])
def test_lost_resume_needs_native_recovery_and_an_interactive_desktop(capture, monkeypatch, reason):
    from src.core import screen_share as mod

    share, api, _ = capture
    clock = [100.0]
    monkeypatch.setattr(mod, "monotonic", lambda: clock[0], raising=False)
    share.choose(None)
    share.set_modes(True, False)
    epoch = share.generation
    share._events.notify(0x0218 if reason == "sleep" else 0x02B1, 4 if reason == "sleep" else 7)
    assert share.snapshot() is None
    api.unlocked = False
    clock[0] += 10
    assert share.snapshot() is None and not api.reads
    api.state = "locked"
    api.wake += 1
    api.unlocked = True
    assert share.snapshot() is None and not api.reads
    api.state = "ready"
    assert share.snapshot() is not None and not share.can_send(epoch)


def test_relock_while_the_capture_backend_opens_discards_the_new_stream(capture, monkeypatch):
    from src.core import screen_share as mod
    share, api, _ = capture
    share.choose(None)
    share.set_modes(True, False)
    notify, factory = share._events.notify, mod._WindowStream
    notify(0x02B1, 7)

    def start(target, failed):
        notify(0x02B1, 7)
        return factory(target, failed)

    monkeypatch.setattr(mod, "_WindowStream", start)
    notify(0x02B1, 8)
    assert api.stops == api.starts == 2 and share.snapshot() is None and not api.reads


def test_window_stream_releases_the_qt_window_wrapper():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QEvent
    from PyQt6.QtGui import QWindow
    from src.core.screen_share import _WindowStream

    window = QWindow()
    _WindowStream.close(SimpleNamespace(capture=Mock(), session=Mock(), window=window))
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
    assert sip.isdeleted(window)


@pytest.mark.parametrize("code", [2, 4, 6])
def test_disconnect_or_logoff_while_paused_ends_sharing(capture, code):
    share, api, _ = capture
    share.choose(None)
    share.set_modes(True, False)
    notify = share._events.notify
    notify(0x02B1, 7)
    notify(0x02B1, code)
    assert not share.title and share.snapshot() is None and api.reads == 0


def test_worker_detected_secure_desktop_expires_frame_even_if_it_returns_between_polls(capture):
    share, api, _ = capture
    share.choose(None)
    share.set_modes(True, False)
    epoch = share.generation
    api.state = "locked"
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert not pool.submit(share.can_send, epoch).result()
    api.state = "ready"
    assert share.generation > epoch and not share.can_send(epoch)
    assert share.snapshot() is not None and share.generation > epoch and api.stops == 1


@pytest.mark.parametrize("desktop_event_first", [True, False])
def test_secure_desktop_capture_error_retains_selection_until_ready(capture, desktop_event_first):
    share, api, target = capture
    share.choose(None)
    share.set_modes(True, False)
    old, epoch = share._stream, share.generation
    api.state = "locked"
    if desktop_event_first:
        share._events.session_change("desktop", None)
    old.failed()
    assert share.title == target.title and not share.can_send(epoch)
    assert share.snapshot() is None and api.reads == 0 and api.stops == 1
    api.state = "ready"
    assert share.snapshot() is not None and share.error == "" and api.starts == 2


def test_lock_during_monitor_capture_skips_remaining_screens(capture, monitors, monkeypatch):
    from src.core import screen_share as mod
    share, _, _ = capture
    monkeypatch.setattr(mod, "_pick", lambda *_: mod.MonitorSelection(monitors))
    assert share.choose(None)
    share.set_modes(True, False)
    first = monitors[0].screen
    grab = first.grabWindow

    def lock_after_grab(window):
        result = grab(window)
        share._events.notify(0x02B1, 7)
        return result

    monkeypatch.setattr(first, "grabWindow", lock_after_grab)
    assert share.snapshot() is None and share.snapshot() is None
    assert [m.screen.calls for m in monitors] == [1, 0, 0]
    monkeypatch.setattr(mod.QGuiApplication, "screens", lambda: [m.screen for m in monitors[1:]])
    share._events.notify(0x02B1, 8)
    assert not share.title and not share.question


def test_duplicate_titles_in_native_picker_select_the_second_identity():
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QListWidget
    from src.core.screen_share import _pick, _Target

    targets = [_Target(hwnd, 11, 17, "합성 창") for hwnd in (3, 9)]

    def accept_second():
        picker = QApplication.activeModalWidget()
        picker.findChild(QListWidget).setCurrentRow(1)
        picker.accept()

    QTimer.singleShot(0, accept_second)
    assert _pick(None, targets) is targets[1]


@pytest.fixture
def monitor_layout(monkeypatch):
    from PyQt6.QtCore import QRect
    from PyQt6.QtGui import QGuiApplication, QPixmap
    from src.core.screen_monitors import WindowsMonitors

    class Screen:
        def __init__(self, name, logical, ratio, physical, color):
            self.label, self.rect, self.ratio, self.color = name, QRect(*logical), ratio, color
            self.frame_size = physical[2:]
            self.calls = 0

        def name(self):
            return self.label

        def geometry(self):
            return QRect(self.rect)

        def devicePixelRatio(self):
            return self.ratio

        def grabWindow(self, window):
            assert window == 0
            self.calls += 1
            pixels = QPixmap(*self.frame_size)
            pixels.setDevicePixelRatio(self.ratio)
            pixels.fill(QColor(self.color))
            return pixels

    def layout(*rows):
        screens = [Screen(*row) for row in rows]
        monkeypatch.setattr(QGuiApplication, "screens", lambda: screens)
        native = {i: (rf"\\.\DISPLAY{i}", QRect(*row[3])) for i, row in enumerate(rows, 1)}
        api = WindowsMonitors.__new__(WindowsMonitors)
        api._handles = lambda: reversed(native)
        api.info = native.get
        return api, screens
    return layout


@pytest.fixture
def monitors(monitor_layout):
    api, _ = monitor_layout(*[(f"DISPLAY{i}", (x, 0, 800, 600), 1, (x, 0, 800, 600), color)
                              for i, x, color in [(1, -800, "red"), (2, 0, "green"), (3, 800, "blue")]])
    return tuple(api.options())


@pytest.mark.parametrize(("name", "origin", "frame_size"), [
    (r"\\.\display3", 1920, (1201, 899)), ("합성 패널", 960, (800, 600))])
def test_mixed_dpi_resolves_physical_displays_and_composes_checked_frames(monitor_layout, name, origin, frame_size):
    from src.core.screen_monitors import MonitorSelection

    api, screens = monitor_layout(
        ("합성 패널 (2)", (-799, -160, 800, 600), 1.5, (-1200, -240, 1199, 900), "red"),
        ("합성 패널 (1)", (0, 0, 960, 540), 2, (0, 0, 1920, 1080), "green"),
        (name, (origin, 0, 960, 720), 1.25, (1920, 0, 1200, 900), "blue"))
    screens[0].frame_size = frame_size
    available = api.options()
    assert [m.handle for m in available] == [1, 2, 3]
    image = MonitorSelection((available[0], available[2])).image()
    assert image is not None and image.width() == 1280
    assert [image.pixelColor(x, image.height() // 2) for x in (0, 640, 1279)] == [
        QColor("red"), QColor("black"), QColor("blue")]
    assert [s.calls for s in screens] == [1, 0, 1]


def test_neighbor_scale_does_not_hide_displays_with_distinct_native_origins(monitor_layout):
    api, screens = monitor_layout(
        ("고해상도 화면", (-3840, 0, 1920, 1080), 2, (-3840, 0, 3840, 2160), "red"),
        ("보조 화면", (1920, 0, 1920, 1080), 1, (1920, 0, 1920, 1080), "green"),
        ("보조 화면", (3840, 0, 1920, 1080), 1, (3840, 0, 1920, 1080), "blue"))
    assert [(m.handle, m.screen) for m in api.options()] == list(enumerate(screens, 1))


@pytest.mark.parametrize(("right_x", "handles"), [(3840, (1, 2, 3)), (6400, (1,))])
def test_same_sized_panels_require_a_consistent_capture_mapping(monitor_layout, right_x, handles):
    from src.core.screen_monitors import MonitorSelection
    rows = [(0, 2, 0, "red"), (960, 2, 1920, "green"), (1920, 1, right_x, "blue")]
    api, _ = monitor_layout(*[("합성 패널", (x, 0, 1920 // ratio, 1080 // ratio), ratio,
                               (native_x, 0, 1920, 1080), color) for x, ratio, native_x, color in rows])
    available = api.options()
    assert tuple(m.handle for m in available) == handles
    for monitor in available:
        assert MonitorSelection((monitor,)).image().pixelColor(0, 0) == QColor(rows[monitor.handle - 1][-1])


def test_monitor_names_or_positions_must_identify_one_device(monitor_layout):
    api, _ = monitor_layout(
        ("DISPLAY9", (0, 0, 80, 60), 1, (0, 0, 80, 60), "red"),
        ("합성 패널", (350, 0, 40, 30), 2, (500, 0, 80, 60), "green"),
        ("합성 패널", (400, 0, 40, 30), 2, (600, 0, 80, 60), "blue"))
    assert api.options() == []


def test_explicit_device_disambiguates_another_display_with_the_same_size(monitor_layout):
    api, _ = monitor_layout(
        ("DISPLAY1", (800, 0, 400, 300), 1.5, (1200, 0, 600, 450), "red"),
        ("합성 패널", (1200, 0, 600, 450), 1, (1800, 0, 600, 450), "blue"),
        ("합성 기본 패널", (0, 0, 800, 600), 1.5, (0, 0, 1200, 900), "green"))
    assert [m.handle for m in api.options()] == [1, 2, 3]


def test_replaced_screen_or_wrong_frame_size_returns_no_image(monitors, monkeypatch):
    from copy import copy
    from PyQt6.QtGui import QGuiApplication
    from src.core.screen_monitors import MonitorSelection

    selection = MonitorSelection(monitors[:1])
    screen = monitors[0].screen
    screen.frame_size = (810, 600)
    assert selection.image() is None
    screen.frame_size = (800, 600)
    monkeypatch.setattr(QGuiApplication, "screens", lambda: [copy(screen)])
    assert selection.image() is None and screen.calls == 1


def test_oversized_monitor_and_capture_buffer_are_rejected_before_conversion(monitor_layout):
    from unittest.mock import Mock
    from PyQt6.QtCore import QSize
    from src.core.screen_monitors import MonitorSelection

    api, screens = monitor_layout(("DISPLAY1", (0, 0, 8001, 8000), 1, (0, 0, 8001, 8000), "red"),
                                  ("DISPLAY2", (8001, 0, 8000, 8000), 1, (8001, 0, 8000, 8000), "green"))
    available = api.options()
    assert [m.handle for m in available] == [2]
    large = Mock()
    large.size.return_value, large.isNull.return_value = QSize(8001, 8000), False
    screens[1].grabWindow = lambda _: large
    assert MonitorSelection(tuple(available)).image() is None
    large.toImage.assert_not_called()


@pytest.mark.parametrize("rows", [(0,), (1,), (0, 1), (0, 2)])
def test_monitor_picker_requires_explicit_selection_and_captures_only_checked_displays(
        monitors, rows):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QTabWidget
    from src.core.screen_share import _pick, _Target

    enabled = []

    def select():
        picker = QApplication.activeModalWidget()
        tabs = picker.findChild(QTabWidget)
        listing = tabs.currentWidget()
        ok = picker.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        enabled.append(ok.isEnabled())
        for row in rows:
            listing.item(row).setCheckState(Qt.CheckState.Checked)
        enabled.append(ok.isEnabled())
        picker.accept()

    QTimer.singleShot(0, select)
    chosen = _pick(None, [*monitors, _Target(7, 8, 9, "합성 창")])
    assert enabled == [False, True]
    assert chosen.monitors == tuple(monitors[i] for i in rows)
    image = chosen.image()
    assert [m.screen.calls for m in monitors] == [int(i in rows) for i in range(3)]
    assert image.width() <= 1280
    assert image.pixelColor(0, 0) == QColor(monitors[rows[0]].screen.color)
    assert image.pixelColor(image.width() - 1, 0) == QColor(monitors[rows[-1]].screen.color)
    if rows == (0, 2):
        assert image.pixelColor(image.width() // 2, image.height() // 2) == QColor("black")


def test_window_tab_ignores_checked_monitors(monitors):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QTabWidget
    from src.core.screen_share import _pick, _Target

    def select_window():
        picker = QApplication.activeModalWidget()
        tabs = picker.findChild(QTabWidget)
        tabs.currentWidget().item(0).setCheckState(Qt.CheckState.Checked)
        tabs.setCurrentIndex(1)
        tabs.currentWidget().setCurrentRow(0)
        picker.accept()

    window = _Target(3, 11, 17, "합성 창")
    QTimer.singleShot(0, select_window)
    assert _pick(None, [*monitors, window]) is window
    assert all(m.screen.calls == 0 for m in monitors)


def test_failed_monitor_capture_discards_whole_image(monitors, monkeypatch):
    from PyQt6.QtGui import QPixmap
    from src.core.screen_monitors import MonitorSelection

    monkeypatch.setattr(monitors[1].screen, "grabWindow", lambda _: QPixmap())
    assert MonitorSelection(monitors[:2]).image() is None
    assert monitors[2].screen.calls == 0


def test_stale_qt_screen_origin_is_rejected_before_capture(monitors):
    from src.core.screen_monitors import MonitorSelection

    monitors[0].screen.rect.moveLeft(monitors[1].rect.x())
    assert MonitorSelection(monitors[:1]).image() is None
    assert not monitors[0].screen.calls


def test_monitor_session_stops_on_disconnect_and_invalidates_pending_frames(capture, monitors, monkeypatch):
    from src.core import screen_share as mod
    from src.core.screen_monitors import MonitorSelection

    share, api, _ = capture
    chosen = MonitorSelection(monitors[:2])
    monkeypatch.setattr(mod, "_pick", lambda *_: chosen)
    monkeypatch.setattr(mod.QGuiApplication, "screens", lambda: [m.screen for m in monitors])
    assert share.choose(None)
    share.set_modes(True, True)
    assert share.snapshot() is not None
    assert api.starts == 0
    generation = share.generation
    share._screen_removed(monitors[2].screen)
    assert share.can_send(generation)
    share._screen_removed(monitors[0].screen)
    assert not share.can_send(generation)
    assert not share.question and not share.observe and share.snapshot() is None


def test_monitor_native_guard_rejects_changed_device_or_geometry(monitors):
    from types import SimpleNamespace
    from src.core.screen_monitors import MonitorSelection
    from src.core.screen_share import _Windows

    selected = MonitorSelection(monitors[:2])
    current = {m.handle: (m.device, m.rect) for m in monitors}
    api = SimpleNamespace(interactive=lambda: True,
                          monitors=SimpleNamespace(info=current.get))
    assert _Windows.status(api, selected) == "ready"
    current[monitors[1].handle] = ("다른 장치", monitors[1].rect)
    assert _Windows.status(api, selected) == "closed"
    current[monitors[1].handle] = (monitors[1].device, monitors[2].rect)
    assert _Windows.status(api, selected) == "closed"
    api.interactive = lambda: False
    assert _Windows.status(api, selected) == "locked"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 전용 창 캡처")
def test_only_windows_graphics_capture_frames_are_accepted():
    from PyQt6.QtMultimedia import QVideoFrame, QVideoFrameFormat
    from PyQt6.QtCore import QSize
    from src.core.screen_share import _window_image

    for pixel, allowed in [
        (QVideoFrameFormat.PixelFormat.Format_BGRX8888, False),
        (QVideoFrameFormat.PixelFormat.Format_RGBX8888, True),
    ]:
        frame = QVideoFrame(QVideoFrameFormat(QSize(8, 8), pixel))
        assert (_window_image(frame) is not None) == allowed


@pytest.mark.skipif(
    os.environ.get("ENE_TEST_NATIVE_WINDOW_CAPTURE") != "1" or sys.platform != "win32",
    reason="대화형 Windows 데스크톱에서 합성 창만 사용하도록 명시한 경우에 실행",
)
def test_native_covered_window_never_includes_foreground(monkeypatch):
    import ctypes
    from ctypes import wintypes
    import subprocess
    import time

    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QWidget
    from src.core import screen_share as mod

    # 별도 앱의 합성 창을 가린 뒤에도 서로 다른 두 색의 새 프레임을 받아야 한다.
    child_code = """
from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QWidget
from itertools import cycle
import os
app = QApplication([])
class TestWindow(QWidget):
    def changeEvent(self, event):
        global colors
        if (event.type() == QEvent.Type.WindowStateChange
                and event.oldState() & Qt.WindowState.WindowMinimized and not self.isMinimized()):
            colors = cycle(['#ffff00'])
        super().changeEvent(event)
w = TestWindow(None, Qt.WindowType.FramelessWindowHint)
w.setWindowTitle('합성 창')
w.setGeometry(80, 80, 160, 120)
colors = cycle(['#00ff00', '#0000ff'])
def paint():
    w.setStyleSheet('background-color: ' + next(colors))
paint()
w.show()
timer = QTimer()
timer.timeout.connect(paint)
timer.start(350)
print(os.getpid(), int(w.winId()), flush=True)
QTimer.singleShot(20000, app.quit)
app.exec()
"""
    process = subprocess.Popen([sys.executable, "-c", child_code], stdout=subprocess.PIPE, text=True)
    cover = QWidget(None, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
    share = mod.ScreenShare()
    try:
        child_pid, hwnd = map(int, process.stdout.readline().split())
        pid = wintypes.DWORD()
        tid = share._api.owner(hwnd, ctypes.byref(pid))
        assert pid.value == child_pid
        # 실제 데스크톱의 다른 제목을 열거하지 않고 합성 창만 선택 목록에 주입한다.
        monkeypatch.setattr(share._api, "enum", lambda collect, _: collect(hwnd, 0))
        monkeypatch.setattr(mod, "_pick", lambda parent, targets: next(
            t for t in targets if isinstance(t, mod._Target) and t.hwnd == hwnd))
        assert share.choose(None)
        assert share._target.tid == tid and share.title == "합성 창"
        cover.setStyleSheet("background-color: #ff0000")
        cover.setGeometry(60, 60, 220, 180)
        cover.show()
        cover.raise_()
        QTest.qWait(400)
        user = ctypes.WinDLL("user32")
        foreground_at = user.WindowFromPoint
        foreground_at.argtypes, foreground_at.restype = [wintypes.POINT], wintypes.HWND
        rect = wintypes.RECT()
        assert user.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
        center = wintypes.POINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        assert foreground_at(center) == int(cover.winId())
        share.set_modes(True, True)
        colors = set()
        deadline = time.monotonic() + 6
        while len(colors) < 2 and time.monotonic() < deadline:
            QTest.qWait(60)
            image = share.snapshot()
            if image is not None:
                colors.add(image.pixelColor(image.width() // 2, image.height() // 2).name())
        assert colors == {"#00ff00", "#0000ff"}
        generation = share.generation
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(share.can_send, generation).result()
        user.ShowWindow(wintypes.HWND(hwnd), 6)
        assert not share.can_send(generation) and share.snapshot() is None
        assert share.generation != generation
        QTest.qWait(250)
        user.ShowWindow(wintypes.HWND(hwnd), 9)
        deadline = time.monotonic() + 5
        restored = False
        while time.monotonic() < deadline and not restored:
            QTest.qWait(60)
            image = share.snapshot()
            restored = image is not None and image.pixelColor(
                image.width() // 2, image.height() // 2
            ).name() == "#ffff00"
        assert restored and not share.can_send(generation)
        assert share.can_send(share.generation)
        user.PostMessageW(wintypes.HWND(hwnd), 0x0010, 0, 0)
        process.wait(timeout=5)
        assert share.snapshot() is None and not share.title
    finally:
        share.stop()
        cover.close()
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        process.stdout.close()

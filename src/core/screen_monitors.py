"""사용자가 고른 Windows 모니터를 확인하고 한 장의 화면으로 합친다."""

import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from math import isfinite

from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtGui import QGuiApplication, QImage, QPainter, QScreen

from .i18n import tr


def _safe_size(size):
    return not size.isEmpty() and size.width() * size.height() <= 64_000_000


def _matches_size(size, physical, ratio=1):
    return (not size.isEmpty() and isfinite(ratio) and ratio > 0
            and abs(size.width() * ratio - physical.width()) <= 2
            and abs(size.height() * ratio - physical.height()) <= 2)


def _matches_origin(origin, physical, ratio=1):
    return (abs(origin.x() * ratio - physical.x()) <= 2
            and abs(origin.y() * ratio - physical.y()) <= 2)


def _display_number(name):
    device = name.casefold().removeprefix("\\\\.\\")
    return device[7:] if device.startswith("display") and device[7:].isdecimal() else ""


def _axis_signs(rect):
    return tuple((v > 2) - (v < -2) for v in (rect.x(), rect.y()))


@dataclass(frozen=True)
class Monitor:
    handle: int
    device: str
    rect: QRect
    screen: QScreen = field(repr=False)
    title: str
    qt_name: str = field(repr=False)
    qt_origin: QPoint = field(repr=False)

    def current_scale(self, screens):
        """선택한 화면이 같은 배치에 남아 있을 때만 현재 배율을 돌려준다."""
        if not any(screen is self.screen for screen in screens):
            return None
        try:
            geometry = self.screen.geometry()
            ratio = self.screen.devicePixelRatio()
            if (self.screen.name() != self.qt_name or not _safe_size(self.rect.size())
                    or not _matches_origin(geometry.topLeft(), self.qt_origin)
                    or not _matches_size(geometry.size(), self.rect.size(), ratio)):
                return None
            return ratio
        except RuntimeError:
            # 연결 해제 도중 Qt가 화면 객체를 먼저 폐기할 수 있다.
            return None

    def grab(self):
        ratio = self.current_scale(QGuiApplication.screens())
        if ratio is None:
            return None
        try:
            pixels = self.screen.grabWindow(0)
        except RuntimeError:
            return None
        if pixels is None or pixels.isNull() or not _safe_size(pixels.size()):
            return None
        if any(_matches_size(pixels.size(), self.rect.size(), scale) for scale in (1, ratio)):
            return pixels
        return None


@dataclass(frozen=True)
class MonitorSelection:
    monitors: tuple[Monitor, ...]

    @property
    def title(self):
        return ", ".join(m.title for m in self.monitors)

    def image(self, *, authorized=None):
        # 선택 사이에 놓인 다른 모니터는 읽지 않고 빈 공간으로 남긴다.
        bounds = QRect()
        for monitor in self.monitors:
            bounds = bounds.united(monitor.rect)
        if bounds.isEmpty():
            return None
        scale = min(1, 1280 / max(bounds.width(), bounds.height()))
        canvas = QImage(max(1, round(bounds.width() * scale)), max(1, round(bounds.height() * scale)),
                        QImage.Format.Format_RGB32)
        canvas.fill(Qt.GlobalColor.black)
        with QPainter(canvas) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.scale(canvas.width() / bounds.width(), canvas.height() / bounds.height())
            painter.translate(-bounds.left(), -bounds.top())
            for monitor in self.monitors:
                if authorized is not None and not authorized():
                    return None
                pixels = monitor.grab()
                if pixels is None:
                    return None
                painter.drawPixmap(monitor.rect, pixels, pixels.rect())
        return canvas


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT),
                ("flags", wt.DWORD), ("device", wt.WCHAR * 32)]


class WindowsMonitors:
    def __init__(self, user):
        rect_ptr = ctypes.POINTER(wt.RECT)
        self._callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, rect_ptr, wt.LPARAM)
        self._enum = user.EnumDisplayMonitors
        self._enum.argtypes, self._enum.restype = [wt.HDC, rect_ptr, self._callback, wt.LPARAM], wt.BOOL
        self._info = user.GetMonitorInfoW
        self._info.argtypes, self._info.restype = [wt.HMONITOR, ctypes.POINTER(_MonitorInfo)], wt.BOOL

    def info(self, handle):
        data = _MonitorInfo()
        data.size = ctypes.sizeof(data)
        if not handle or not self._info(handle, ctypes.byref(data)):
            return None
        box = data.bounds
        return data.device, QRect(box.left, box.top, box.right - box.left, box.bottom - box.top)

    def _handles(self):
        handles = []

        @self._callback
        def collect(handle, _dc, _rect, _data):
            handles.append(handle)
            return True

        return handles if self._enum(None, None, collect, 0) else []

    def options(self):
        native = {h: info for h in self._handles()
                  if (info := self.info(h)) and info[0] and _safe_size(info[1].size())}
        screens = QGuiApplication.screens()
        scales = {1, *(s.devicePixelRatio() for s in screens)}
        numbers = {s: _display_number(s.name()) for s in screens}
        reserved = set(numbers.values()) - {""}
        choices = {}
        for screen in screens:
            geometry, ratio = screen.geometry(), screen.devicePixelRatio()
            matches = [h for h, (_, rect) in native.items()
                       if _matches_size(geometry.size(), rect.size(), ratio)]
            if number := numbers[screen]:
                choices[screen] = [h for h in matches if number == _display_number(native[h][0])]
            else:
                # Qt가 제품명만 주면 확정된 장치를 제외하고 크기와 배치를 확인한다.
                matches = [h for h in matches if _display_number(native[h][0]) not in reserved]
                choices[screen] = [h for h in matches if any(
                    _matches_origin(geometry.topLeft(), native[h][1].topLeft(), scale) for scale in scales)]
                # 여러 배율이 누적된 원점에는 일정한 변환이 없다. 전체 목록에서 방향까지 유일해야 한다.
                if not choices[screen] and len(scales) > 1 and len(native) == len(screens):
                    choices[screen] = [h for h in matches if _axis_signs(geometry) == _axis_signs(native[h][1])]
        monitors = []
        for screen, handles in choices.items():
            if len(handles) != 1 or sum(handles[0] in others for others in choices.values()) != 1:
                continue
            handle = handles[0]
            device, rect = native[handle]
            number = _display_number(device)
            title = tr("screen.monitor", number=number) if number else screen.name()
            monitors.append(Monitor(handle, device, rect, screen, title,
                                    screen.name(), screen.geometry().topLeft()))
        return monitors

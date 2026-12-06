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


def _match_layout(choices):
    """같은 물리 장치를 후보로 삼는 화면들은 일대일 대응이 확정되어야 노출한다."""
    selected = {}
    while choices:
        screen, edges = choices.popitem()
        group, handles = {screen: edges}, set(edges)
        while peers := [s for s, links in choices.items() if not handles.isdisjoint(links)]:
            for s in peers:
                group[s] = choices.pop(s)
                handles.update(group[s])

        for rank in sorted({r for links in group.values() for r in links.values()}):
            remaining = {s: {h for h, r in links.items() if r <= rank} for s, links in group.items()}
            mapping = {}
            # 후보가 하나뿐인 화면을 동시에 확정한다. 모순되거나 여러 배치가 가능하면 추측하지 않는다.
            while remaining and all(remaining.values()):
                fixed = {s: next(iter(h)) for s, h in remaining.items() if len(h) == 1}
                taken = set(fixed.values())
                if not fixed or len(taken) != len(fixed):
                    break
                mapping.update(fixed)
                remaining = {s: h - taken for s, h in remaining.items() if s not in fixed}
            if not remaining:
                selected.update(mapping)
                break
    return selected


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
                choices[screen] = {h: 0 for h in matches if number == _display_number(native[h][0])}
                continue
            matches = [h for h in matches if _display_number(native[h][0]) not in reserved]
            # Windows의 Qt는 보통 원점을 물리 좌표로 유지한다. 다른 화면 배율은 배치 전체의 보조 증거다.
            origins = {}
            for h in matches:
                for rank, factors in enumerate(((1,), (ratio,), scales), 1):
                    if any(_matches_origin(geometry.topLeft(), native[h][1].topLeft(), scale) for scale in factors):
                        origins[h] = rank
                        break
            if not origins and len(scales) > 1 and len(native) == len(screens):
                origins = {h: 4 for h in matches if _axis_signs(geometry) == _axis_signs(native[h][1])}
            choices[screen] = origins
        selected = _match_layout(choices)
        monitors = []
        for screen in screens:
            if screen not in selected:
                continue
            handle = selected[screen]
            device, rect = native[handle]
            number = _display_number(device)
            title = tr("screen.monitor", number=number) if number else screen.name()
            monitors.append(Monitor(handle, device, rect, screen, title,
                                    screen.name(), screen.geometry().topLeft()))
        return monitors

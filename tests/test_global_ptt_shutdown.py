from __future__ import annotations

import sys
import threading
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QCoreApplication, QTimer

from src.core import global_ptt as global_ptt_module
from src.core.global_ptt import GlobalPTTController, _STTWorker
from src.core.stt_service import SharedSttService


@pytest.fixture(scope="module")
def qapp() -> QCoreApplication:
    return QCoreApplication.instance() or QCoreApplication([])


class _BlockingSTTService:
    def __init__(self, result: str = "가상의 음성 입력") -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.result = result

    def transcribe_pcm16(self, _pcm_bytes: bytes) -> str:
        self.entered.set()
        assert self.release.wait(timeout=3)
        return self.result


def _running_controller() -> tuple[
    GlobalPTTController, _STTWorker, _BlockingSTTService
]:
    controller = GlobalPTTController({"enable_global_ptt": False})
    service = _BlockingSTTService()
    worker = _STTWorker(service, b"\x00\x01" * 1600)
    controller._stt_worker = worker
    controller._is_transcribing = True
    worker.finished_text.connect(controller._on_transcription_ready)
    worker.failed.connect(controller._on_transcription_failed)
    worker.start()
    assert service.entered.wait(timeout=1)
    return controller, worker, service


def _process_events_until(
    qapp: QCoreApplication, predicate, timeout: float = 2.0
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    qapp.processEvents()
    assert predicate()


@pytest.fixture
def input_devices(qapp, monkeypatch):
    """운영체제 입력과 음성 인식을 대체하고 실제 단축키·녹음 경로를 실행한다."""
    listeners = []

    def register(**callbacks):
        listener = Mock(**callbacks)
        listeners.append(listener)
        return listener

    keyboard = ModuleType("pynput.keyboard")
    keyboard.Listener = register
    pynput = ModuleType("pynput")
    pynput.keyboard = keyboard
    mic = Mock()
    monkeypatch.setitem(sys.modules, "pynput", pynput)
    monkeypatch.setitem(sys.modules, "pynput.keyboard", keyboard)
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawInputStream=mic))
    model = Mock()
    model.transcribe.return_value = ([SimpleNamespace(text="합성 음성")], None)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Mock(return_value=model)))
    service = Mock(wraps=SharedSttService())
    monkeypatch.setattr(global_ptt_module, "shared_stt_service", lambda: service)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(global_ptt_module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    deadline = QTimer()
    monkeypatch.setattr(global_ptt_module, "QTimer", lambda parent: deadline)
    controller = GlobalPTTController()
    yield SimpleNamespace(
        controller=controller, listeners=listeners, service=service,
        mic=mic, model=model, clock=clock, deadline=deadline,
    )
    controller.shutdown()


def test_settings_rebind_the_hotkey_once_and_cancel_an_active_recording(input_devices):
    devices = input_devices
    controller = devices.controller
    started, discarded = [], []
    controller.recording_started.connect(started.append)
    controller.recording_discarded.connect(discarded.append)
    settings = {
        "enable_global_ptt": True, "global_ptt_hotkey": "Control + F8",
        "stt_model_size": "tiny", "stt_device": "cpu",
        "stt_compute_type": "int8", "stt_language": "en",
    }
    controller.apply_settings(settings)
    controller.apply_settings({**settings, "global_ptt_hotkey": "ctrl+f8"})
    first, = devices.listeners
    first.start.assert_called_once()
    first.stop.assert_not_called()
    devices.service.configure.assert_called_once_with(
        model_size="tiny", device="cpu", compute_type="int8", language="en",
    )

    f8 = SimpleNamespace(name="f8")
    first.on_press(f8)
    first.on_release(f8)
    assert started == []
    first.on_press(SimpleNamespace(name="ctrl_l"))
    first.on_press(f8)
    first.on_press(f8)
    assert len(started) == 1

    changed = {**settings, "global_ptt_hotkey": "alt"}
    controller.apply_settings(changed)
    first.stop.assert_called_once()
    assert discarded == started
    devices.mic.return_value.close.assert_called_once()
    _, second = devices.listeners
    second.on_press(f8)
    assert len(started) == 1
    second.on_press(SimpleNamespace(name="alt_l"))
    assert len(started) == 2

    controller.apply_settings({**changed, "enable_global_ptt": False})
    second.stop.assert_called_once()
    assert discarded == started
    controller.shutdown()
    devices.service.configure.reset_mock()
    controller.apply_settings(settings)
    assert devices.listeners == [first, second]
    devices.service.configure.assert_not_called()


@pytest.mark.parametrize(
    ("minimum", "maximum", "min_sec", "max_sec"),
    [("입력 오류", None, 0.25, 30), (-2, 0, 0.1, 1), (9, 90, 3, 90), (0.25, 500, 0.25, 300)],
)
def test_settings_bound_recording_length_and_transcribe_audio_at_timeout(
    input_devices, qapp, minimum, maximum, min_sec, max_sec
):
    devices = input_devices
    controller = devices.controller
    started, discarded, transcripts = [], [], []
    controller.recording_started.connect(started.append)
    controller.recording_discarded.connect(discarded.append)
    controller.transcription_ready.connect(lambda text, token: transcripts.append((text, token)))
    controller.apply_settings({"stt_min_record_sec": minimum, "stt_max_record_sec": maximum})
    controller.apply_settings({"stt_min_record_sec": min_sec, "stt_max_record_sec": max_sec})
    listener, = devices.listeners
    trigger = SimpleNamespace(name="alt_l")

    def record_for(seconds):
        listener.on_press(trigger)
        assert devices.deadline.isActive()
        assert devices.deadline.interval() == max_sec * 1000
        pcm = b"\x01\x00" * round(16_000 * seconds)
        devices.mic.call_args.kwargs["callback"](pcm, len(pcm) // 2, None, None)
        devices.clock.now += seconds
        return len(pcm) // 2

    record_for(min_sec - 0.01)
    listener.on_release(trigger)
    assert discarded == started
    devices.service.transcribe_pcm16.assert_not_called()

    released_frames = record_for(max(min_sec + 0.01, max_sec / 2))
    listener.on_release(trigger)
    _process_events_until(qapp, lambda: len(transcripts) == 1)
    timed_frames = record_for(max_sec)
    devices.deadline.timeout.emit()
    _process_events_until(qapp, lambda: len(transcripts) == 2)
    assert transcripts == [("합성 음성", token) for token in started[1:]]
    model_frames = [call.kwargs["audio"].size for call in devices.model.transcribe.call_args_list]
    assert model_frames == [released_frames, timed_frames]
    assert not devices.deadline.isActive()


@pytest.mark.parametrize("limit_ms", [1000, 1001])
def test_conflicting_limits_transcribe_at_the_announced_deadline(input_devices, qapp, limit_ms):
    devices = input_devices
    controller = devices.controller
    limit_sec = limit_ms / 1000
    controller.apply_settings({"stt_min_record_sec": 3, "stt_max_record_sec": limit_sec})
    notices, transcripts, completed = [], [], []
    controller.notice.connect(lambda text, level: notices.append((text, level)))
    controller.recording_completed.connect(completed.append)
    controller.transcription_ready.connect(lambda text, token: transcripts.append((text, token)))

    listener, = devices.listeners
    listener.on_press(SimpleNamespace(name="alt_l"))
    assert devices.deadline.interval() == limit_ms
    pcm = b"\x10\x00" * (16 * limit_ms)
    devices.mic.call_args.kwargs["callback"](pcm, len(pcm) // 2, None, None)
    devices.clock.now += limit_sec
    devices.deadline.timeout.emit()

    assert len(completed) == 1
    _process_events_until(qapp, lambda: bool(transcripts))
    assert transcripts == [("합성 음성", completed[0])]
    devices.service.transcribe_pcm16.assert_called_once_with(pcm)
    assert any(f"({limit_sec:g}초)" in text and level == "info" for text, level in notices)


def test_shutdown_does_not_call_qthread_wait_and_returns_promptly(qapp, monkeypatch):
    controller, worker, service = _running_controller()
    original_wait = worker.wait
    wait_calls: list[tuple] = []

    def forbidden_wait(*args, **kwargs):
        wait_calls.append((args, kwargs))
        raise AssertionError("GUI 종료 경로에서 QThread.wait를 호출하면 안 됩니다.")

    monkeypatch.setattr(worker, "wait", forbidden_wait)
    started_at = time.monotonic()
    try:
        controller.shutdown()
        elapsed = time.monotonic() - started_at
        assert elapsed < 0.2
        assert wait_calls == []
        assert worker.isInterruptionRequested()
    finally:
        service.release.set()
        original_wait(2000)
        qapp.processEvents()


def test_shutdown_retains_running_worker_until_cleanup_and_ignores_late_result(qapp):
    controller, worker, service = _running_controller()
    emitted: list[str] = []
    controller.transcription_ready.connect(emitted.append)

    controller.shutdown()

    assert worker in global_ptt_module._DRAINING_STT_WORKERS
    assert controller._stt_worker is None
    assert controller._is_transcribing is False

    service.release.set()
    _process_events_until(
        qapp,
        lambda: worker not in global_ptt_module._DRAINING_STT_WORKERS,
    )

    assert emitted == []
    assert worker.pcm_bytes == b""


def test_shutdown_is_idempotent_for_running_worker(qapp, monkeypatch):
    controller, worker, service = _running_controller()
    interruption_calls = 0
    quit_calls = 0
    original_request_interruption = worker.requestInterruption
    original_quit = worker.quit

    def request_interruption_once():
        nonlocal interruption_calls
        interruption_calls += 1
        original_request_interruption()

    def quit_once():
        nonlocal quit_calls
        quit_calls += 1
        original_quit()

    monkeypatch.setattr(worker, "requestInterruption", request_interruption_once)
    monkeypatch.setattr(worker, "quit", quit_once)

    controller.shutdown()
    controller.shutdown()

    assert interruption_calls == 1
    assert quit_calls == 1

    service.release.set()
    _process_events_until(
        qapp,
        lambda: worker not in global_ptt_module._DRAINING_STT_WORKERS,
    )

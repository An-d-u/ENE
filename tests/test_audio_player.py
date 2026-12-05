import builtins
import importlib
import sys
import tempfile
import time
import wave
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QBuffer, QIODevice, QObject, pyqtSignal
from PyQt6.QtTest import QTest

from src.core.audio_player import AudioPlayer


class _PcmBuffer(QBuffer):
    def __init__(self, capacity):
        super().__init__()
        self.capacity = capacity
        self.played = b""
        self.open(QIODevice.OpenModeFlag.WriteOnly)

    def bytes_free(self):
        return self.capacity - (self.size() - len(self.played))

    def write(self, data):
        return super().write(data[:self.bytes_free()])


class _MemorySink(QObject):
    stateChanged = pyqtSignal(object)

    def __init__(self, audio, capacity=4096):
        super().__init__()
        self.audio = audio
        self.buffer = _PcmBuffer(capacity)
        self.error = Mock(return_value=audio.Error.NoError)
        self.stop = Mock()
        self.setVolume = Mock()

    def bytesFree(self):
        return self.buffer.bytes_free()

    def bufferSize(self):
        return self.buffer.capacity

    def state(self):
        if self.bytesFree() == self.bufferSize():
            return self.audio.State.IdleState
        return self.audio.State.ActiveState

    def start(self):
        return self.buffer

    def consume(self, *, notify=True):
        self.buffer.played = bytes(self.buffer.data())
        if notify:
            self.stateChanged.emit(self.audio.State.IdleState)


@pytest.fixture
def outputs(monkeypatch, tmp_path):
    """Qt의 형식과 버퍼는 그대로 쓰고 재생 장치만 메모리 출력으로 바꾼다."""
    from PyQt6 import QtMultimedia as qt

    class MediaEvents(QObject):
        playbackStateChanged = pyqtSignal(qt.QMediaPlayer.PlaybackState)
        mediaStatusChanged = pyqtSignal(qt.QMediaPlayer.MediaStatus)
        errorOccurred = pyqtSignal(qt.QMediaPlayer.Error, str)

    media = Mock(spec=qt.QMediaPlayer)
    media_events = MediaEvents()
    media.playbackStateChanged = media_events.playbackStateChanged
    media.mediaStatusChanged = media_events.mediaStatusChanged
    media.errorOccurred = media_events.errorOccurred
    states = qt.QMediaPlayer.PlaybackState
    media.playbackState.return_value = states.StoppedState

    def set_playback_state(state):
        media.playbackState.return_value = state
        media_events.playbackStateChanged.emit(state)

    media.play.side_effect = lambda: set_playback_state(states.PlayingState)
    media.stop.side_effect = lambda: set_playback_state(states.StoppedState)
    media_factory = Mock(
        return_value=media, PlaybackState=states,
        MediaStatus=qt.QMediaPlayer.MediaStatus, Error=qt.QMediaPlayer.Error,
    )
    default = Mock(id=lambda: b"\x01", description=lambda: "기본 출력")
    selected = Mock(id=lambda: b"\x02", description=lambda: "선택한 출력")
    devices = Mock()
    devices.audioOutputs.return_value = [default, selected]
    devices.defaultAudioOutput.return_value = default
    output = Mock(spec=qt.QAudioOutput)
    output.volume.side_effect = lambda: output.setVolume.call_args.args[0]
    sink = _MemorySink(qt.QAudio)
    sink_factory = Mock(return_value=sink)

    monkeypatch.setattr(qt, "QMediaDevices", devices)
    monkeypatch.setattr(qt, "QMediaPlayer", media_factory)
    monkeypatch.setattr(qt, "QAudioOutput", lambda: output)
    monkeypatch.setattr(qt, "QAudioSink", sink_factory)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    player = AudioPlayer()
    yield SimpleNamespace(
        player=player, media=media, sink=sink, sink_factory=sink_factory,
        buffer=sink.buffer, default=default, selected=selected,
    )
    player.cleanup()


def _synthetic_wav(samples):
    buffer = BytesIO()
    with wave.open(buffer, "wb") as recording:
        recording.setparams((1, 2, 8000, 0, "NONE", ""))
        recording.writeframes(samples)
    return buffer.getvalue()


def test_play_replaces_the_file_and_stop_announces_inactivity_once(outputs):
    player = outputs.player
    active = []
    player.playback_active_changed.connect(active.append)
    first = _synthetic_wav(b"\x00\x00" * 8)
    second = _synthetic_wav(b"\x10\x00" * 8)

    player.play(first)
    previous = Path(outputs.media.setSource.call_args.args[0].toLocalFile())
    assert previous.read_bytes() == first
    player.play(second)
    current = Path(outputs.media.setSource.call_args.args[0].toLocalFile())
    assert current != previous
    assert current.read_bytes() == second

    deadline = time.monotonic() + 2
    while previous.exists() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert not previous.exists()
    player.stop()
    player.stop()
    assert active == [True, False, True, False]
    player.cleanup()
    assert not current.exists()


@pytest.mark.parametrize(
    ("device_id", "rate", "channels", "width", "format_name"),
    [("02", 48000, 2, 1, "UInt8"), ("ff", 0, 0, 2, "Int16"), ("", 16000, 1, 4, "Int32")],
)
def test_stream_routes_pcm_to_the_requested_output_and_stops_once(
    outputs, device_id, rate, channels, width, format_name
):
    from PyQt6.QtMultimedia import QAudio, QAudioFormat

    player = outputs.player
    active = []
    player.playback_active_changed.connect(active.append)
    player.set_output_device(device_id)
    player.set_volume(0.65)
    player.start_stream(rate, channels, width)
    device, audio_format = outputs.sink_factory.call_args.args
    assert device is (outputs.selected if device_id == "02" else outputs.default)
    assert audio_format.sampleRate() == max(1, rate)
    assert audio_format.channelCount() == max(1, channels)
    assert audio_format.sampleFormat() == QAudioFormat.SampleFormat[format_name]
    outputs.sink.setVolume.assert_called_with(0.65)

    chunk = b"\x10\x00\x20\x00"
    player.append_stream_pcm(chunk)
    outputs.sink.stateChanged.emit(QAudio.State.ActiveState)
    assert bytes(outputs.buffer.data()) == chunk
    player.stop()
    player.stop()
    assert not outputs.buffer.isOpen()
    outputs.sink.stop.assert_called_once()
    assert active == [True, False]


def test_output_start_failures_reach_the_playback_error_signal(outputs):
    errors = []
    outputs.player.playback_error.connect(errors.append)
    outputs.media.play.side_effect = OSError("합성 파일 출력 오류")
    outputs.sink_factory.side_effect = OSError("합성 스트림 출력 오류")

    outputs.player.play(_synthetic_wav(b"\x00\x00"))
    outputs.player.start_stream(16000)

    assert errors == ["합성 파일 출력 오류", "합성 스트림 출력 오류"]


def test_file_end_and_async_error_are_reported_by_the_native_media_signals(outputs):
    from PyQt6.QtMultimedia import QMediaPlayer

    active, finished, errors = [], [], []
    outputs.player.playback_active_changed.connect(active.append)
    outputs.player.playback_finished.connect(lambda: finished.append(True))
    outputs.player.playback_error.connect(errors.append)
    outputs.player.play(_synthetic_wav(b"\x00\x00"))
    outputs.media.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.LoadedMedia)
    assert not finished
    outputs.media.stop()
    outputs.media.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)
    assert finished == [True]
    outputs.player.play(_synthetic_wav(b"\x10\x00"))
    outputs.media.errorOccurred.emit(QMediaPlayer.Error.ResourceError, "합성 디코더 오류")
    assert active == [True, False, True, False]
    assert errors == ["합성 디코더 오류"]


@pytest.mark.parametrize("delayed_state", [False, True])
def test_stream_finishes_once_after_the_device_consumes_the_last_pcm(outputs, monkeypatch, delayed_state):
    from PyQt6.QtMultimedia import QAudio

    player = outputs.player
    sink = _MemorySink(QAudio, capacity=2)
    if delayed_state:
        monkeypatch.setattr(sink, "state", lambda: QAudio.State.IdleState)
    outputs.sink_factory.return_value = sink
    observed = []
    sink.stop.side_effect = lambda: observed.append(("stop", sink.buffer.played))
    player.playback_finished.connect(lambda: observed.append(("finished", sink.buffer.played)))
    first, last = b"\x10\x00", b"\x20\x00"
    player.start_stream(16000)
    player.append_stream_pcm(first)
    player.append_stream_pcm(last)
    player.finish_stream()
    assert bytes(sink.buffer.data()) == first
    assert sink.buffer.played == b""
    assert observed == []

    sink.consume()
    assert bytes(sink.buffer.data()) == first + last
    assert sink.buffer.played == first
    assert observed == []
    sink.consume(notify=not delayed_state)
    if delayed_state:
        deadline = time.monotonic() + 2
        while not observed and time.monotonic() < deadline:
            QTest.qWait(10)
    assert len(observed) == 2
    sink.stateChanged.emit(QAudio.State.IdleState)
    player.finish_stream()
    assert observed == [("stop", first + last), ("finished", first + last)]
    assert not sink.buffer.isOpen()


def test_empty_stream_can_finish_without_waiting_for_another_idle_event(outputs):
    finished = []
    outputs.player.playback_finished.connect(lambda: finished.append(True))
    outputs.player.start_stream(16000)
    outputs.player.finish_stream()
    outputs.player.finish_stream()
    assert finished == [True]


def test_cancelled_stream_events_cannot_interrupt_its_replacement(outputs):
    from PyQt6.QtMultimedia import QAudio

    player = outputs.player
    old = outputs.sink
    newer = _MemorySink(QAudio)
    finished, errors, active = [], [], []
    player.playback_finished.connect(lambda: finished.append(True))
    player.playback_error.connect(errors.append)
    player.playback_active_changed.connect(active.append)
    player.start_stream(16000)
    player.append_stream_pcm(b"\x10\x00")
    old.consume()
    assert not finished
    player.stop()
    outputs.sink_factory.return_value = newer
    player.start_stream(16000)
    old.stateChanged.emit(QAudio.State.ActiveState)
    old.error.return_value = QAudio.Error.IOError
    old.stateChanged.emit(QAudio.State.StoppedState)
    assert not active and not errors

    player.append_stream_pcm(b"\x20\x00")
    player.finish_stream()
    old.stateChanged.emit(QAudio.State.IdleState)
    assert not finished
    newer.error.return_value = QAudio.Error.UnderrunError
    newer.stateChanged.emit(QAudio.State.StoppedState)
    assert not errors and not finished
    newer.consume()
    assert finished == [True]
    assert not errors


def test_active_stream_reports_a_device_error_without_finishing(outputs):
    from PyQt6.QtMultimedia import QAudio

    errors, finished, active = [], [], []
    outputs.player.playback_error.connect(errors.append)
    outputs.player.playback_finished.connect(lambda: finished.append(True))
    outputs.player.playback_active_changed.connect(active.append)
    outputs.player.start_stream(16000)
    outputs.player.append_stream_pcm(b"\x30\x00")
    outputs.sink.stateChanged.emit(QAudio.State.ActiveState)
    outputs.sink.error.return_value = QAudio.Error.IOError
    outputs.sink.stateChanged.emit(QAudio.State.StoppedState)
    assert active == [True, False]
    assert len(errors) == 1 and "IOError" in errors[0]
    assert not finished


def test_serialize_device_id_handles_bytes_and_empty_values():
    assert AudioPlayer.serialize_device_id(b"\x01\x02\xfe") == "0102fe"
    assert AudioPlayer.serialize_device_id(bytearray(b"\x0a\x0b")) == "0a0b"
    assert AudioPlayer.serialize_device_id("") == ""
    assert AudioPlayer.serialize_device_id(None) == ""


def test_normalize_volume_clamps_to_valid_range():
    assert AudioPlayer.normalize_volume(-1.0) == 0.0
    assert AudioPlayer.normalize_volume(0.55) == 0.55
    assert AudioPlayer.normalize_volume(3.0) == 1.0


def test_position_uses_native_consumed_time_without_wall_clock():
    player = SimpleNamespace(stream_sink=None, player=SimpleNamespace(position=lambda: 1234))
    assert AudioPlayer.position_ms(player) == 1234
    player.stream_sink = SimpleNamespace(processedUSecs=lambda: 2468500)
    assert AudioPlayer.position_ms(player) == 2468
    player.stream_sink = SimpleNamespace(processedUSecs=lambda: -1)
    assert AudioPlayer.position_ms(player) == 0


def test_resolve_output_device_matches_serialized_id():
    class FakeDevice:
        def __init__(self, raw_id, name):
            self._raw_id = raw_id
            self._name = name

        def id(self):
            return self._raw_id

        def description(self):
            return self._name

    first = FakeDevice(b"\xaa\xbb", "첫 번째")
    second = FakeDevice(b"\xcc\xdd", "두 번째")

    assert AudioPlayer.resolve_output_device("ccdd", [first, second]) is second
    assert AudioPlayer.resolve_output_device("ffff", [first, second]) is None
    assert AudioPlayer.resolve_output_device("", [first, second]) is None


def test_audio_player_module_imports_without_qt_multimedia(monkeypatch):
    original_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "PyQt6.QtMultimedia":
            raise ImportError("QtMultimedia unavailable")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.delitem(sys.modules, "src.core.audio_player", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    module = importlib.import_module("src.core.audio_player")

    assert module.AudioPlayer.normalize_volume(2.0) == 1.0

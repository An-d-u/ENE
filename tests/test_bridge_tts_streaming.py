import json
from unittest.mock import Mock

import pytest

from PyQt6.QtCore import QCoreApplication, QTimer

from src.ai.tts_client import create_tts_client
from src.ai.viseme_stream_analyzer import VisemeFrame
from src.core.bridge import WebBridge
from src.core.bridge_mixins import chat_flow
from src.core.model_lip_sync_profile import build_model_lip_sync_profile_from_params
from src.core.tts_sync_controller import TTSSyncController


def _ensure_qt_app():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


@pytest.mark.parametrize("minimum", [0, 80])
@pytest.mark.parametrize("require_viseme", [False, True])
def test_short_stream_completion_respects_viseme_setting(minimum, require_viseme):
    _ensure_qt_app()
    bridge = WebBridge(settings={"viseme_lipsync_enabled": require_viseme})
    bridge.audio_player = Mock()
    bridge._sync_controller = TTSSyncController(min_buffer_ms=minimum, max_buffer_ms=120)
    bridge._sync_controller.mark_viseme_ready_through(0.08)
    bridge._stream_pending_pcm_chunks = [b"\x01\x00"]
    bridge._get_stream_sync_elapsed_ms = lambda: 120
    bridge._on_tts_stream_finished()
    assert bridge._sync_using_rms_fallback is (not require_viseme)
    bridge.audio_player.append_stream_pcm.assert_called_once_with(b"\x01\x00")
    bridge.audio_player.finish_stream.assert_called_once()


def test_bridge_tts_error_restores_pending_response_without_logging_content(capsys):
    _ensure_qt_app()

    bridge = WebBridge()
    pending_text = "SYNTHETIC-PENDING-REPLY-SENTINEL"
    raw_error = "SYNTHETIC-TTS-BRIDGE-ERROR-SENTINEL"
    bridge.reply_delivery.register(pending_text, "normal")
    bridge._is_rerolling = True

    received = []
    reroll_states = []
    bridge.message_received.connect(lambda text, emotion, thought: received.append((text, emotion, thought)))
    bridge.reroll_state_changed.connect(lambda state: reroll_states.append(bool(state)))

    bridge._on_tts_error(raw_error)

    assert received == [(pending_text, "normal", "")]
    assert not bridge.reply_delivery.awaiting_display
    assert bridge._is_rerolling is False
    assert reroll_states and reroll_states[-1] is False
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert pending_text not in combined
    assert raw_error not in combined
    assert "category=tts_error" in combined


def test_bridge_should_use_streaming_tts_only_when_enabled_and_supported():
    _ensure_qt_app()

    bridge = WebBridge()

    class DummyClient:
        supports_streaming = True

    bridge.tts_client = DummyClient()
    bridge.tts_streaming_enabled = True

    assert bridge._should_use_streaming_tts() is True

    bridge.tts_streaming_enabled = False
    assert bridge._should_use_streaming_tts() is False


def test_should_use_sync_buffer_returns_false_for_browser_tts():
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.tts_client = create_tts_client("browser_speech", {})

    assert bridge._should_use_sync_buffer() is False


def test_streaming_path_flushes_message_only_when_playback_really_starts():
    _ensure_qt_app()

    class DummyAudioPlayer:
        def __init__(self):
            self.started = None
            self.chunks = []
            self.finished = False

        def start_stream(self, sample_rate: int, channels: int, sample_width: int):
            self.started = (sample_rate, channels, sample_width)

        def append_stream_pcm(self, pcm_data: bytes):
            self.chunks.append(pcm_data)

        def finish_stream(self):
            self.finished = True

    bridge = WebBridge()
    bridge.audio_player = DummyAudioPlayer()
    bridge.reply_delivery.register(
        "실시간 응답", "happy", "곧 보여줄 생각", token_usage_payload=json.dumps(
            {"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
            ensure_ascii=False,
        ),
    )
    bridge.tts_streaming_enabled = True

    received = []
    token_payloads = []
    bridge.message_received.connect(lambda text, emotion, thought: received.append((text, emotion, thought)))
    bridge.token_usage_ready.connect(lambda payload: token_payloads.append(json.loads(payload)))

    bridge._on_tts_stream_format(1000, 1, 2)
    bridge._get_stream_sync_elapsed_ms = lambda: 0
    bridge._sync_controller.mark_viseme_ready_through(0.08)
    bridge._on_tts_stream_chunk(b"\x01" * 160, [0.25, 0.6])

    assert bridge.audio_player.started == (1000, 1, 2)
    assert bridge.audio_player.chunks == []
    assert received == []
    assert token_payloads == []

    bridge._get_stream_sync_elapsed_ms = lambda: 80
    bridge._on_tts_stream_chunk(b"", [])

    assert bridge.audio_player.chunks == [b"\x01" * 160]
    assert received == [("실시간 응답", "happy", "곧 보여줄 생각")]
    assert token_payloads == [{"input_tokens": 3, "output_tokens": 5, "total_tokens": 8}]
    assert not bridge.reply_delivery.awaiting_display


def test_streaming_path_starts_with_rms_fallback_after_max_buffer_timeout():
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.tts_streaming_enabled = True
    bridge.reply_delivery.register("지연 응답", "normal")
    bridge._on_tts_stream_format(1000, 1, 2)
    bridge._get_stream_sync_elapsed_ms = lambda: 121

    class DummyAudioPlayer:
        def __init__(self):
            self.started = None
            self.chunks = []

        def start_stream(self, sample_rate: int, channels: int, sample_width: int):
            self.started = (sample_rate, channels, sample_width)

        def append_stream_pcm(self, pcm_data: bytes):
            self.chunks.append(pcm_data)

        def finish_stream(self):
            pass

    bridge.audio_player = DummyAudioPlayer()
    bridge._on_tts_stream_chunk(b"\x02" * 140, [0.4])

    assert bridge._sync_controller.started is True
    assert bridge._sync_using_rms_fallback is True
    assert bridge.audio_player.chunks == [b"\x02" * 140]


def test_streaming_path_disabled_viseme_lipsync_starts_without_viseme_ready():
    _ensure_qt_app()

    class DummyAudioPlayer:
        def __init__(self):
            self.started = None
            self.chunks = []

        def start_stream(self, sample_rate: int, channels: int, sample_width: int):
            self.started = (sample_rate, channels, sample_width)

        def append_stream_pcm(self, pcm_data: bytes):
            self.chunks.append(pcm_data)

        def finish_stream(self):
            pass

    bridge = WebBridge(settings={"viseme_lipsync_enabled": False})
    bridge.tts_streaming_enabled = True
    bridge.audio_player = DummyAudioPlayer()
    bridge.reply_delivery.register("비시메 응답", "normal")
    bridge._on_tts_stream_format(1000, 1, 2)
    bridge._get_stream_sync_elapsed_ms = lambda: 80

    received = []
    bridge.message_received.connect(lambda text, emotion, thought: received.append((text, emotion, thought)))

    bridge._on_tts_stream_chunk(b"\x03" * 160, [0.4])

    assert bridge._sync_controller.started is True
    assert bridge.audio_player.started == (1000, 1, 2)
    assert bridge.audio_player.chunks == [b"\x03" * 160]
    assert received == [("비시메 응답", "normal", "")]


def test_interrupt_tts_for_ptt_resets_sync_buffer_state():
    _ensure_qt_app()

    bridge = WebBridge()
    bridge._sync_controller.mark_started(at_ms=100)
    bridge._sync_controller.push_viseme_frames([VisemeFrame(0.25, "A", 0.8)])
    bridge.lip_sync_data = [(0.0, 0.5)]

    bridge.interrupt_tts_for_ptt()

    assert bridge._sync_controller.started is False
    assert bridge._sync_controller.take_viseme_at(0.25) is None
    assert bridge.lip_sync_data is None


def test_repeated_lip_sync_reuses_one_timer_after_completion_and_interruption():
    _ensure_qt_app()
    bridge = WebBridge()
    timers = set(bridge.findChildren(QTimer))
    timer = bridge._lip_sync_timer
    mouths = []
    bridge.lip_sync_update.connect(mouths.append)
    for interrupted in (False, True, False):
        bridge.lip_sync_data = [(0.0, 0.4)]
        bridge._start_lip_sync()
        assert timer.isActive()
        if interrupted:
            bridge.interrupt_tts_for_ptt()
        else:
            bridge._update_lip_sync()
        assert not timer.isActive()
        assert mouths[-1] == 0.0
    assert set(bridge.findChildren(QTimer)) == timers
    assert mouths.count(0.4) == 2


def test_bridge_keeps_tts_block_out_of_rebuilt_visible_llm_history():
    _ensure_qt_app()

    class DummyLLMClient:
        def __init__(self):
            self.rebuilt_conversation = None

        def rebuild_context_from_conversation(self, conversation_buffer):
            self.rebuilt_conversation = list(conversation_buffer)
            return True

    llm_client = DummyLLMClient()
    bridge = WebBridge(settings={"ui_language": "ko", "tts_language": "ja", "enable_ene_thoughts": False})
    bridge.llm_client = llm_client

    bridge._on_response_ready(
        "좋은 저녁이에요.",
        "smile",
        "こんばんは。",
        [],
        "",
        "",
        [],
        "",
    )

    assert llm_client.rebuilt_conversation is not None
    assistant_entry = llm_client.rebuilt_conversation[-1]
    assert assistant_entry[0] == "assistant"
    assert assistant_entry[1] == "좋은 저녁이에요."
    assert "[tts]" not in assistant_entry[1]
    assert "[/tts]" not in assistant_entry[1]
    assert "[subconscious]" not in assistant_entry[1]
    assert "[analysis]" not in assistant_entry[1]


def test_bridge_adds_current_turn_tts_format_reminder_when_tts_language_differs():
    _ensure_qt_app()

    bridge = WebBridge(settings={"ui_language": "ko", "tts_language": "ja", "enable_tts": True})
    message = "[현재 시각: 2026-05-18 12:00]\n안녕"

    with_reminder = bridge._with_tts_output_reminder(message)

    assert message in with_reminder
    assert "[tts]" not in with_reminder
    assert "[/tts]" not in with_reminder
    assert "일본어" in with_reminder
    assert "한국어" in with_reminder
    assert "TTS 전용 필드 또는 지정 위치" in with_reminder


def test_start_ai_worker_receives_provider_neutral_tts_reminder(monkeypatch):
    _ensure_qt_app()

    class DummySignal:
        def connect(self, _callback):
            pass

    class CapturingWorker:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            self.response_ready = DummySignal()
            self.error_occurred = DummySignal()
            self.started = False

        def start(self):
            self.started = True

    monkeypatch.setattr(chat_flow, "AIWorker", CapturingWorker)
    bridge = WebBridge(
        settings={
            "ui_language": "ko",
            "tts_language": "ja",
            "enable_tts": True,
            "enable_ene_thoughts": False,
        }
    )
    bridge.llm_client = object()

    bridge._start_ai_worker("[현재 시각: 2099-01-01 12:00]\n합성 입력")

    worker_message = bridge.worker.args[1]
    assert bridge.worker.started is True
    assert "[tts]" not in worker_message
    assert "[/tts]" not in worker_message
    assert "한국어" in worker_message
    assert "일본어" in worker_message
    assert "TTS 전용 필드 또는 지정 위치" in worker_message


def test_bridge_does_not_add_tts_format_reminder_when_tts_language_matches_response():
    _ensure_qt_app()

    bridge = WebBridge(settings={"ui_language": "ko", "tts_language": "ko", "enable_tts": True})
    message = "[현재 시각: 2026-05-18 12:00]\n안녕"

    assert bridge._with_tts_output_reminder(message) == message


def test_bridge_builds_mouth_pose_from_rms_and_viseme():
    _ensure_qt_app()

    bridge = WebBridge()
    bridge._model_lip_sync_profile = build_model_lip_sync_profile_from_params(
        {
            "ParamMouthOpenY",
            "ParamMouthForm",
            "ParamMouthFunnel",
            "ParamMouthPuckerWiden",
            "ParamJawOpen",
        }
    )

    pose = bridge._build_mouth_pose(rms_open=0.6, viseme="O", confidence=0.8)

    assert pose["open"] >= 0.6
    assert "funnel" in pose
    assert pose["source"] == "viseme_blend"


def test_bridge_keeps_rms_open_when_viseme_confidence_is_low():
    _ensure_qt_app()

    bridge = WebBridge()
    bridge._model_lip_sync_profile = build_model_lip_sync_profile_from_params(
        {
            "ParamMouthOpenY",
            "ParamMouthForm",
            "ParamMouthFunnel",
            "ParamMouthPuckerWiden",
            "ParamJawOpen",
        }
    )

    pose = bridge._build_mouth_pose(rms_open=0.5, viseme="I", confidence=0.2)

    assert pose["open"] == 0.5
    assert abs(pose["form"]) < 0.2


def test_bridge_marks_rms_expression_source_when_viseme_lipsync_is_enabled_without_frame():
    _ensure_qt_app()

    bridge = WebBridge(settings={"viseme_lipsync_enabled": True})
    bridge._model_lip_sync_profile = build_model_lip_sync_profile_from_params(
        {
            "ParamMouthOpenY",
            "ParamMouthForm",
            "ParamMouthFunnel",
            "ParamMouthPuckerWiden",
            "ParamJawOpen",
        }
    )

    pose = bridge._build_mouth_pose(rms_open=0.4, viseme=None, confidence=0.0)

    assert pose["open"] == 0.4
    assert pose["source"] == "rms_expression"


def test_bridge_invalidates_profile_cache_when_model_path_changes(tmp_path):
    _ensure_qt_app()

    first_model_dir = tmp_path / "first"
    first_model_dir.mkdir()
    first_model_path = first_model_dir / "first.model3.json"
    first_model_path.write_text(json.dumps({"Groups": []}, ensure_ascii=False), encoding="utf-8-sig")
    first_model_path.with_suffix(".cdi3.json").write_text(
        json.dumps({"Parameters": [{"Id": "ParamMouthOpenY"}]}, ensure_ascii=False),
        encoding="utf-8-sig",
    )

    second_model_dir = tmp_path / "second"
    second_model_dir.mkdir()
    second_model_path = second_model_dir / "second.model3.json"
    second_model_path.write_text(json.dumps({"Groups": []}, ensure_ascii=False), encoding="utf-8-sig")
    second_model_path.with_suffix(".cdi3.json").write_text(
        json.dumps(
            {
                "Parameters": [
                    {"Id": "ParamMouthOpenY"},
                    {"Id": "ParamMouthForm"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8-sig",
    )

    bridge = WebBridge(settings={"model_json_path": str(first_model_path)})
    old_profile = bridge._get_model_lip_sync_profile()
    bridge.settings = {"model_json_path": str(second_model_path)}

    assert bridge._get_model_lip_sync_profile() is not old_profile


def test_bridge_emits_mouth_pose_payload_with_stream_viseme_shape():
    _ensure_qt_app()

    bridge = WebBridge(settings={"viseme_lipsync_enabled": True})
    bridge._model_lip_sync_profile = build_model_lip_sync_profile_from_params(
        {
            "ParamMouthOpenY",
            "ParamMouthForm",
            "ParamMouthFunnel",
            "ParamMouthPuckerWiden",
            "ParamJawOpen",
        }
    )
    bridge._sync_controller.push_viseme_frames(
        [VisemeFrame(timestamp=0.05, viseme="U", confidence=0.9)]
    )

    emitted = []
    lip_sync_values = []
    bridge.mouth_pose_update.connect(lambda payload: emitted.append(json.loads(payload)))
    bridge.lip_sync_update.connect(lambda value: lip_sync_values.append(float(value)))

    bridge._emit_mouth_signals(0.3, timestamp_sec=0.05)

    assert emitted
    assert lip_sync_values == [0.3]
    assert emitted[-1]["open"] >= 0.3
    assert emitted[-1]["funnel"] > 0.0
    assert emitted[-1]["source"] == "viseme_blend"


def test_bridge_emits_rms_only_mouth_pose_when_viseme_lipsync_is_disabled():
    _ensure_qt_app()

    bridge = WebBridge(settings={"viseme_lipsync_enabled": False})
    bridge._model_lip_sync_profile = build_model_lip_sync_profile_from_params(
        {
            "ParamMouthOpenY",
            "ParamMouthForm",
            "ParamMouthFunnel",
            "ParamMouthPuckerWiden",
            "ParamJawOpen",
        }
    )
    bridge._sync_controller.push_viseme_frames(
        [VisemeFrame(timestamp=0.05, viseme="U", confidence=0.9)]
    )

    emitted = []
    lip_sync_values = []
    bridge.mouth_pose_update.connect(lambda payload: emitted.append(json.loads(payload)))
    bridge.lip_sync_update.connect(lambda value: lip_sync_values.append(float(value)))

    bridge._emit_mouth_signals(0.3, timestamp_sec=0.05)

    assert lip_sync_values == [0.3]
    assert emitted
    assert emitted[-1]["open"] == 0.3
    assert emitted[-1]["source"] == "rms"
    assert emitted[-1]["jaw"] == 0.0
    assert emitted[-1]["form"] == 0.0
    assert emitted[-1]["funnel"] == 0.0
    assert emitted[-1]["pucker_widen"] == 0.0

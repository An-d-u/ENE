"""실제 설정 저장 경로와 대화 브리지를 합성 입력으로 검증한다."""

import gc
import weakref
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QObject

from src.core.app import ENEApplication
from src.core.life_session_tracker import InactiveStartCandidate
from src.core.local_time import LocalTimeContext
from src.core.settings import Settings
from tests.bridge_fixtures import FakeWorker
from tests.gemini_structured_fixtures import FakeSdkClient
from tests.life_record_runtime_fixtures import END, SEOUL, START, LifeWorker


@pytest.fixture
def app(bridge, monkeypatch):
    class ChatWorker(FakeWorker):
        def __init__(self, client, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.llm_client = client

    monkeypatch.setattr("src.core.bridge_mixins.chat_flow.AIWorker", ChatWorker)
    monkeypatch.setattr("src.ai.llm_client.genai.Client", lambda **kwargs: FakeSdkClient(chat_responses=[]))
    monkeypatch.setattr("src.ai.llm_client.build_runtime_system_prompt", lambda **kwargs: "합성 지침")
    owner = ENEApplication.__new__(ENEApplication)
    QObject.__init__(owner)
    owner.settings = bridge.settings = Settings()
    owner.settings.update({
        "llm_provider": "ollama", "llm_models": {"ollama": "tile-one"},
        "enable_life_records": False, "enable_tts": False, "enable_proactive_conversation": False,
    })
    owner.memory_manager = owner.life_record_manager = None
    owner._init_tts = Mock()
    owner._init_llm_client()
    assert owner.llm_client.model_name == "tile-one"
    bridge.set_llm_client(owner.llm_client)
    owner._init_tts.reset_mock()

    def apply(values):
        owner.settings.update(values)
        owner.settings.save()

    owner.overlay_window = SimpleNamespace(
        bridge=bridge, set_llm_client=bridge.set_llm_client, apply_new_settings=apply,
        preview_settings=Mock(), restore_settings=Mock(),
    )
    return owner


def test_save_switches_model_with_visible_history_and_live_dependencies(app, bridge):
    previous = app.llm_client
    bridge._summarized_recent_context = [("user", "도형을 고릅니다."), ("assistant", "세모입니다.")]
    bridge.conversation_buffer = [("user", "색상을 고릅니다."), ("assistant", "청록색입니다.")]
    bridge.stop_screen_share = Mock()
    bridge._revoke_mobile_camera = Mock()
    app.promise_manager = object()
    app.proactive_manager = object()
    app.life_record_manager = object()
    bridge.life_record_manager = object()
    app.calendar_manager = object()
    decision = app._on_settings_changed({
        "llm_models": {"ollama": "tile-two"},
        "llm_model_params": {"ollama": {"tile-two": {"max_tokens": 345}}},
    })
    assert decision["status"] == "accepted"
    current = app.llm_client
    assert current is bridge.llm_client and current is not previous
    assert current.settings is app.settings
    assert current.model_name == Settings().get("llm_models")["ollama"] == "tile-two"
    assert current.generation_params["max_tokens"] == 345
    assert current.promise_manager is app.promise_manager
    assert current.proactive_manager is app.proactive_manager
    assert current.life_record_manager is bridge.life_record_manager
    assert current.calendar_manager is app.calendar_manager
    assert [item["content"] for item in current.get_conversation_history()] == [
        "도형을 고릅니다.", "세모입니다.", "색상을 고릅니다.", "청록색입니다.",
    ]
    bridge.stop_screen_share.assert_called_once()
    bridge._revoke_mobile_camera.assert_called_once()
    app._init_tts.assert_not_called()


def test_in_flight_reply_finishes_once_and_next_turn_uses_new_model(app, bridge):
    bridge.send_to_ai("가상 타일을 회전합니다.")
    worker = bridge.worker
    worker.llm_client._last_loaded_topic_memory_context = "합성 타일 설명"
    assert app._on_settings_changed({"llm_models": {"ollama": "tile-two"}})["status"] == "accepted"
    assert worker.isRunning() and worker.llm_client.model_name == "tile-one"
    assert bridge.llm_client.model_name == "tile-two"
    worker.reply("회전했습니다.")
    bridge.send_to_ai("다음 타일을 고릅니다.")
    assert bridge.worker is not worker and bridge.worker.llm_client is app.llm_client
    worker.response_ready.emit("늦은 중복 응답", "normal", "", [])
    bridge.worker.reply("두 번째 타일입니다.")
    history = [item["content"].splitlines()[-1] for item in app.llm_client.get_conversation_history()]
    assert history == ["가상 타일을 회전합니다.", "회전했습니다.", "다음 타일을 고릅니다.", "두 번째 타일입니다."]
    assert bridge._loaded_topic_memory_context_buffer == [{"conversation_index": 0, "context": "합성 타일 설명"}]


def test_completed_reply_does_not_retain_replaced_client(app, bridge):
    previous = weakref.ref(bridge.llm_client)
    bridge.send_to_ai("가상 타일을 놓습니다.")
    bridge.worker.reply("놓았습니다.")
    assert app._on_settings_changed({"llm_models": {"ollama": "tile-three"}})["status"] == "accepted"
    gc.collect()
    assert previous() is None


def test_preview_cancel_other_providers_and_rejected_saves_keep_current_session(app, bridge, monkeypatch):
    previous = app.llm_client
    create = Mock()
    monkeypatch.setattr("src.core.app.create_llm_runtime_client", create)
    bridge.stop_screen_share = Mock()
    changes = {"llm_models": {"ollama": "tile-three"}}
    app._on_settings_preview(changes)
    assert bridge.llm_client is previous
    app._on_settings_cancelled()
    assert app._on_settings_changed({
        "llm_models": {"ollama": "tile-one", "openai": "other"},
        "llm_api_keys": {"openai": "synthetic-key"}, "custom_api_url": "https://example.invalid",
    })["status"] == "accepted"
    bridge._companion_save_local_settings = Mock(return_value={"status": "conflict"})
    assert app._on_settings_changed(changes)["status"] == "conflict"
    assert bridge.llm_client is app.llm_client is previous
    assert app.settings.get("llm_models")["ollama"] == "tile-one"
    bridge.stop_screen_share.assert_not_called()
    create.assert_not_called()


def test_message_waiting_for_life_record_keeps_its_original_provider(app, bridge, monkeypatch, qt_application):
    monkeypatch.setattr(LifeWorker, "instances", [])
    monkeypatch.setattr("src.core.bridge_mixins.life_records.LifeRecordWorker", LifeWorker)
    app.settings.set("enable_life_records", True)
    state = bridge.life_record_state
    state.time_context = LocalTimeContext("Asia/Seoul", SEOUL, lambda: END)
    state.candidate = InactiveStartCandidate(START, "graceful_exit")
    state.life_records_writable = True
    bridge._load_life_world_for_gate = lambda: "합성 타일 전시관"
    bridge.submit_chat_request("첫 타일을 찾습니다.", received_at=END)
    (preparation,) = LifeWorker.instances
    assert app._on_settings_changed({
        "llm_provider": "gemini", "llm_api_keys": {"gemini": "synthetic-key"},
    })["status"] == "accepted"
    preparation.finished.emit()
    qt_application.processEvents()
    assert bridge.worker.llm_client is preparation.llm_client
    bridge.worker.reply("표시했습니다.")
    bridge.submit_chat_request("둘째 타일을 찾습니다.", received_at=END)
    assert bridge.worker.llm_client is app.llm_client is not preparation.llm_client
    bridge.worker.reply("찾았습니다.")


@pytest.mark.parametrize("failure", ["build", "history"])
def test_failed_switch_preserves_saved_model_and_session(app, bridge, monkeypatch, capsys, failure):
    previous = app.llm_client
    bridge.conversation_buffer = [("user", "합성 질문")]
    if failure == "build":
        monkeypatch.setattr("src.core.app.create_llm_runtime_client", Mock(side_effect=ValueError("synthetic-value")))
    else:
        monkeypatch.setattr(type(previous), "rebuild_context_from_conversation", lambda *_: False)
    result = app._on_settings_changed({"llm_models": {"ollama": "tile-two"}})
    assert result == {"status": "rejected", "reason": "llm_initialization_failed"}
    assert app.llm_client is bridge.llm_client is previous
    assert app.settings.get("llm_models") == {"ollama": "tile-one"}
    assert "synthetic-value" not in str(capsys.readouterr())


def test_provider_and_key_changes_never_fall_back_to_previous_client(app, bridge):
    assert app._on_settings_changed({
        "llm_provider": "gemini", "llm_models": {"gemini": "gemini-helium"},
        "llm_model_params": {"gemini": {"gemini-helium": {"thinking_level": "minimal"}}},
        "llm_api_keys": {"gemini": "synthetic-key"},
    })["status"] == "accepted"
    current = bridge.llm_client
    assert current.model_name == "gemini-helium"
    assert current.generation_params["thinking_level"] == "minimal"
    assert app._on_settings_changed({"llm_api_keys": {"gemini": "synthetic-key-two"}})["status"] == "accepted"
    assert current is not bridge.llm_client
    assert app._on_settings_changed({"llm_api_keys": {}})["status"] == "accepted"
    assert app.llm_client is bridge.llm_client is None
    assert app._on_settings_changed({
        "llm_provider": "custom_api", "custom_api_format": "ollama",
        "custom_api_request_model": "tile-three", "custom_api_url": "http://127.0.0.1:9001",
    })["status"] == "accepted"
    assert bridge.llm_client.model_name == "tile-three"
    endpoint = "http://127.0.0.1:9002/api/chat"
    assert app._on_settings_changed({"custom_api_url": endpoint})["status"] == "accepted"
    assert bridge.llm_client.endpoint == endpoint


def test_first_client_after_keyless_startup_also_connects_enabled_tts(app, bridge):
    app.settings.update({"llm_provider": "gemini", "llm_api_keys": {}, "enable_tts": True})
    app._init_llm_client()
    bridge.set_llm_client(app.llm_client)
    assert app.llm_client is None
    app._refresh_tts_runtime_bindings = Mock()
    assert app._on_settings_changed({"llm_api_keys": {"gemini": "synthetic-key"}})["status"] == "accepted"
    assert app.llm_client is bridge.llm_client is not None
    app._refresh_tts_runtime_bindings.assert_called_once()

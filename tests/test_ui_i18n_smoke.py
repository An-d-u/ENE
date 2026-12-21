import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QDate, QEvent, QObject, QPoint, QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QMouseEvent
from PyQt6.QtQml import QJSEngine
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import (
    QApplication, QCalendarWidget, QCheckBox, QComboBox, QFrame, QGroupBox, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QTableView, QTabWidget, QWidget,
)

from src.core.i18n import configure_i18n
from src.core.tray_icon import TrayIcon
from src.ai.knowledge_map_types import TopicMemoryClue, TopicMemoryHistoryItem, TopicMemoryTopic
from src.ui.obsidian_panel_window import ObsidianPanelWindow
from src.ui.calendar_dialog import CalendarDialog
from src.ui.memory_dialog import MemoryDialog
from src.ui.profile_dialog import ProfileDialog
from src.ui.topic_memory_mindmap import TopicMemoryMindmapPanel
from tests.settings_ui_helpers import (
    visible_control as _visible_control,
    visible_widgets as _visible_widgets,
)


_BUNDLED_LOCALES = Path(__file__).resolve().parents[1] / "src" / "locales"


class _DummySettings:
    def __init__(self, config=None):
        self.config = dict(config or {})
        self.saved = False

    def get(self, key, default=None):
        return self.config.get(key, default)

    def set(self, key, value):
        self.config[key] = value

    def save(self):
        self.saved = True


class _DummyCalendarManager:
    def __init__(self):
        self.conversation_counts = {"2026-03-24": 3}
        self._head_pat_counts = {"2026-03-24": 1}
        self.events = [
            SimpleNamespace(
                id="event-1",
                date="2026-03-24",
                title="Planning",
                description="Review milestones",
                completed=False,
                source="ai_extracted",
            ),
            SimpleNamespace(
                id="event-2",
                date="2026-03-24",
                title="Handwritten note",
                description="",
                completed=False,
                source="user",
            )
        ]
        self.deleted_event_ids = []

    def get_conversation_count(self, date_str):
        return self.conversation_counts.get(date_str, 0)

    def get_head_pat_count(self, date_str):
        return self._head_pat_counts.get(date_str, 0)

    def get_events_by_date(self, date_str):
        return [event for event in self.events if event.date == date_str]

    def toggle_event_completion(self, event_id):
        for event in self.events:
            if event.id == event_id:
                event.completed = not event.completed
                return

    def delete_event(self, event_id):
        self.deleted_event_ids.append(event_id)
        self.events = [event for event in self.events if event.id != event_id]


class _DummyUserProfile:
    def __init__(self, basic_info=None, preferences=None, facts=None):
        self.basic_info = basic_info or {}
        self.preferences = preferences or {"likes": []}
        self.facts = list(facts or [])

    def __bool__(self):
        return bool(self.basic_info or self.preferences.get("likes") or self.facts)

    def delete_fact(self, index):
        self.facts.pop(index)


class _TruthyEmptyUserProfile(_DummyUserProfile):
    def __bool__(self):
        return True


class _DummyEneProfile:
    def __init__(self, core_profile=None, facts=None):
        self.core_profile = core_profile or {
            "identity": [],
            "speaking_style": [],
            "relationship_tone": [],
        }
        self.facts = list(facts or [])
        self.saved = False

    def save(self):
        self.saved = True

    def delete_fact(self, index):
        self.facts.pop(index)


class _DummyMemoryManager:
    def __init__(self, memories):
        self.memories = list(memories)
        self.regenerate_calls = 0

    def get_stats(self):
        return {
            "total": len(self.memories),
            "important": sum(1 for memory in self.memories if memory.is_important),
            "with_embedding": sum(1 for memory in self.memories if memory.embedding),
        }

    def set_important(self, memory_id, value):
        for memory in self.memories:
            if memory.id == memory_id:
                memory.is_important = bool(value)
                return

    def delete(self, memory_id):
        self.memories = [memory for memory in self.memories if memory.id != memory_id]

    async def regenerate_embeddings(self):
        self.regenerate_calls += 1
        return {"total": len(self.memories), "updated": len(self.memories), "failed": 0, "skipped": 0}


class _DummyKnowledgeMapManager:
    def __init__(self, topics):
        self.topics = topics
        self.load_calls = 0
        self.search_calls = 0
        self.regenerate_calls = 0

    def load(self):
        self.load_calls += 1
        return self

    def search_direct(self, *_args, **_kwargs):
        self.search_calls += 1
        raise AssertionError("UI 로컬 필터가 검색 pipeline을 호출하면 안 됩니다.")

    search = search_direct

    def async_search(self, *_args, **_kwargs):
        self.search_calls += 1
        raise AssertionError("UI 로컬 필터가 검색 pipeline을 호출하면 안 됩니다.")

    def save(self):
        raise AssertionError("읽기 전용 UI가 save를 호출하면 안 됩니다.")

    def merge_hints_direct(self, *_args, **_kwargs):
        raise AssertionError("읽기 전용 UI가 merge를 호출하면 안 됩니다.")

    merge_hints = merge_hints_direct

    async def async_merge_hints(self, *_args, **_kwargs):
        raise AssertionError("읽기 전용 UI가 merge를 호출하면 안 됩니다.")

    async def regenerate_embeddings(self):
        self.regenerate_calls += 1
        clue_count = sum(len(getattr(topic, "clues", []) or []) for topic in self.topics)
        return {"total": clue_count, "updated": clue_count, "failed": 0, "skipped": 0}


class _DummyGoalBridge(QObject):
    goal_items_updated = pyqtSignal(str)

    def __init__(self, snapshot=None):
        super().__init__()
        self.ene_profile = _DummyEneProfile()
        self.snapshot = snapshot or {"active_goals": [], "history": []}
        self.calls = []

    def request_goal_items(self):
        self.calls.append(("request_goal_items",))
        self.goal_items_updated.emit(json.dumps(self.snapshot, ensure_ascii=False))

    def add_manual_goal(self, goal_type, title, reason):
        self.calls.append(("add_manual_goal", goal_type, title, reason))

    def update_goal_item(self, goal_id, title, reason):
        self.calls.append(("update_goal_item", goal_id, title, reason))

    def complete_goal_item(self, goal_id, reason):
        self.calls.append(("complete_goal_item", goal_id, reason))

    def cancel_goal_item(self, goal_id, reason):
        self.calls.append(("cancel_goal_item", goal_id, reason))


def _load_app_class():
    """Qt가 준비된 뒤 실제 앱 클래스를 가져온다. 다른 설정 회귀 테스트에서도 사용한다."""
    from src.core.app import ENEApplication

    return ENEApplication


@pytest.fixture
def runtime_app():
    """설정 적용 경로만 실행하고 백그라운드 서비스와 실제 창은 시작하지 않는다."""
    application = _load_app_class()
    app = application.__new__(application)
    QObject.__init__(app)
    return app


def _clue(clue_id="clue-1", text="Synthetic project note.", *, state="active", subject="planning", kind="status", **fields):
    return TopicMemoryClue(id=clue_id, subject=subject, state=state, text=text, type=kind, **fields)


def _atlas_topic(*clues):
    return TopicMemoryTopic(id="topic-1", keyword="Project Atlas", aliases=["Atlas"],
                            retrieval_terms=["roadmap"], clues=list(clues))


def _sample_memory(**fields):
    values = {
        "id": "memory-1", "timestamp": "2026-03-23T09:00:00", "summary": "Synthetic memory",
        "tags": [], "is_important": False, "embedding": None, "original_messages": [],
        "source": "chat", "memory_type": "fact", "confidence": 0.5, "entity_names": [],
        "importance_reason": "none", "migration_meta": {},
    }
    return SimpleNamespace(**{**values, **fields})


_PANEL_THEME = {
    "theme_accent_color": "#D94A67", "settings_window_bg_color": "#F6F1E8",
    "settings_card_bg_color": "#FFF8ED", "settings_input_bg_color": "#F3E8D8",
}


def _select_data(combo, value):
    index = combo.findData(value)
    assert index >= 0, value
    combo.setCurrentIndex(index)


def test_topic_memory_mindmap_panel_renders_topics_and_filters_locally():
    manager = _DummyKnowledgeMapManager([_atlas_topic(_clue())])
    panel = TopicMemoryMindmapPanel(manager)
    assert "Project Atlas" in panel.detail_title.text()
    for query, summary in (("", "1개 주제 · 1개 단서"), ("missing", "0개 주제 · 0개 단서"), ("atlas", "1개 주제 · 1개 단서")):
        panel.search_input.setText(query)
        assert panel.summary_label.text() == summary
        assert manager.search_calls == 0
    panel.close()


def test_topic_memory_mindmap_panel_refresh_reloads_manager_without_saving():
    manager = _DummyKnowledgeMapManager([])
    panel = TopicMemoryMindmapPanel(manager)
    panel.refresh()
    assert manager.load_calls == 1
    panel.close()


@pytest.mark.parametrize("language, has_topics, title, error", [
    ("ko", False, "주제 기억을 불러오지 못했습니다", "저장된 주제 기억을 읽는 중 오류가 발생했습니다"),
    ("ko", True, "주제 기억을 불러오지 못했습니다", "저장된 주제 기억을 읽는 중 오류가 발생했습니다"),
    ("ja", False, "トピック記憶を読み込めませんでした", "保存されたトピック記憶の読み取り中にエラーが発生しました"),
], ids=["ko-empty", "ko-with-clues", "ja-empty"])
def test_topic_memory_load_error_survives_filter_changes(language, has_topics, title, error):
    configure_i18n(language=language, locales_dir=_BUNDLED_LOCALES)
    manager = _DummyKnowledgeMapManager([_atlas_topic(_clue())] if has_topics else [])
    manager.load = Mock(side_effect=ValueError("synthetic load failure"))
    panel = TopicMemoryMindmapPanel(manager)
    panel.refresh()

    def assert_error():
        assert panel.detail_title.text() == title
        assert panel.detail_body.toPlainText() == f"{error}: synthetic load failure"

    assert_error()
    panel.search_input.setText("anything")
    assert_error()
    if has_topics:
        _select_data(panel.state_filter, "active")
        assert_error()
    panel.close()


def test_topic_memory_mindmap_panel_topic_detail_uses_visible_filtered_clues():
    topic = _atlas_topic(_clue("clue-active", "Synthetic active note."),
                         _clue("clue-archived", "Synthetic archived note.", state="archived", subject="archive"))
    panel = TopicMemoryMindmapPanel(_DummyKnowledgeMapManager([topic]))
    _select_data(panel.state_filter, "active")
    detail = panel.detail_body.toPlainText()
    assert "Synthetic active note." in detail
    assert "Synthetic archived note." not in detail
    panel.close()


def test_topic_memory_graph_canvas_shows_connections_selection_and_theme():
    topics = [
        _atlas_topic(_clue()),
        TopicMemoryTopic(id="topic-2", keyword="Topic Beta", retrieval_terms=["roadmap"],
                         clues=[_clue("clue-2", "Synthetic archive note.", subject="archive")]),
        TopicMemoryTopic(id="topic-3", keyword="Topic Gamma", retrieval_terms=["separate"], clues=[]),
    ]
    panel = TopicMemoryMindmapPanel(_DummyKnowledgeMapManager(topics))
    assert panel.view.objectName() == "topicMemoryGraphView"
    assert "root" not in panel._node_items
    assert not any(edge.kind == "topic" for _, _, edge in panel._edge_items)
    assert any(edge.kind == "shared" for _, _, edge in panel._edge_items)
    panel._select_node("topic:topic-3")
    for node, state in (("topic-3", "selected"), ("topic-1", "dimmed"), ("topic-2", "dimmed")):
        assert panel._node_items[f"topic:{node}"].property("graphState") == state
    panel.apply_theme(_PANEL_THEME)
    assert panel._theme_values["theme_accent_color"] == "#D94A67"
    assert panel.view._theme["canvas"] == "#F3E8D8"
    assert panel._node_items["topic:topic-1"].property("graphAccent") == "#D94A67"
    assert "#FFF8ED" in panel.styleSheet()
    panel.close()


@pytest.mark.parametrize("selected, expected", [
    ("usb", [("", "시스템 기본 장치"), ("speaker", "Studio speaker (기본)"),
             ("usb", "USB DAC (현재 사용 중)")]),
    ("", [("", "시스템 기본 장치 (현재 사용 중)"), ("speaker", "Studio speaker (기본)"), ("usb", "USB DAC")]),
    ("missing", [("", "시스템 기본 장치"), ("speaker", "Studio speaker (기본)"), ("usb", "USB DAC"),
                 ("missing", "저장된 장치 (현재 없음, 현재 사용 중): missing")]),
])
def test_saved_and_available_output_devices_are_selectable(open_localized_settings, monkeypatch, selected, expected):
    from src.core.audio_player import AudioPlayer

    monkeypatch.setattr(AudioPlayer, "list_output_devices", lambda: [
        {"id": "usb", "name": "USB DAC", "is_default": False},
        {"id": "speaker", "name": "Studio speaker", "is_default": True},
    ])
    dialog = open_localized_settings(tts_output_device_id=selected)
    dialog.focus_section("tts")
    devices, = [combo for combo in _visible_widgets(dialog, QComboBox) if combo.findData("speaker") >= 0]
    assert [(devices.itemData(i), devices.itemText(i)) for i in range(devices.count())] == expected
    assert devices.currentData() == selected


def test_settings_dialog_uses_app_paths_to_read_and_write_normalized_text(tmp_path, monkeypatch):
    from src.ui import settings_dialog

    path = tmp_path / "runtime" / "user_profile.json"
    read = Mock(return_value="가상 프로필 내용")
    write = Mock()
    monkeypatch.setattr(settings_dialog, "read_text_data", read)
    monkeypatch.setattr(settings_dialog, "write_text_data", write)
    assert settings_dialog.SettingsDialog._read_text_file(object(), path) == "가상 프로필 내용"
    read.assert_called_once_with(path, encoding="utf-8-sig")
    settings_dialog.SettingsDialog._write_text_file(object(), path, "a\r\nb")
    write.assert_called_once_with(path, "a\nb", encoding="utf-8")


@pytest.fixture(scope="module")
def korean_ui_locale():
    from src.core.i18n import I18n

    return I18n("ko", _BUNDLED_LOCALES, "ko_KR")


@pytest.fixture(autouse=True)
def isolated_ui_paths(tmp_path, monkeypatch, korean_ui_locale):
    """사용자 저장소, 오디오 장치 및 외부 프롬프트를 합성 데이터로 격리한다."""
    for variable in ("ENE_USER_DATA_DIR", "APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(variable, str(tmp_path / variable))

    from src.ai import prompt_config
    from src.core import i18n
    from src.core.audio_player import AudioPlayer
    from src.ui import settings_dialog
    from src.ui.settings_tabs import model_motion

    monkeypatch.setattr(i18n, "_runtime_i18n", korean_ui_locale)
    monkeypatch.setattr(model_motion, "get_available_emotions", lambda: ["eyeclose", "shy"])
    monkeypatch.setattr(AudioPlayer, "list_output_devices", lambda: [
        {"id": "speaker", "name": "Studio speaker", "is_default": True}
    ])
    monkeypatch.setattr(prompt_config, "load_prompt_config", lambda: {
        "base_system_prompt": "", "sub_prompt_body": "", "emotions": [], "emotion_guides": {},
    })
    monkeypatch.setattr(prompt_config, "load_life_world_prompt", lambda: "")
    if settings_dialog.tiktoken is not None:
        monkeypatch.setattr(settings_dialog.tiktoken, "get_encoding", lambda _name: None)


@pytest.fixture
def make_settings_dialog():
    from src.ui.settings_dialog import SettingsDialog

    dialogs = []

    def create(*, memory_manager=None, bridge=None, shown=False, **settings):
        dialog = SettingsDialog(
            {"ui_language": "ko", "enable_tts": True, "llm_provider": "gemini",
             "tts_provider": "gpt_sovits_http", **settings},
            memory_manager=memory_manager, bridge=bridge,
        )
        dialogs.append(dialog)
        if shown:
            dialog.show()
        return dialog

    yield create
    for dialog in dialogs:
        if dialog.isVisible():
            dialog.close()
        dialog.deleteLater()
        QApplication.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)
    # 실제 이벤트 루프가 없는 테스트에서도 창 해제 중 Qt가 큐에 남긴 작업을 처리한다.
    QApplication.sendPostedEvents()


@pytest.fixture
def open_localized_settings(make_settings_dialog):
    def open_dialog(**settings):
        bridge = SimpleNamespace(ene_profile=_DummyEneProfile(), parent=lambda: None)
        return make_settings_dialog(bridge=bridge, shown=True, **settings)

    return open_dialog


def _labeled_combo(root, label):
    combo = _visible_control(root, QLabel, label).buddy()
    assert isinstance(combo, QComboBox) and combo.isEnabled()
    return combo


def _select_visible_tab(root, title):
    choices = [
        (tabs, i) for tabs in _visible_widgets(root, QTabWidget)
        for i in range(tabs.count()) if tabs.tabText(i) == title
    ]
    assert len(choices) == 1, f"화면에서 {title!r} 탭 {len(choices)}개를 찾았습니다."
    tabs, index = choices[0]
    tabs.setCurrentIndex(index)
    return tabs


def _check_english_color_editor(dialog):
    _visible_control(dialog, QPushButton, "Adjust colors").click()
    editor = QApplication.activeModalWidget()
    assert editor and editor.windowTitle() == "Adjust colors"
    _visible_control(editor, QPushButton, "Accent color").click()
    picker = QApplication.activePopupWidget()
    assert picker and "Accent color" in {label.text() for label in _visible_widgets(picker, QLabel)}
    picker.close()
    field = next(edit for edit in _visible_widgets(editor, QLineEdit) if edit.isEnabled())
    original = field.text()
    apply = _visible_control(editor, QPushButton, "Apply")
    field.setText("#12")
    assert not apply.isEnabled()
    assert any("#RRGGBB" in label.text() and "6-digit" in label.text()
               for label in _visible_widgets(editor, QLabel))
    field.setText(original)
    assert apply.isEnabled()
    _visible_control(editor, QPushButton, "Cancel").click()


def test_settings_dialog_translates_metadata_and_validates_color_in_english(open_localized_settings):
    dialog = open_localized_settings(ui_language="en")
    assert dialog.windowTitle() == "ENE Settings"
    dialog.focus_section("theme")
    light = _visible_control(dialog, QPushButton, "Light")
    assert light.isChecked() and "Currently selected" in light.toolTip()
    palette = _visible_control(dialog, QPushButton, "Clean Blue")
    assert "bright neutral palette" in palette.toolTip()
    palette.click()
    assert palette.isChecked()

    _check_english_color_editor(dialog)

    dialog.focus_section("llm")
    assert any(combo.currentText() == "Google Gemini API" for combo in _visible_widgets(dialog, QComboBox))
    assert "API key for the selected provider" in [w.placeholderText() for w in _visible_widgets(dialog, QLineEdit)]
    dialog.focus_section("model")
    assert any(
        edit.placeholderText().startswith("e.g.") and edit.placeholderText().endswith(".model3.json")
        for edit in _visible_widgets(dialog, QLineEdit)
    )
    dialog.focus_section("tts")
    provider = _labeled_combo(dialog, "Provider:")
    assert provider.findText("Browser Speech") >= 0
    assert any("GPT-SoVITS" in label.text() and "reference audio" in label.text()
               for label in _visible_widgets(dialog, QLabel))


@pytest.mark.parametrize(
    "language, playback, sampling, split_label, splits, current_device, notes, limits, suffix, prompt_status",
    [
        ("en", "Playback", "Synthesis parameters", "Split:",
         ("No split", "four sentences", "50 characters", "Chinese period", "English period", "Punctuation"),
         "System default device (current)", "Goals & notes",
         ("Max characters per checked file:", "Max total checked-file characters:"), " chars", "Prompt Markdown loaded"),
        ("ja", "再生", "合成パラメータ", "分割:",
         ("分割しない", "4文ごと", "50文字ごと", "中国語の句点", "英語のピリオド", "句読点"),
         "システム既定のデバイス (使用中)", "目標・ノート",
         ("チェック済みファイルごとの最大文字数:", "チェック済みファイル全体の最大文字数:"), " 文字", "プロンプト Markdown 読み込み完了"),
    ],
)
def test_voice_note_and_prompt_sections_show_selected_language(
    open_localized_settings, language, playback, sampling, split_label, splits, current_device, notes, limits, suffix, prompt_status,
):
    dialog = open_localized_settings(ui_language=language)
    dialog.focus_section("tts")
    assert {playback, sampling} <= {group.title() for group in _visible_widgets(dialog, QGroupBox)}
    split = _labeled_combo(dialog, split_label)
    for index, meaning in enumerate(splits):
        option = split.findData(f"cut{index}")
        assert option >= 0 and meaning in split.itemText(option)
    devices, = [combo for combo in _visible_widgets(dialog, QComboBox) if combo.findData("speaker") >= 0]
    assert devices.currentText() == current_device
    dialog.focus_section("behavior")
    _select_visible_tab(dialog, notes)
    for label in limits:
        assert _visible_control(dialog, QLabel, label).buddy().suffix() == suffix
    dialog.focus_section("prompt")
    QApplication.processEvents()
    assert prompt_status in {label.text() for label in _visible_widgets(dialog, QLabel)}


def test_settings_dialog_default_size_fits_available_screen(make_settings_dialog):
    dialog = make_settings_dialog(
        bridge=SimpleNamespace(ene_profile=_DummyEneProfile(), parent=lambda: None),
    )

    available = dialog._available_screen_geometry()
    assert dialog.minimumWidth() <= available.width()
    assert dialog.minimumHeight() <= available.height()
    assert dialog.maximumWidth() == available.width()
    assert dialog.maximumHeight() == available.height()
    assert dialog.width() <= available.width()
    assert dialog.height() <= available.height()


def test_settings_dialog_loads_and_saves_streaming_tts_toggle(make_settings_dialog):
    dialog = make_settings_dialog(tts_language="ko", tts_streaming_enabled=True)

    assert dialog.tts_streaming_enabled_check.isChecked() is True
    assert dialog.tts_language_combo.currentData() == "ko"

    dialog.tts_streaming_enabled_check.setChecked(False)
    _select_data(dialog.tts_language_combo, "same_as_response")

    values = dialog._get_current_values()

    assert values["tts_streaming_enabled"] is False
    assert values["tts_language"] == "same_as_response"


def test_settings_dialog_loads_and_saves_prompt_persona_names(make_settings_dialog):
    dialog = make_settings_dialog(assistant_display_name="루나", user_address_name="선장")

    assert dialog.assistant_display_name_edit.text() == "루나"
    assert dialog.user_address_name_edit.text() == "선장"

    dialog.assistant_display_name_edit.setText("아리아")
    dialog.user_address_name_edit.setText("대장")
    values = dialog._get_current_values()

    assert values["assistant_display_name"] == "아리아"
    assert values["user_address_name"] == "대장"


def test_settings_dialog_preserves_custom_embedding_model_name(make_settings_dialog):
    dialog = make_settings_dialog(
        embedding_provider="voyage",
        embedding_model="voyage-large-2",
        embedding_api_keys={"voyage": "synthetic-key"},
    )

    assert dialog.embedding_model_combo.currentText() == "voyage-large-2"
    assert dialog._get_current_values()["embedding_model"] == "voyage-large-2"

    dialog.embedding_model_combo.setEditText("voyage-custom-2026")

    assert dialog._get_current_values()["embedding_model"] == "voyage-custom-2026"


def test_settings_dialog_saves_openai_compatible_embedding_settings(make_settings_dialog):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    dialog = make_settings_dialog(
        ui_language="en",
        embedding_provider="openai_compatible",
        embedding_model="local-embedding",
        embedding_api_keys={
            "voyage": "voyage-key",
            "openai_compatible": "compatible-key",
        },
        embedding_provider_configs={
            "openai_compatible": {"api_url": "http://127.0.0.1:8000/v1"}
        },
    )

    assert dialog.embedding_provider_combo.currentData() == "openai_compatible"
    assert dialog.embedding_api_key_edit.text() == "compatible-key"
    assert dialog.embedding_api_url_edit.text() == "http://127.0.0.1:8000/v1"
    assert dialog.embedding_model_combo.currentText() == "local-embedding"

    dialog.embedding_api_key_edit.setText("updated-compatible-key")
    dialog.embedding_api_url_edit.setText("http://localhost:9000/v1")
    dialog.embedding_model_combo.setEditText("custom-local-embedding")
    values = dialog._get_current_values()

    assert values["embedding_provider"] == "openai_compatible"
    assert values["embedding_api_keys"]["voyage"] == "voyage-key"
    assert values["embedding_api_keys"]["openai_compatible"] == "updated-compatible-key"
    assert values["embedding_provider_configs"]["openai_compatible"]["api_url"] == "http://localhost:9000/v1"
    assert values["embedding_model"] == "custom-local-embedding"


def test_settings_dialog_shows_embedding_api_url_only_for_openai_compatible(make_settings_dialog):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    dialog = make_settings_dialog(
        ui_language="en",
        embedding_provider="voyage",
        embedding_model="voyage-3",
    )

    assert dialog.embedding_api_url_edit.isHidden()

    _select_data(dialog.embedding_provider_combo, "openai")
    assert dialog.embedding_api_url_edit.isHidden()

    _select_data(dialog.embedding_provider_combo, "gemini")
    assert dialog.embedding_api_url_edit.isHidden()

    _select_data(dialog.embedding_provider_combo, "openai_compatible")
    assert not dialog.embedding_api_url_edit.isHidden()


def test_settings_dialog_custom_api_hides_duplicate_key_and_model_controls(make_settings_dialog):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    dialog = make_settings_dialog(
        ui_language="en",
        llm_provider="custom_api",
        llm_api_keys={"custom_api": "hidden-key"},
        llm_models={"custom_api": "hidden-model"},
        custom_api_key_or_password="custom-secret",
        custom_api_request_model="custom-model",
    )

    assert not dialog.custom_api_group.isHidden()
    assert dialog.llm_api_key_label.isHidden()
    assert dialog.llm_api_key_row.isHidden()
    assert dialog.llm_model_label.isHidden()
    assert dialog.llm_model_edit.isHidden()
    assert dialog.custom_api_key_or_password_edit.text() == "custom-secret"
    assert dialog.custom_api_request_model_edit.text() == "custom-model"

    values = dialog._get_current_values()
    assert values["custom_api_key_or_password"] == "custom-secret"
    assert values["custom_api_request_model"] == "custom-model"
    assert values["llm_models"]["custom_api"] == "custom-model"
    assert values["llm_api_keys"]["custom_api"] == ""

    _select_data(dialog.llm_provider_combo, "gemini")

    assert dialog.custom_api_group.isHidden()
    assert not dialog.llm_api_key_label.isHidden()
    assert not dialog.llm_api_key_row.isHidden()
    assert not dialog.llm_model_label.isHidden()
    assert not dialog.llm_model_edit.isHidden()


def test_settings_dialog_native_provider_controls(make_settings_dialog):
    dialog = make_settings_dialog(
        llm_provider="ollama",
        llm_models={"ollama": "synthetic-vision"},
        ollama_image_input_enabled=True,
    )
    assert not dialog.ollama_group.isHidden()
    assert dialog.ollama_image_input_check.isChecked()
    assert dialog._get_current_values()["ollama_image_input_enabled"] is True
    _select_data(dialog.llm_provider_combo, "gemini")
    assert dialog.ollama_group.isHidden()
    dialog.llm_model_edit.setText("gemini-4-argon")
    assert not dialog.llm_temperature_spin.isEnabled()
    assert not dialog.llm_top_p_spin.isEnabled()
    assert not dialog.llm_native_sampling_hint.isHidden()
    dialog.llm_model_edit.setText("gemini-2.5-flash")
    assert dialog.llm_temperature_spin.isEnabled()
    _select_data(dialog.llm_provider_combo, "anthropic")
    assert not dialog.llm_temperature_spin.isEnabled()
    _select_data(dialog.llm_provider_combo, "custom_api")
    _select_data(dialog.custom_api_format_combo, "ollama")
    assert not dialog.ollama_group.isHidden()
    assert dialog._get_current_values()["custom_api_format"] == "ollama"
    _select_data(dialog.custom_api_format_combo, "anthropic")
    assert dialog.ollama_group.isHidden()
    assert not dialog.llm_temperature_spin.isEnabled()


def test_gemini_thinking_menu_filters_levels_and_remembers_each_model(make_settings_dialog):
    dialog = make_settings_dialog(llm_models={"gemini": "gemini-helium", "openai": "gpt-5.6-sol"})
    combo = dialog.llm_thinking_level_combo

    def choices():
        return [combo.itemData(i) for i in range(combo.count())]

    assert not combo.isHidden() and not dialog.llm_thinking_level_label.isHidden()
    assert choices() == ["", "minimal", "low", "medium", "high", "xhigh"]
    assert combo.currentData() == ""
    assert dialog.llm_reasoning_effort_combo.isHidden()
    _select_data(combo, "high")
    dialog.llm_model_edit.setText("models/gemini-4-hydrogen")
    assert choices() == ["", "low", "medium", "high", "xhigh"]
    assert combo.currentData() == ""
    _select_data(combo, "xhigh")
    dialog.llm_model_edit.setText("gemini-3-pro-preview")
    assert choices() == ["", "low", "high"]
    dialog.llm_model_edit.setText("gemini-unknown")
    assert combo.isHidden() and dialog.llm_thinking_level_label.isHidden()
    dialog.llm_model_edit.setText("gemini-helium")
    assert combo.currentData() == "high"
    _select_data(combo, "minimal")
    _select_data(dialog.llm_provider_combo, "openai")
    assert combo.isHidden() and not dialog.llm_reasoning_effort_combo.isHidden()
    _select_data(dialog.llm_reasoning_effort_combo, "medium")
    _select_data(dialog.llm_provider_combo, "custom_api")
    dialog.custom_api_request_model_edit.setText("gemini-helium")
    assert combo.isHidden()
    _select_data(dialog.llm_provider_combo, "gemini")
    assert combo.currentData() == "minimal"
    stored = dialog._get_current_values()["llm_model_params"]
    assert stored["gemini"]["gemini-helium"]["thinking_level"] == "minimal"
    assert stored["gemini"]["models/gemini-4-hydrogen"]["thinking_level"] == "xhigh"
    assert stored["openai"]["gpt-5.6-sol"]["reasoning_effort"] == "medium"
    for params in (stored["openai"]["gpt-5.6-sol"], stored["custom_api"]["gemini-helium"],
                   stored["gemini"]["__default__"], stored["gemini"]["gemini-unknown"]):
        assert "thinking_level" not in params


def test_gemini_thinking_selection_survives_settings_file_reload(make_settings_dialog, tmp_path):
    from src.core.app_llm_bootstrap import resolve_llm_bootstrap_config
    from src.core.settings import Settings

    config = tmp_path / "settings.json"
    paths = {"config_path": str(config), "secret_path": str(tmp_path / "secrets.json")}
    model = "gemini-helium"
    other = "gemini-4-hydrogen"
    previous = {"llm_models": {"gemini": model}, "llm_model_params": {"gemini": {
        model: {"temperature": 0.6, "top_p": 0.8, "max_tokens": 4096},
        other: {"thinking_level": "minimal"}, "__default__": {"thinking_level": "high"},
    }}}
    config.write_text(json.dumps(previous), encoding="utf-8")
    settings = Settings(**paths)
    dialog = make_settings_dialog(**settings.config)
    assert dialog.llm_thinking_level_combo.currentData() == ""
    _select_data(dialog.llm_thinking_level_combo, "minimal")
    dialog.llm_model_edit.setText(other)
    assert dialog.llm_thinking_level_combo.currentData() == ""
    _select_data(dialog.llm_thinking_level_combo, "low")
    dialog.llm_model_edit.setText(model)

    def commit(values, baseline):
        settings.update(values)
        settings.save()
        return {"status": "accepted"}

    dialog.set_save_handler(commit)
    dialog._save_settings()
    restored = Settings(**paths)
    params = resolve_llm_bootstrap_config(restored, api_key_file=tmp_path / "absent").generation_params
    assert params == {**previous["llm_model_params"]["gemini"][model], "thinking_level": "minimal"}
    reopened = make_settings_dialog(**restored.config)
    assert reopened.llm_thinking_level_combo.currentData() == "minimal"
    _select_data(reopened.llm_thinking_level_combo, "")
    reopened.llm_model_edit.setText(other)
    assert reopened.llm_thinking_level_combo.currentData() == "low"
    saved = reopened._get_current_values()["llm_model_params"]["gemini"]
    assert "thinking_level" not in saved[model]
    assert "thinking_level" not in saved["__default__"]


def test_llm_switch_failure_keeps_model_edit_open_for_retry(open_localized_settings, monkeypatch):
    warning = Mock()
    monkeypatch.setattr("src.ui.settings_dialog_values.QMessageBox.warning", warning)
    dialog = open_localized_settings(llm_models={"gemini": "gemini-4-hydrogen"})
    dialog.llm_model_edit.setText("gemini-helium")
    saved = Mock()
    dialog.settings_changed.connect(saved)
    dialog.set_save_handler(lambda *_: {"status": "rejected", "reason": "llm_initialization_failed"})
    dialog._save_settings()
    saved.assert_not_called()
    assert dialog.isVisible()
    assert dialog.llm_model_edit.text() == "gemini-helium"
    assert "LLM" in warning.call_args.args[2]
    assert "다음 요청" in dialog.llm_restart_info.text()


def test_gemini_thinking_retranslates_after_model_switch(open_localized_settings):
    dialog = open_localized_settings(llm_models={"gemini": "gemini-4-hydrogen"})
    dialog.llm_model_edit.setText("gemini-helium")
    _select_data(dialog.llm_thinking_level_combo, "minimal")
    for language, label, minimum in [
        ("ko", "추론 수준:", "최소"), ("en", "Thinking Level:", "Minimal"), ("ja", "思考レベル:", "最小"),
    ]:
        _select_data(dialog.ui_language_combo, language)
        dialog.focus_section("llm")
        combo = _labeled_combo(dialog, label)
        assert combo.currentData() == "minimal"
        assert minimum in combo.currentText()


def _assert_sampling_policy(dialog, *, reasoning):
    for widget in (dialog.llm_temperature_spin, dialog.llm_temperature_label, dialog.llm_top_p_spin, dialog.llm_top_p_label):
        assert widget.isEnabled() is (not reasoning)
        if reasoning:
            assert not widget.isHidden()
    for widget in (dialog.llm_reasoning_effort_label, dialog.llm_reasoning_effort_combo, dialog.llm_gpt_5_6_hint):
        assert widget.isHidden() is (not reasoning)
    assert dialog.llm_model_params_hint.isHidden() is reasoning


def test_settings_dialog_applies_openai_gpt_5_6_policy_and_restores_model_values(make_settings_dialog):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    dialog = make_settings_dialog(
        ui_language="en",
        llm_provider="openai",
        llm_models={"openai": "gpt-5-mini"},
    )

    dialog.llm_temperature_spin.setValue(0.4)
    dialog.llm_top_p_spin.setValue(0.8)
    dialog.llm_model_edit.setText("gpt-5.6-sol")

    _assert_sampling_policy(dialog, reasoning=True)
    assert dialog.llm_reasoning_effort_combo.currentData() == "low"

    _select_data(dialog.llm_reasoning_effort_combo, "high")
    dialog.llm_model_edit.setText("gpt-5-mini")

    _assert_sampling_policy(dialog, reasoning=False)

    dialog.llm_model_edit.setText("gpt-5.6-sol")

    assert dialog.llm_temperature_spin.value() == 0.4
    assert dialog.llm_top_p_spin.value() == 0.8
    assert dialog.llm_reasoning_effort_combo.currentData() == "high"


def test_settings_dialog_applies_model_params_once_per_provider_change(make_settings_dialog, monkeypatch):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    dialog = make_settings_dialog(
        ui_language="en",
        llm_models={
            "gemini": "gemini-3-flash-preview",
            "openai": "gpt-5.6-sol",
        },
    )

    apply_params = Mock(wraps=dialog._apply_model_params_to_widgets)
    monkeypatch.setattr(dialog, "_apply_model_params_to_widgets", apply_params)
    _select_data(dialog.llm_provider_combo, "openai")
    apply_params.assert_called_once_with("openai", "gpt-5.6-sol")
    assert dialog.llm_model_edit.text() == "gpt-5.6-sol"
    assert dialog.llm_temperature_spin.isEnabled() is False
    assert dialog.llm_reasoning_effort_combo.isHidden() is False


def test_settings_dialog_persists_openai_gpt_5_6_reasoning_and_disabled_sampling_values(make_settings_dialog):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    dialog = make_settings_dialog(
        ui_language="en",
        llm_provider="openai",
        llm_models={"openai": "gpt-5.6-sol"},
    )

    dialog.llm_temperature_spin.setValue(0.4)
    dialog.llm_top_p_spin.setValue(0.8)
    _select_data(dialog.llm_reasoning_effort_combo, "xhigh")

    values = dialog._get_current_values()
    stored = values["llm_model_params"]["openai"]["gpt-5.6-sol"]

    assert stored["temperature"] == 0.4
    assert stored["top_p"] == 0.8
    assert stored["reasoning_effort"] == "xhigh"


@pytest.mark.parametrize("has_default", [True, False], ids=["existing-default", "missing-default"])
def test_openai_reasoning_is_stored_only_for_supported_models(make_settings_dialog, has_default):
    sampling = {"temperature": 0.4, "top_p": 0.8, "max_tokens": 2048 if has_default else 3072}
    params = {"gpt-5.6-sol": {**sampling, "reasoning_effort": "medium"}}
    if has_default:
        params.update({
            "gpt-5-mini": {"temperature": 0.6, "top_p": 0.9, "max_tokens": 1024, "reasoning_effort": "high"},
            "__default__": {"temperature": 0.7, "top_p": 1.0, "max_tokens": 2048, "reasoning_effort": "xhigh"},
        })
    dialog = make_settings_dialog(ui_language="en", llm_provider="openai", llm_models={"openai": "gpt-5.6-sol"},
                                  llm_model_params={"openai": params})
    stored = dialog._get_current_values()["llm_model_params"]["openai"]
    assert stored["gpt-5.6-sol"]["reasoning_effort"] == "medium"
    assert "reasoning_effort" not in stored["__default__"]
    if has_default:
        assert "reasoning_effort" not in stored["gpt-5-mini"]
    else:
        assert stored["__default__"] == sampling


def test_settings_dialog_does_not_apply_openai_gpt_5_6_policy_to_custom_api(make_settings_dialog):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    dialog = make_settings_dialog(
        ui_language="en",
        llm_provider="custom_api",
        custom_api_request_model="gpt-5.6-sol",
        llm_model_params={
            "custom_api": {
                "gpt-5.6-sol": {
                    "temperature": 0.4,
                    "top_p": 0.8,
                    "max_tokens": 2048,
                    "reasoning_effort": "high",
                }
            }
        },
    )

    _assert_sampling_policy(dialog, reasoning=False)
    assert "reasoning_effort" not in dialog._get_model_params("custom_api", "gpt-5.6-sol")


def test_settings_dialog_retranslates_openai_reasoning_controls(open_localized_settings):
    dialog = open_localized_settings(llm_provider="openai", llm_models={"openai": "gpt-5.6-sol"})
    selectors = (
        ("한국어", "UI 언어:", "추론 강도:", ["사용 안 함", "낮음", "보통", "높음", "매우 높음", "최대"], "추론 강도"),
        ("영어", "UI 언어:", "Reasoning Effort:", ["None", "Low", "Medium", "High", "Extra High", "Maximum"], "Reasoning Effort"),
        ("Japanese", "UI language:", "推論強度:", ["なし", "低", "中", "高", "非常に高い", "最大"], "推論強度"),
    )
    for choice, language_label, reasoning_label, levels, hint in selectors:
        dialog.focus_section("window")
        _labeled_combo(dialog, language_label).setCurrentText(choice)
        dialog.focus_section("llm")
        reasoning = _labeled_combo(dialog, reasoning_label)
        assert [reasoning.itemText(index) for index in range(reasoning.count())] == levels
        assert any(all(part in label.text() for part in ("Temperature", "Top P", hint))
                   for label in _visible_widgets(dialog, QLabel))


@pytest.mark.parametrize(
    ("choice", "language", "enabled", "lipsync", "voice_input", "input_label", "japanese", "save"),
    [
        ("한국어", "ko", True, "viseme 립싱크", "음성 입력 (PTT)", "입력 언어:", "일본어", "변경사항 저장"),
        ("영어", "en", False, "Viseme Lip Sync", "Voice input (PTT)", "Input language:", "Japanese", "Save Changes"),
        ("일본어", "ja", True, "ビセム リップシンク", "音声入力 (PTT)", "入力言語:", "日本語", "変更を保存"),
    ],
)
def test_settings_dialog_saves_language_and_voice_choices(
    open_localized_settings, choice, language, enabled, lipsync, voice_input, input_label, japanese, save,
):
    from src.core.settings import Settings

    store = Settings()
    def persist(values, _baseline):
        store.update(values)
        store.save()
        return {"status": "accepted"}

    dialog = open_localized_settings(viseme_lipsync_enabled=enabled, stt_language="en")
    dialog.set_save_handler(persist)
    changes = QSignalSpy(dialog.settings_changed)
    cancelled = QSignalSpy(dialog.settings_cancelled)
    _labeled_combo(dialog, "UI 언어:").setCurrentText(choice)
    dialog.focus_section("tts")
    toggle = _visible_control(dialog, QCheckBox, lipsync)
    assert toggle.isChecked() == enabled
    if language == "ko":
        assert _visible_control(dialog, QCheckBox, "TTS 활성화").isChecked()
    toggle.click()
    _select_visible_tab(dialog, voice_input)
    microphone = _labeled_combo(dialog, input_label)
    assert microphone.currentData() == "en"
    assert {microphone.itemData(i) for i in range(microphone.count())} == {"ko", "en", "ja"}
    microphone.setCurrentText(japanese)
    assert not changes
    _visible_control(dialog, QPushButton, save).click()

    assert len(changes) == 1 and not cancelled and not dialog.isVisible()
    expected = {"ui_language": language, "stt_language": "ja", "viseme_lipsync_enabled": not enabled}
    reloaded = Settings()
    assert {key: changes[0][0][key] for key in expected} == expected
    assert {key: reloaded.get(key) for key in expected} == expected
    reopened = open_localized_settings(**reloaded.config)
    reopened.focus_section("tts")
    assert _visible_control(reopened, QCheckBox, lipsync).isChecked() == (not enabled)
    _select_visible_tab(reopened, voice_input)
    assert _labeled_combo(reopened, input_label).currentText() == japanese


def test_settings_dialog_loads_saves_and_disables_goal_controls(make_settings_dialog):
    dialog = make_settings_dialog(
        enable_ene_goals=False,
        show_ene_goal_button=True,
        bridge=_DummyGoalBridge(),
    )

    assert dialog.enable_ene_goals_check.isChecked() is False
    assert dialog.show_ene_goal_button_check.isChecked() is True
    assert dialog.show_ene_goal_button_check.isEnabled() is False
    assert dialog._goal_title_edit.isEnabled() is False
    assert dialog._goal_add_button.isEnabled() is False

    values = dialog._get_current_values()
    assert values["enable_ene_goals"] is False
    assert values["show_ene_goal_button"] is True

    dialog.enable_ene_goals_check.setChecked(True)
    assert dialog.show_ene_goal_button_check.isEnabled() is True
    assert dialog._goal_title_edit.isEnabled() is True
    assert dialog._get_current_values()["enable_ene_goals"] is True


@pytest.mark.parametrize(
    ("mood_enabled", "analysis_enabled", "controls_enabled"),
    [
        (False, False, False),
        (False, True, False),
        (True, False, True),
        (True, True, True),
    ],
)
def test_settings_dialog_mood_controls_follow_mood_toggle_independently_of_analysis(
    make_settings_dialog, mood_enabled, analysis_enabled, controls_enabled
):
    dialog = make_settings_dialog(
        enable_mood_system=mood_enabled,
        mood_personality_profile="expressive",
        enable_response_analysis=analysis_enabled,
        show_mood_toggle_button=True,
    )

    assert dialog.enable_mood_system_check.isChecked() is mood_enabled
    assert dialog.enable_response_analysis_check.isChecked() is analysis_enabled
    assert dialog.show_mood_toggle_button_check.isChecked() is True
    assert dialog.show_mood_toggle_button_check.isEnabled() is controls_enabled
    assert dialog.mood_personality_profile_combo.isEnabled() is controls_enabled
    assert [
        dialog.mood_personality_profile_combo.itemData(index)
        for index in range(dialog.mood_personality_profile_combo.count())
    ] == ["calm", "balanced", "expressive"]
    assert dialog.mood_personality_profile_combo.currentData() == "expressive"
    assert dialog._get_current_values()["enable_mood_system"] is mood_enabled
    assert dialog._get_current_values()["mood_personality_profile"] == "expressive"


def test_settings_dialog_renders_goal_items_and_calls_bridge_handlers(make_settings_dialog):
    snapshot = {
        "active_goals": [
            {
                "id": "goal_1",
                "type": "short_term",
                "title": "물 마시기",
                "reason": "컨디션 관리",
            }
        ],
        "history": [
            {
                "id": "goal_2",
                "type": "long_term",
                "title": "루틴 정리",
                "reason": "완료됨",
                "status": "completed",
            },
            {
                "type": "short_term",
                "title": "아이디 없는 기록",
                "reason": "레거시 데이터",
                "status": "cancelled",
            }
        ],
    }
    bridge = _DummyGoalBridge(snapshot)

    dialog = make_settings_dialog(
        enable_ene_goals=True,
        show_ene_goal_button=True,
        bridge=bridge,
    )

    assert bridge.calls[0] == ("request_goal_items",)
    assert dialog._goal_items["goal_1"]["title"] == "물 마시기"
    assert dialog._goal_active_list.count() == 1
    assert dialog._goal_history_list.count() == 2

    dialog._retranslate_ui()
    assert dialog._goal_history_list.count() == 2
    assert "아이디 없는 기록" in dialog._goal_history_list.item(1).text()

    dialog._goal_active_list.setCurrentRow(0)
    assert dialog._goal_title_edit.text() == "물 마시기"
    assert dialog._goal_reason_edit.toPlainText() == "컨디션 관리"
    assert dialog._goal_type_combo.isEnabled() is False
    assert dialog._goal_add_button.isEnabled() is False

    dialog._goal_title_edit.setText("물 챙겨 마시기")
    dialog._goal_reason_edit.setPlainText("수정 이유")
    dialog._goal_update_button.click()
    dialog._goal_complete_button.click()
    dialog._goal_cancel_button.click()

    dialog._goal_active_list.clearSelection()
    assert dialog._goal_add_button.isEnabled() is True
    _select_data(dialog._goal_type_combo, "long_term")
    dialog._goal_title_edit.setText("장기 방향 잡기")
    dialog._goal_reason_edit.setPlainText("직접 추가")
    dialog._goal_add_button.click()

    assert ("update_goal_item", "goal_1", "물 챙겨 마시기", "수정 이유") in bridge.calls
    assert ("complete_goal_item", "goal_1", "수정 이유") in bridge.calls
    assert ("cancel_goal_item", "goal_1", "수정 이유") in bridge.calls
    assert ("add_manual_goal", "long_term", "장기 방향 잡기", "직접 추가") in bridge.calls


@pytest.mark.parametrize(("language", "tab", "label", "meaning"), [
    ("ko", "감지·기록", "최소 비활성 시간:", ("마지막 일반 메시지", "승인·저장된 요약", "첫 일반 메시지")),
    ("en", "Detection & logs", "Minimum inactive time:",
     ("last chat message", "approved, saved summary", "first normal message")),
    ("ja", "検知・記録", "最小不在時間:", ("最後の通常メッセージ", "承認・保存された要約", "最初の通常メッセージ")),
])
def test_life_record_settings_describe_restart_and_in_session_timing(open_localized_settings, language, tab, label, meaning):
    dialog = open_localized_settings(ui_language=language)
    dialog.focus_section("behavior")
    _select_visible_tab(dialog, tab)
    assert isinstance(_visible_control(dialog, QLabel, label).buddy(), QSpinBox)
    assert any(all(part in text.text() for part in meaning) for text in _visible_widgets(dialog, QLabel))


def test_settings_dialog_exposes_web_search_controls_and_saves_tavily_key(make_settings_dialog):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="ko_KR")

    dialog = make_settings_dialog(
        ui_language="en",
        web_search_enabled=True,
        web_search_auto_enabled=False,
        web_search_provider="tavily",
        web_search_max_results=4,
        web_search_timeout_sec=17,
        web_search_api_keys={"tavily": "existing-tavily-key"},
    )

    assert dialog.web_search_enabled_check.isChecked() is True
    assert dialog.web_search_auto_enabled_check.isChecked() is False
    assert dialog.web_search_provider_combo.currentData() == "tavily"
    assert dialog.web_search_api_key_edit.text() == "existing-tavily-key"
    assert dialog.web_search_max_results_spin.value() == 4
    assert dialog.web_search_timeout_sec_spin.value() == 17

    dialog.web_search_enabled_check.setChecked(False)
    dialog.web_search_auto_enabled_check.setChecked(True)
    dialog.web_search_api_key_edit.setText("updated-tavily-key")
    dialog.web_search_max_results_spin.setValue(6)
    dialog.web_search_timeout_sec_spin.setValue(22)

    values = dialog._get_current_values()

    assert values["web_search_enabled"] is False
    assert values["web_search_auto_enabled"] is True
    assert values["web_search_provider"] == "tavily"
    assert values["web_search_api_keys"]["tavily"] == "updated-tavily-key"
    assert values["web_search_max_results"] == 6
    assert values["web_search_timeout_sec"] == 22


def _avatar_folder(path, *emotions):
    path.mkdir()
    image = QImage(2, 2, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.cyan)
    for emotion in emotions:
        assert image.save(str(path / f"{emotion}.png"))
    return path


def test_avatar_mode_switch_exposes_controls_and_exports_selected_placement(make_settings_dialog, tmp_path):
    folder = _avatar_folder(tmp_path / "avatar_images", "normal")
    dialog = make_settings_dialog(avatar_mode="live2d", image_avatar_folder=str(folder))
    mode = dialog.avatar_mode_combo
    assert [mode.itemData(i) for i in range(mode.count())] == ["live2d", "image"]
    assert not dialog.live2d_model_group.isHidden() and dialog.image_avatar_group.isHidden()
    _select_data(mode, "image")
    assert mode.currentData() == "image"
    assert dialog.live2d_model_group.isHidden() and not dialog.image_avatar_group.isHidden()
    dialog.image_avatar_scale_spin.setValue(1.25)
    dialog.image_avatar_x_slider.setValue(80)
    dialog.image_avatar_y_slider.setValue(30)
    key = dialog.image_avatar_emotion_list.currentItem().data(Qt.ItemDataRole.UserRole)
    values = dialog._get_current_values()
    assert values["avatar_mode"] == "image" and values["image_avatar_folder"] == folder.as_posix()
    assert values["image_avatar_preview_emotion"] == "normal"
    assert values["image_avatar_placements"][key] == {"scale": 1.25, "x_percent": 80, "y_percent": 30}


def test_avatar_switch_preserves_placements_and_folder_edit_emits_one_preview(make_settings_dialog, tmp_path):
    from src.core.image_avatar import build_image_avatar_payload

    first = _avatar_folder(tmp_path / "first", "normal", "smile")
    second = _avatar_folder(tmp_path / "second", "normal")
    images = build_image_avatar_payload({"image_avatar_folder": str(first)})["images"]
    normal, smile = (images[name]["storageKey"] for name in ("normal", "smile"))
    placement = {"scale": 1.4, "x_percent": 20, "y_percent": 30}
    dialog = make_settings_dialog(avatar_mode="image", image_avatar_folder=str(first),
                                  image_avatar_placements={smile: placement})
    previews = QSignalSpy(dialog.settings_preview)
    scale, x, y = dialog.image_avatar_scale_spin, dialog.image_avatar_x_slider, dialog.image_avatar_y_slider
    scale.setValue(0.8)
    x.setValue(11)
    y.setValue(22)
    dialog.image_avatar_emotion_list.setCurrentRow(1)
    assert dialog._image_avatar_placements[normal] == {"scale": 0.8, "x_percent": 11, "y_percent": 22}
    assert dialog.image_avatar_emotion_list.currentItem().text() == "smile"
    assert (scale.value(), x.value(), y.value()) == (1.4, 20, 30)
    assert dialog._get_current_values()["image_avatar_placements"][smile] == placement
    dialog._preview_settings()
    assert previews[-1][0]["image_avatar_preview_emotion"] == "smile"

    changed_folder = QSignalSpy(dialog.settings_preview)
    dialog.image_avatar_folder_edit.setText(str(second))
    assert not changed_folder
    dialog.image_avatar_folder_edit.editingFinished.emit()
    assert dialog.image_avatar_emotion_list.currentItem().text() == "normal"
    assert [args[0]["image_avatar_preview_emotion"] for args in changed_folder] == ["normal"]


def test_settings_dialog_image_avatar_placement_ignores_non_finite_saved_values(make_settings_dialog, tmp_path):
    from src.core.image_avatar import build_image_avatar_payload

    folder = _avatar_folder(tmp_path / "avatar_images", "normal")
    images = build_image_avatar_payload({"image_avatar_folder": str(folder)})["images"]
    normal = images["normal"]["storageKey"]
    dialog = make_settings_dialog(avatar_mode="image", image_avatar_folder=str(folder),
                                  image_avatar_placements={normal: {"scale": "nan", "x_percent": "nan", "y_percent": "inf"}})
    assert (dialog.image_avatar_scale_spin.value(), dialog.image_avatar_x_slider.value(),
            dialog.image_avatar_y_slider.value()) == (1.0, 50, 50)
    assert dialog._get_current_values()["image_avatar_placements"][normal] == {"scale": 1.0, "x_percent": 50, "y_percent": 50}


def test_settings_dialog_empty_image_avatar_folder_browse_starts_from_avatar_images(make_settings_dialog, monkeypatch, tmp_path):
    from src.ui import settings_dialog_values

    dialog = make_settings_dialog(avatar_mode="image", image_avatar_folder="")
    user_avatar_dir = tmp_path / "user" / "avatar_images"
    bundle_avatar_dir = tmp_path / "bundle" / "avatar_images"
    user_avatar_dir.mkdir(parents=True)
    bundle_avatar_dir.mkdir(parents=True)
    dialog._user_data_root = tmp_path / "user"
    dialog._bundle_root = tmp_path / "bundle"
    starts = []
    monkeypatch.setattr(
        settings_dialog_values.QFileDialog,
        "getExistingDirectory",
        lambda _parent, _title, start_dir: starts.append(start_dir) or "",
    )

    dialog.image_avatar_browse_button.click()

    assert starts == [str(user_avatar_dir)]


def test_settings_dialog_clamps_away_input_grace_to_idle_minutes(make_settings_dialog):
    dialog = make_settings_dialog(
        enable_away_nudge=True,
        away_idle_minutes=20,
        away_input_grace_minutes=30,
    )

    assert dialog.away_input_grace_minutes_spin.maximum() == 20
    assert dialog.away_input_grace_minutes_spin.value() == 20

    dialog.away_idle_minutes_spin.setValue(12)

    assert dialog.away_input_grace_minutes_spin.maximum() == 12
    assert dialog.away_input_grace_minutes_spin.value() == 12
    assert dialog._get_current_values()["away_input_grace_minutes"] == 12


def test_shared_observation_intervals_refresh_an_open_dialog_without_overwriting_edits(make_settings_dialog):
    class IntervalBridge(QObject):
        observation_intervals_changed = pyqtSignal(int, int)
        visual_context_changed = pyqtSignal(int)

    bridge = IntervalBridge()

    dialog = make_settings_dialog(bridge=bridge)
    turns = dialog.visual_context_turns_spin
    assert (turns.minimum(), turns.maximum(), turns.value()) == (0, 20, 5)
    bridge.visual_context_changed.emit(7)
    assert turns.value() == 7
    turns.setValue(0)
    bridge.visual_context_changed.emit(9)
    assert turns.value() == 0
    sample, request = dialog.observation_sample_seconds_spin, dialog.observation_request_seconds_spin
    assert (sample.value(), request.value()) == (30, 300)
    assert (sample.minimum(), sample.maximum(), request.minimum(), request.maximum()) == (1, 86400, 1, 86400)
    assert sample.suffix().strip() == request.suffix().strip() == "초"
    bridge.observation_intervals_changed.emit(24, 330)
    assert (sample.value(), request.value()) == (24, 330)
    sample.setValue(45)
    bridge.observation_intervals_changed.emit(26, 710)
    assert (sample.value(), request.value()) == (45, 710)
    saved = {}
    def save(values, baseline):
        saved.update(values)
        return {"status": "accepted", "values": values}
    dialog.set_save_handler(save)
    dialog._save_settings()
    assert saved["observation_sample_seconds"] == 45
    assert saved["visual_context_turns"] == 0
    assert "observation_request_seconds" not in saved


def test_settings_dialog_exposes_typing_effect_controls_and_saves_values(make_settings_dialog):
    dialog = make_settings_dialog(
        typing_effect_enabled=True,
        typing_effect_speed="normal",
    )

    assert dialog.typing_effect_check.isChecked() is True
    assert [dialog.typing_effect_speed_combo.itemData(index) for index in range(dialog.typing_effect_speed_combo.count())] == [
        "fast",
        "normal",
        "slow",
    ]
    assert dialog.typing_effect_speed_combo.currentData() == "normal"

    dialog.typing_effect_check.setChecked(False)
    assert dialog.typing_effect_speed_combo.isEnabled() is False

    dialog.typing_effect_check.setChecked(True)
    _select_data(dialog.typing_effect_speed_combo, "slow")

    current_values = dialog._get_current_values()
    assert current_values["typing_effect_enabled"] is True
    assert current_values["typing_effect_speed"] == "slow"


def test_chat_and_prompt_toggles_save_each_changed_field_independently(make_settings_dialog):
    controls = {
        "message_split_enabled": ("message_split_check", False),
        "enable_proactive_conversation": ("enable_proactive_conversation_check", False),
        "enable_response_analysis": ("enable_response_analysis_check", False),
        "enable_schedule_recognition": ("enable_schedule_recognition_check", False),
        "enable_conversation_promises": ("enable_conversation_promises_check", True),
    }
    expected = {key: initial for key, (_, initial) in controls.items()}
    dialog = make_settings_dialog(**expected)
    for key, (attr, initial) in controls.items():
        toggle = getattr(dialog, attr)
        assert toggle.isChecked() is initial, key
        toggle.setChecked(not initial)
        expected[key] = not initial
        values = dialog._get_current_values()
        assert {name: values[name] for name in expected} == expected


def test_model_expression_motion_editor_auto_manual_and_expression_only(make_settings_dialog, tmp_path):
    models = []
    for name in ("lantern", "cloud"):
        folder = tmp_path / name
        (folder / "emotions").mkdir(parents=True)
        model = folder / "model.model3.json"
        model.write_text("{}", encoding="utf-8")
        for expression in ("happy", "quiet_wave"):
            (folder / "emotions" / f"{expression}.exp3.json").write_text("{}", encoding="utf-8")
        models.append(model.as_posix())
    first, second = models
    initial = {"ui_language": "ko", "model_json_path": first, "response_motion_mode": "accent",
               "emotion_motion_overrides": {first: {"absent_file": "sad"}}}

    dialog = make_settings_dialog(**initial)
    expression = dialog.motion_expression_combo
    motion = dialog.expression_motion_target_combo
    assert expression.currentText() == "happy"
    assert motion.currentData() == "auto" and "기쁨" in motion.currentText()
    assert motion.count() == 15
    _select_data(motion, "none")
    _select_data(expression, "quiet_wave")
    assert motion.currentData() == "auto" and "표정만 사용" in motion.currentText()
    _select_data(motion, "worried")
    first_snapshot = dialog._get_current_values()["emotion_motion_overrides"]
    assert first_snapshot[first] == {"absent_file": "sad", "happy": "none", "quiet_wave": "worried"}

    dialog.model_json_path_edit.setText(second)
    _select_data(expression, "quiet_wave")
    assert motion.currentData() == "auto"
    _select_data(motion, "love")
    dialog.model_json_path_edit.setText(first)
    _select_data(expression, "happy")
    assert motion.currentData() == "none"
    _select_data(motion, "auto")
    assert first_snapshot[first]["happy"] == "none"
    assert initial["emotion_motion_overrides"] == {first: {"absent_file": "sad"}}
    (Path(first).parent / "emotions/Quiet-Wave.exp3.json").write_text("{}", encoding="utf-8")
    (Path(first).parent / "emotions/Quiet Smile #2.exp3.json").write_text("{}", encoding="utf-8")
    dialog.refresh_motion_expressions_button.click()
    _select_data(expression, "quiet smile #2")
    assert expression.currentText() == "Quiet Smile #2"
    _select_data(motion, "shy")
    _select_data(expression, "quiet-wave")
    assert expression.currentText() == "Quiet-Wave"
    assert motion.currentData() == "auto"
    _select_data(dialog.ui_language_combo, "en")
    assert "Expression only" in motion.currentText()
    _select_data(expression, "quiet_wave")
    assert motion.currentData() == "worried"
    values = dialog._get_current_values()
    assert values["emotion_motion_overrides"] == {
        first: {"absent_file": "sad", "quiet_wave": "worried", "quiet smile #2": "shy"},
        second: {"quiet_wave": "love"},
    }
    dialog.model_json_path_edit.setText((tmp_path / "missing.model3.json").as_posix())
    assert expression.count() == 0 and not motion.isEnabled()
    assert dialog._get_current_values()["emotion_motion_overrides"] == values["emotion_motion_overrides"]
    dialog._cancel_settings()

    reopened = make_settings_dialog(**values)
    _select_data(reopened.motion_expression_combo, "quiet_wave")
    assert reopened.expression_motion_target_combo.currentData() == "worried"
    saved = []
    reopened.settings_changed.connect(saved.append)
    reopened.set_save_handler(lambda draft, baseline: {"status": "accepted", "values": draft})
    reopened._save_settings()
    assert saved[0]["emotion_motion_overrides"] == values["emotion_motion_overrides"]


def test_settings_dialog_exposes_synthetic_gesture_controls_and_saves_values(make_settings_dialog):
    dialog = make_settings_dialog(
        enable_synthetic_gestures=False,
        synthetic_gesture_scale=1.4,
        enable_idle_synthetic_gestures=True,
        idle_synthetic_gesture_frequency="high",
        enable_expressive_motion=True,
        expressive_motion_strength=1.2,
        expressive_motion_speed=0.8,
        expressive_motion_speech_boost=1.5,
        enable_expressive_pose_transitions=True,
    )

    expression_group = dialog.response_motion_mode_combo.parentWidget()
    assert expression_group.title() == "표정과 감정 동작"
    assert dialog.response_motion_mode_combo.currentData() == "classic"
    assert dialog.response_motion_details.isHidden()
    assert dialog.response_motion_mode_combo.findData("follow") == -1
    assert dialog.response_gesture_repeat_spin.isHidden()
    _select_data(dialog.response_motion_mode_combo, "accent")
    dialog.emotion_motion_check.setChecked(False)
    assert dialog.emotion_motion_preset_combo.isVisibleTo(expression_group)
    assert not dialog.emotion_motion_head_spin.isVisibleTo(expression_group)
    assert not dialog.emotion_motion_body_spin.isVisibleTo(expression_group)
    _select_data(dialog.emotion_motion_preset_combo, "gentle")
    assert dialog._get_current_values()["emotion_motion_preset"] == "gentle"
    dialog.emotion_motion_check.setChecked(True)
    assert not dialog.response_motion_details.isHidden()
    dialog.emotion_motion_head_spin.setValue(0)
    dialog.emotion_motion_body_spin.setValue(175)
    assert dialog.enable_synthetic_gestures_check.parentWidget().title() == "응답 제스처"
    assert dialog.idle_motion_check.parentWidget().title() == "대기 모션"
    assert dialog.head_pat_check.parentWidget().title() == "머리 쓰다듬기"
    assert dialog.enable_synthetic_gestures_check.isChecked() is False
    assert dialog.synthetic_gesture_scale_spin.value() == 1.4
    assert dialog.enable_idle_synthetic_gestures_check.isChecked() is True
    assert dialog.idle_synthetic_gesture_frequency_combo.currentData() == "high"
    assert dialog.expressive_motion_check.isChecked() is True
    assert dialog.expressive_motion_strength_spin.value() == 1.2
    assert dialog.expressive_motion_speed_spin.value() == 0.8
    assert dialog.expressive_motion_speech_boost_spin.value() == 1.5
    assert dialog.expressive_pose_transitions_check.isChecked() is True

    dialog.enable_synthetic_gestures_check.setChecked(True)
    assert not dialog.response_gesture_repeat_spin.isHidden()
    model_a = "samples/blue/avatar.model3.json"
    model_b = "samples/green/avatar.model3.json"
    dialog.model_json_path_edit.setText(model_a)
    assert dialog.response_gesture_repeat_spin.value() == 0
    assert dialog.emotion_overlap_spin.value() == 28
    dialog.emotion_overlap_spin.setValue(60)
    dialog.response_gesture_repeat_spin.setValue(3)
    dialog.model_json_path_edit.setText(model_b)
    assert dialog.response_gesture_repeat_spin.value() == 0
    assert dialog.emotion_overlap_spin.value() == 28
    dialog.emotion_overlap_spin.setValue(0)
    dialog.response_gesture_repeat_spin.setValue(1)
    dialog.model_json_path_edit.setText(model_a)
    assert dialog.response_gesture_repeat_spin.value() == 3
    assert dialog.emotion_overlap_spin.value() == 60
    dialog.synthetic_gesture_scale_spin.setValue(1.8)
    dialog.response_gesture_head_spin.setValue(150)
    dialog.response_gesture_body_spin.setValue(0)
    dialog.enable_idle_synthetic_gestures_check.setChecked(False)
    dialog.expressive_motion_check.setChecked(False)
    dialog.expressive_motion_strength_spin.setValue(1.8)
    dialog.expressive_motion_speed_spin.setValue(1.3)
    dialog.expressive_motion_speech_boost_spin.setValue(0.6)
    dialog.expressive_pose_transitions_check.setChecked(False)
    _select_data(dialog.idle_synthetic_gesture_frequency_combo, "low")

    current_values = dialog._get_current_values()
    assert current_values["enable_synthetic_gestures"] is True
    assert current_values["synthetic_gesture_scale"] == 1.8
    assert current_values["response_gesture_head_strength"] == 1.5
    assert current_values["response_gesture_body_strength"] == 0
    assert current_values["response_motion_mode"] == "accent"
    assert current_values["response_gesture_repeat_limits"] == {model_a: 3, model_b: 1}
    assert current_values["emotion_motion_overlap_percentages"] == {model_a: 60, model_b: 0}
    dialog.emotion_overlap_spin.setValue(28)
    assert dialog._get_current_values()["emotion_motion_overlap_percentages"] == {model_b: 0}
    assert current_values["enable_emotion_motion"] is True
    assert current_values["emotion_motion_preset"] == "gentle"
    assert current_values["emotion_motion_head_strength"] == 0
    assert current_values["emotion_motion_body_strength"] == 1.75
    assert current_values["enable_idle_synthetic_gestures"] is False
    assert current_values["idle_synthetic_gesture_frequency"] == "low"
    assert current_values["enable_expressive_motion"] is False
    assert current_values["expressive_motion_strength"] == 1.8
    assert current_values["expressive_motion_speed"] == 1.3
    assert current_values["expressive_motion_speech_boost"] == 0.6
    assert current_values["enable_expressive_pose_transitions"] is False


def test_settings_dialog_exposes_ene_thought_context_controls_and_saves_values(make_settings_dialog):
    dialog = make_settings_dialog(
        enable_ene_thoughts=True,
        include_ene_thoughts_in_context=False,
        ene_thought_context_limit=2,
    )

    assert dialog.enable_ene_thoughts_check.isChecked() is True
    assert dialog.include_ene_thoughts_in_context_check.isEnabled() is True
    assert dialog.include_ene_thoughts_in_context_check.isChecked() is False
    assert dialog.ene_thought_context_limit_spin.value() == 2
    assert dialog.ene_thought_context_limit_spin.isEnabled() is False

    dialog.include_ene_thoughts_in_context_check.setChecked(True)
    dialog.ene_thought_context_limit_spin.setValue(5)
    current_values = dialog._get_current_values()
    assert current_values["include_ene_thoughts_in_context"] is True
    assert current_values["ene_thought_context_limit"] == 5

    dialog.enable_ene_thoughts_check.setChecked(False)
    assert dialog.include_ene_thoughts_in_context_check.isEnabled() is False
    assert dialog.ene_thought_context_limit_spin.isEnabled() is False


def test_settings_dialog_cancels_language_preview_without_saving(open_localized_settings):
    from src.core.i18n import tr

    dialog = open_localized_settings()
    changes = QSignalSpy(dialog.settings_changed)
    previews = QSignalSpy(dialog.settings_preview)
    cancelled = QSignalSpy(dialog.settings_cancelled)
    committed = []
    dialog.set_save_handler(lambda values, _: committed.append(values) or {"status": "accepted"})
    selector = _labeled_combo(dialog, "UI 언어:")
    assert selector.currentText() == "한국어"
    assert {selector.itemData(i) for i in range(selector.count())} == {"auto", "ko", "en", "ja"}
    selector.setCurrentText("영어")

    assert dialog.windowTitle() == "ENE Settings"
    assert selector.findText("System default") >= 0
    assert previews and previews[-1][0]["ui_language"] == "en"
    assert not changes and not committed
    assert tr("settings.window.title") == "ENE 설정"
    assert {"Window Settings", "Window position, size, and language."} <= {
        label.text() for label in _visible_widgets(dialog, QLabel)
    }
    assert "General" in {group.title() for group in _visible_widgets(dialog, QGroupBox)}
    dialog.focus_section("tts")
    _select_visible_tab(dialog, "Voice input (PTT)")
    assert _visible_control(dialog, QPushButton, "Set Hotkey").isEnabled()

    _visible_control(dialog, QPushButton, "Cancel").click()
    assert len(cancelled) == 1 and not changes and not committed
    assert not dialog.isVisible()
    assert tr("settings.window.title") == "ENE 설정"
    assert open_localized_settings().windowTitle() == "ENE 설정"


def test_settings_dialog_retranslates_open_and_newly_visited_sections(open_localized_settings):
    dialog = open_localized_settings(memory_manager=_DummyMemoryManager([]))
    dialog.focus_section("profile")
    QApplication.processEvents()
    assert "항목 이름" in {edit.placeholderText() for edit in _visible_widgets(dialog, QLineEdit)}
    assert {"기본 설정", "학습 정보"} <= {group.title() for group in _visible_widgets(dialog, QGroupBox)}
    dialog.focus_section("memory")
    QApplication.processEvents()
    _select_visible_tab(dialog, "장기 기억")
    _visible_control(dialog, QPushButton, "선택된 기억").click()
    assert {"관련 항목", "중요한 이유"} <= {label.text() for label in _visible_widgets(dialog, QLabel)}
    dialog.focus_section("window")
    _labeled_combo(dialog, "UI 언어:").setCurrentText("일본어")
    assert _labeled_combo(dialog, "UI 言語:").findText("システムの既定値") >= 0

    dialog.focus_section("memory")
    assert {"エンティティ", "重要理由"} <= {label.text() for label in _visible_widgets(dialog, QLabel)}

    dialog.focus_section("profile")
    tabs = _select_visible_tab(dialog, "ユーザー/ENE記憶")
    assert {tabs.tabText(i) for i in range(tabs.count())} == {
        "長期記憶", "トピック記憶", "ユーザー/ENE記憶", "一緒に過ごした時間",
    }
    assert "項目名" in {edit.placeholderText() for edit in _visible_widgets(dialog, QLineEdit)}
    assert {"基本情報", "好みと苦手", "基本設定", "学習情報"} <= {
        group.title() for group in _visible_widgets(dialog, QGroupBox)
    }
    assert {"メモリ管理", "user_profile.json 読み込み完了", "新しい項目"} <= {
        label.text() for label in _visible_widgets(dialog, QLabel)
    }
    _visible_control(dialog, QPushButton, "整理案を作成")
    _select_visible_tab(dialog, "長期記憶")
    assert "メモリ検索範囲" in {label.text() for label in _visible_widgets(dialog, QLabel)}
    assert any(spin.specialValueText() == "現在のメッセージのみ" and spin.suffix() == " ターン"
               for spin in _visible_widgets(dialog, QSpinBox))

    dialog.focus_section("prompt")
    QApplication.processEvents()
    assert "感情キー (例: shy)" in {edit.placeholderText() for edit in _visible_widgets(dialog, QLineEdit)}
    assert "感情一覧と使用ガイド" in {group.title() for group in _visible_widgets(dialog, QGroupBox)}
    assert "プロンプト Markdown 読み込み完了" in {label.text() for label in _visible_widgets(dialog, QLabel)}
    assert {"再読み込み", "保存"} <= {button.text() for button in _visible_widgets(dialog, QPushButton)}
    dialog.focus_section("window")
    _labeled_combo(dialog, "UI 言語:").setCurrentText("英語")
    dialog.focus_section("prompt")
    assert {"New Emotion", "Apply to List", "Reload"} <= {
        button.text() for button in _visible_widgets(dialog, QPushButton)
    }
    assert any("BASE_SYSTEM_PROMPT" in label.text() and "characters:" in label.text()
               for label in _visible_widgets(dialog, QLabel))


def test_calendar_dialog_translates_visible_strings_and_confirmations(monkeypatch):
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES)
    manager = _DummyCalendarManager()
    dialog = CalendarDialog(manager)
    dialog.show()
    try:
        assert dialog.windowTitle() == "ENE カレンダー"
        assert {"日付を選択してください", "予定:"} <= {label.text() for label in _visible_widgets(dialog, QLabel)}
        assert _visible_control(dialog, QPushButton, "閉じる").isEnabled()
        calendar = dialog.findChild(QCalendarWidget)
        grid = calendar.findChild(QTableView)

        def click_date(day):
            calendar.setSelectedDate(QDate(2026, 3, day))
            QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=grid.visualRect(grid.currentIndex()).center())

        click_date(24)
        texts = {label.text().strip() for label in _visible_widgets(dialog, QLabel)}
        assert {"2026/03/24", "💬 3回 | 🖐 1回", "出典: AI抽出", "出典: ユーザー作成"} <= texts
        questions = []
        def decline(_parent, title, text, _buttons, default):
            questions.append((title, text, default))
            return QMessageBox.StandardButton.No

        monkeypatch.setattr(QMessageBox, "question", decline)
        events = dialog.findChild(QListWidget)
        events.itemWidget(events.item(0)).findChild(QPushButton).click()
        assert questions == [("予定を削除", "この予定を削除しますか？", QMessageBox.StandardButton.No)]
        assert not manager.deleted_event_ids and events.count() == 2
        click_date(25)
        assert events.count() == 1 and events.item(0).text() == "予定はありません"
    finally:
        dialog.close()


def test_profile_dialog_translates_sections_fields_and_empty_state(monkeypatch):
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    profile = _DummyUserProfile(
        basic_info={
            "name": "sample-name",
            "gender": "sample-gender",
            "birthday": "sample-date",
            "occupation": "sample-role",
            "major": "sample-field",
            "location": "sample-place",
        },
        preferences={"likes": ["Jazz"], "dislikes": []},
        facts=[
            SimpleNamespace(
                timestamp="2026-03-24T09:30:00",
                category="preference",
                content="Enjoys calm workspaces",
                source="conversation",
            ),
            SimpleNamespace(
                timestamp="2026-03-23T08:15:00",
                category="goal",
                content="Plans to practice English daily",
                source="conversation summary (2026-03-23 08:15)",
            )
        ],
    )
    dialog = ProfileDialog(profile)
    dialog.show()

    assert dialog.windowTitle() == "プロフィール管理"
    assert dialog.stats_label.text() == "基本情報 6件 | 抽出情報 2件 | 好み 1件"
    assert {button.text() for button in dialog.findChildren(QPushButton)} >= {"🗑️ 削除", "🔄 更新", "閉じる"}

    item_texts = [dialog.profile_list.item(index).text() for index in range(dialog.profile_list.count()) if dialog.profile_list.item(index).text()]
    assert "📋 基本情報" in item_texts
    assert "❤️ 趣味・好み" in item_texts
    assert "🤖 抽出情報" in item_texts
    assert "  • 名前: sample-name" in item_texts
    assert "  • 性別: sample-gender" in item_texts
    assert "  • 職業: sample-role" in item_texts
    assert "  • 居住地: sample-place" in item_texts

    fact_widget = dialog.profile_list.itemWidget(dialog.profile_list.item(dialog.profile_list.count() - 1))
    recent_fact_widget = dialog.profile_list.itemWidget(dialog.profile_list.item(dialog.profile_list.count() - 2))
    recent_fact_texts = [label.text() for label in recent_fact_widget.findChildren(QLabel)]
    assert "[好み]" in recent_fact_texts
    assert "出典: 会話" in recent_fact_texts

    fact_texts = [label.text() for label in fact_widget.findChildren(QLabel)]
    assert "[目標]" in fact_texts
    assert "出典: 会話の要約 (2026-03-23 08:15)" in fact_texts

    dialog.profile_list.setCurrentRow(dialog.profile_list.count() - 1)
    questions = []

    def fake_question(parent, title, text, buttons, default_button):
        questions.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox.question", fake_question)
    _visible_control(dialog, QPushButton, "🗑️ 削除").click()

    assert questions == [("削除の確認", "選択したプロフィール情報を削除しますか？")]
    dialog.close()

    empty_dialog = ProfileDialog(_DummyUserProfile())
    assert empty_dialog.profile_list.item(0).text() == "登録されたプロフィール情報はありません。"
    empty_dialog.close()

    dislikes_only_dialog = ProfileDialog(
        _DummyUserProfile(
            preferences={"likes": [], "dislikes": ["Crowded spaces"]},
        )
    )
    dislikes_item_texts = [
        dislikes_only_dialog.profile_list.item(index).text()
        for index in range(dislikes_only_dialog.profile_list.count())
        if dislikes_only_dialog.profile_list.item(index).text()
    ]
    assert dislikes_only_dialog.stats_label.text() == "基本情報 0件 | 抽出情報 0件 | 好み 1件"
    assert "❤️ 趣味・好み" in dislikes_item_texts
    assert "  • 苦手: Crowded spaces" in dislikes_item_texts
    assert "登録されたプロフィール情報はありません。" not in dislikes_item_texts
    dislikes_only_dialog.close()


def test_ene_profile_dialog_translates_sections_and_controls():
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    from src.ui.ene_profile_dialog import EneProfileDialog

    profile = _DummyEneProfile(
        core_profile={
            "identity": ["예시 속성 A"],
            "speaking_style": ["예시 속성 B"],
            "relationship_tone": ["예시 속성 C"],
        },
        facts=[
            SimpleNamespace(
                timestamp="2026-03-24T09:30:00",
                category="speaking_style",
                content="예시 항목 D",
                source="대화 요약 (2026-03-24 09:30)",
                origin="auto",
                auto_update=True,
            )
        ],
    )
    dialog = EneProfileDialog(profile)

    assert dialog.windowTitle() == "エネ情報管理"
    assert dialog.stats_label.text() == "基本設定 3件 | 学習情報 1件"
    assert dialog.core_group.title() == "基本設定"
    assert dialog.fact_group.title() == "学習情報"
    assert {button.text() for button in dialog.findChildren(QPushButton)} >= {"閉じる", "更新", "保存"}
    assert dialog.core_list.count() == 3
    assert dialog.fact_list.count() == 1
    assert "自己定義" in dialog.core_list.item(0).text()
    assert "話し方" in dialog.fact_list.item(0).text()
    dialog.close()


@pytest.mark.parametrize("embedded", [False, True])
def test_memory_dialog_keeps_both_tabs_and_applies_topic_theme(embedded):
    knowledge = _DummyKnowledgeMapManager([])
    dialog = MemoryDialog(_DummyMemoryManager([]), knowledge_map_manager=knowledge, embedded=embedded)
    assert [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())] == ["장기 기억", "주제 기억 지도"]
    assert dialog.topic_memory_panel.manager is knowledge
    dialog.apply_theme(_PANEL_THEME)
    assert dialog.topic_memory_panel._theme_values["theme_accent_color"] == "#D94A67"
    dialog.close()


def test_memory_dialog_keeps_explicit_falsy_topic_memory_manager():
    class FalsyKnowledgeMapManager(_DummyKnowledgeMapManager):
        def __bool__(self):
            return False

    memory_manager = _DummyMemoryManager([])
    explicit_manager = FalsyKnowledgeMapManager([])
    bridge_manager = _DummyKnowledgeMapManager([])
    bridge = SimpleNamespace(knowledge_map_manager=bridge_manager)

    dialog = MemoryDialog(
        memory_manager,
        bridge=bridge,
        knowledge_map_manager=explicit_manager,
    )

    assert dialog.knowledge_map_manager is explicit_manager
    assert dialog.topic_memory_panel.manager is explicit_manager
    dialog.close()


def test_memory_dialog_translates_visible_strings_states_and_profile_warnings(monkeypatch):
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    clue = _clue(confidence=0.75, source_memory_id="memory-1",
                 history=[TopicMemoryHistoryItem(state="draft", text="Synthetic previous note.")])
    bridge = SimpleNamespace(
        summarize_threshold=8, user_profile=None, ene_profile=_DummyEneProfile(),
        settings=_DummySettings({"max_important_memories": 4, "max_similar_memories": 5,
                                 "min_similarity": 0.42, "max_recent_memories": 2}),
        knowledge_map_manager=_DummyKnowledgeMapManager([_atlas_topic(clue)]),
    )
    manager = _DummyMemoryManager([
        _sample_memory(timestamp="2026-03-24T10:15:00", summary="Keeps launch checklists ready",
                       tags=["ops", "launch"], is_important=True, embedding=[0.1], original_messages=["a", "b"],
                       source="legacy", memory_type="preference", confidence=0.6, entity_names=["ENE", "Obsidian"],
                       importance_reason="legacy_important", migration_meta={"migration_version": 1}),
        _sample_memory(id="memory-2", timestamp="2026-03-23T08:00:00", summary="",
                       tags=["archive"], original_messages=["c"]),
    ])
    dialog = MemoryDialog(manager, bridge=bridge)

    topic_panel = dialog.topic_memory_panel
    assert dialog.tabs.tabText(0) == "長期記憶"
    assert dialog.tabs.tabText(1) == "トピック記憶マップ"
    assert topic_panel.search_input.placeholderText() == "トピック、手がかり、検索語で絞り込み"
    assert topic_panel.state_filter.itemText(0) == "すべての状態"
    assert topic_panel.refresh_btn.text() == "マップを更新"
    assert topic_panel.summary_label.text() == "1件のトピック · 1件の手がかり"
    assert topic_panel._graph.nodes["root"].label == "トピック記憶"
    assert topic_panel.detail_title.text() == "Project Atlas"

    topic_detail = topic_panel.detail_body.toPlainText()
    assert "別名: Atlas" in topic_detail
    assert "検索の手がかり: roadmap" in topic_detail

    topic_panel._select_node("clue:topic-1:clue-1")
    clue_detail = topic_panel.detail_body.toPlainText()
    assert "状態: active" in clue_detail
    assert "種類: status" in clue_detail
    assert "信頼度: 0.75" in clue_detail
    assert "元の記憶: memory-1" in clue_detail
    assert "履歴" in clue_detail

    fallback = TopicMemoryTopic(id="topic-fallback", keyword="Fallback Topic",
                                clues=[_clue("clue-fallback", "Synthetic fallback clue.", subject="", kind="")])
    fallback_panel = TopicMemoryMindmapPanel(_DummyKnowledgeMapManager([fallback]))
    assert fallback_panel._graph.nodes["root"].label == "トピック記憶"
    assert fallback_panel._graph.nodes["clue:topic-fallback:clue-fallback"].label == "手がかり"
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")
    fallback_panel.retranslate_ui()
    assert fallback_panel._graph.nodes["root"].label == "Topic memory"
    assert fallback_panel._graph.nodes["clue:topic-fallback:clue-fallback"].label == "Clue"
    fallback_panel.close()
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES, system_locale="en_US")

    topic_panel.search_input.setText("missing")
    assert topic_panel.summary_label.text() == "0件のトピック · 0件の手がかり"
    assert topic_panel.detail_title.text() == "選択されたトピック記憶はありません"
    assert topic_panel.detail_body.toPlainText() == "マップでトピックや手がかりを選択すると詳細が表示されます。"
    topic_panel.search_input.clear()

    unavailable_panel = TopicMemoryMindmapPanel(None)
    unavailable_panel.refresh()
    assert unavailable_panel.detail_title.text() == "トピック記憶を使用できません"
    assert unavailable_panel.detail_body.toPlainText() == "トピック記憶マネージャーが初期化されていません。"
    unavailable_panel.close()

    assert dialog.windowTitle() == "ENE メモリ管理"
    assert dialog.search_input.placeholderText() == "メモリのタイトル、要約、タグを検索"
    assert dialog.important_filter_btn.text() == "重要のみ"
    assert dialog.source_filter_btn.text() == "由来: すべて"
    assert dialog.type_filter_btn.text() == "種類: すべて"
    assert dialog.sort_button.text() == "新しい順"
    assert dialog.rebuild_embeddings_btn.text() == "埋め込みを再生成"
    assert dialog.list_hint_label.text() == "2件を表示中"
    assert dialog.important_btn.text() == "重要を解除"
    assert dialog.delete_btn.text() == "メモリを削除"
    assert dialog.inspector_source_value.text() == "2件のメッセージ"
    assert dialog.inspector_memory_source_value.text() == "旧データ"
    assert dialog.inspector_memory_type_value.text() == "好み"
    assert dialog.inspector_confidence_value.text() == "60%"
    assert dialog.inspector_migration_value.text() == "移行済み"
    assert dialog.inspector_entities_value.text() == "ENE, Obsidian"
    assert dialog.inspector_importance_reason_value.text() == "旧重要メモリ"
    assert dialog.inspector_important_value.text() == "保持対象"
    assert dialog.inspector_embedding_value.text() == "接続済み"
    assert dialog.total_metric.value_label.text() == "2"
    assert dialog.important_metric.value_label.text() == "1"
    assert dialog.embedding_metric.detail_label.text() == "1件接続"
    assert dialog.threshold_metric.value_label.text() == "8件"

    metric_labels = {label.text() for label in dialog.findChildren(QLabel, "MetricLabel")}
    assert {"総メモリ", "重要メモリ", "埋め込みカバレッジ", "自動要約基準"} <= metric_labels

    key_labels = {label.text() for label in dialog.findChildren(QLabel, "KeyValueLabel")}
    assert {"メモリ時刻", "元メッセージ数", "由来", "種類", "信頼度", "移行状態", "エンティティ", "重要理由", "重要度", "埋め込み状態"} <= key_labels

    first_memory_widget = dialog.memory_list.itemWidget(dialog.memory_list.item(0))
    assert {"旧メモリ", "好み"} <= {label.text() for label in first_memory_widget.findChildren(QLabel)}

    dialog.source_filter_btn.click()
    assert dialog.source_filter_btn.text() == "由来: 旧メモリ"
    assert dialog.list_hint_label.text() == "1件を表示中"
    assert dialog.inspector_title.text() == "Keeps launch checklists ready"

    dialog.type_filter_btn.click()
    assert dialog.type_filter_btn.text() == "種類: 好み"
    assert dialog.list_hint_label.text() == "1件を表示中"

    dialog.source_filter_btn.click()
    assert dialog.source_filter_btn.text() == "由来: 会話"
    assert dialog.list_hint_label.text() == "0件を表示中"

    dialog.type_filter_btn.click()
    assert dialog.type_filter_btn.text() == "種類: 事実"
    assert dialog.list_hint_label.text() == "1件を表示中"
    assert dialog.inspector_memory_source_value.text() == "会話"
    assert dialog.inspector_memory_type_value.text() == "事実"
    assert dialog.inspector_entities_value.text() == "なし"
    assert dialog.inspector_importance_reason_value.text() == "なし"

    dialog.sort_button.click()
    assert dialog.sort_button.text() == "古い順"
    dialog.source_filter_btn.click()
    dialog.type_filter_btn.click()
    dialog._select_memory_by_id("memory-1")

    questions, warnings, infos = [], [], []
    def decline(parent, title, text, buttons, default):
        questions.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, text: warnings.append((title, text)))
    monkeypatch.setattr(QMessageBox, "information", lambda _, title, text: infos.append((title, text)))
    open_profile, open_ene_profile = Mock(), Mock()
    monkeypatch.setattr("src.ui.profile_dialog.ProfileDialog.exec", open_profile)
    monkeypatch.setattr("src.ui.ene_profile_dialog.EneProfileDialog.exec", open_ene_profile)
    dialog.delete_btn.click()
    delattr(dialog.bridge, "user_profile")
    dialog._show_profile_dialog()
    delattr(dialog.bridge, "ene_profile")
    dialog._show_ene_profile_dialog()

    assert questions == [("削除の確認", "`Keeps launch checklists ready` を削除しますか？")]
    assert warnings == [
        ("プロフィールなし", "ユーザープロフィールが初期化されていません。"),
        ("エネ情報なし", "エネプロフィールが初期化されていません。"),
    ]

    bridge.user_profile = _TruthyEmptyUserProfile()
    bridge.ene_profile = _DummyEneProfile()
    dialog._show_profile_dialog()
    dialog._show_ene_profile_dialog()
    assert infos == [
        (
            "プロフィール情報なし",
            "まだ保存されたプロフィール情報はありません。\n会話すると自動で情報が抽出されます。",
        ),
        (
            "エネ情報なし",
            "まだ保存されたエネ情報はありません。\n会話を重ねると自動で自己情報が蓄積されます。",
        ),
    ]
    open_profile.assert_not_called()
    open_ene_profile.assert_not_called()
    dialog.close()

    empty_dialog = MemoryDialog(_DummyMemoryManager([]), bridge=bridge)
    assert empty_dialog.inspector_title.text() == "選択されたメモリはありません"
    assert empty_dialog.inspector_body.text() == "左の一覧からメモリを選ぶと、詳細情報と管理アクションがここに表示されます。"
    assert empty_dialog.list_hint_label.text() == "0件を表示中"
    empty_dialog.close()


@pytest.mark.parametrize("failure", [False, True], ids=["updated", "failed"])
def test_memory_rebuild_button_runs_managers_and_reports_result(monkeypatch, failure):
    from unittest.mock import AsyncMock

    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES)
    memory = _DummyMemoryManager([] if failure else [_sample_memory(embedding=[0.1])])
    knowledge = None if failure else _DummyKnowledgeMapManager([_atlas_topic(_clue(embedding=[0.2]))])
    if failure:
        memory.regenerate_embeddings = AsyncMock(side_effect=RuntimeError("network unavailable"))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    info, warning = Mock(), Mock()
    monkeypatch.setattr(QMessageBox, "information", info)
    monkeypatch.setattr(QMessageBox, "warning", warning)

    dialog = MemoryDialog(memory, knowledge_map_manager=knowledge)
    dialog.rebuild_embeddings_btn.click()
    assert dialog.rebuild_embeddings_btn.isEnabled()
    if failure:
        memory.regenerate_embeddings.assert_awaited_once()
        warning.assert_called_once_with(dialog, "Embedding rebuild failed", "Embedding rebuild failed: network unavailable")
        info.assert_not_called()
    else:
        assert (memory.regenerate_calls, knowledge.regenerate_calls) == (1, 1)
        info.assert_called_once_with(dialog, "Embedding rebuild complete", "Updated 2, failed 0, skipped 0.")
        warning.assert_not_called()
    dialog.close()


def test_memory_dialog_retranslates_detail_labels_and_rebuild_button(isolated_ui_paths):
    configure_i18n(language="ko", locales_dir=_BUNDLED_LOCALES)
    dialog = MemoryDialog(_DummyMemoryManager([]))
    dialog.show()
    try:
        for language, entities, reason, rebuild in (
            ("ko", "관련 항목", "중요한 이유", "임베딩 재생성"),
            ("en", "Entities", "Importance reason", "Rebuild embeddings"),
            ("ja", "エンティティ", "重要理由", "埋め込みを再生成"),
        ):
            if language != "ko":
                configure_i18n(language=language, locales_dir=_BUNDLED_LOCALES)
                dialog.retranslate_ui()
            assert {entities, reason} <= {label.text() for label in _visible_widgets(dialog, QLabel)}
            assert _visible_control(dialog, QPushButton, rebuild).isEnabled()
    finally:
        dialog.close()


@pytest.mark.parametrize("threshold, recent", [(8, 7), (0, 2)])
def test_memory_tuning_loads_without_writing_and_saves_zero_as_unlimited(threshold, recent):
    store = _DummySettings({"max_important_memories": 3, "max_similar_memories": 5,
                            "min_similarity": 0.42, "max_recent_memories": recent})
    bridge = SimpleNamespace(summarize_threshold=threshold, settings=store, user_profile=None)
    dialog = MemoryDialog(_DummyMemoryManager([]), bridge=bridge)
    assert not store.saved and store.config["max_recent_memories"] == recent
    assert dialog.recent_spinbox.value() == recent
    assert (dialog.threshold_spinbox.minimum(), dialog.threshold_spinbox.value()) == (0, threshold)
    dialog.threshold_spinbox.setValue(6)
    store.saved = False
    dialog.threshold_spinbox.setValue(0)
    assert bridge.summarize_threshold == store.config["summarize_threshold"] == 0
    assert store.saved
    dialog.close()


def test_settings_dialog_blocks_wheel_changes_for_spin_and_combo_inputs(make_settings_dialog):
    dialog = make_settings_dialog(
        memory_manager=_DummyMemoryManager([]),
        bridge=SimpleNamespace(ene_profile=_DummyEneProfile(), parent=lambda: None),
    )
    dialog._ensure_lazy_tab_loaded("memory")

    assert dialog.eventFilter(dialog.window_width_spin, QEvent(QEvent.Type.Wheel)) is True
    assert dialog.eventFilter(dialog.ui_language_combo, QEvent(QEvent.Type.Wheel)) is True
    assert dialog._embedded_memory_panel.eventFilter(
        dialog._embedded_memory_panel.threshold_spinbox,
        QEvent(QEvent.Type.Wheel),
    ) is True


def test_memory_dialog_preview_truncates_card_text_with_ellipsis_and_keeps_badges_readable():

    medium_summary = (
        "2026년 4월 8일 오전 10시경, 샘플 프로젝트 팀은 기억 시스템 개선 작업을 진행하면서 "
        "가상의 온보딩 시나리오와 프로젝트 흐름을 함께 정리했습니다."
    )
    long_summary = (
        medium_summary
        + " "
        "이후 샘플 앱의 응답 스타일과 상태 구조까지 하나의 문맥으로 연결해 기록했습니다."
        + " 이 과정에서 데모 전 루틴, 태그 구조, 기억 저장 우선순위까지 함께 재정리했습니다."
        + " 또한 장기 기억 검색 범위와 중요 기억 우선순위가 실제 대화 품질에 어떤 영향을 주는지도 비교했습니다."
        + " 마지막으로 프로젝트 별칭과 예시 장면의 의미를 다시 정리해 이후 대화에서 자연스럽게 회상할 수 있도록 구성했습니다."
    )
    dialog = MemoryDialog(_DummyMemoryManager([]))

    for summary, kind, truncated in ((medium_summary, "fact", False), (long_summary, "relationship, fact", True)):
        item = _sample_memory(summary=summary, memory_type=kind, timestamp="2026-04-08T01:59:00")
        card = dialog._create_memory_widget(item)
        card.setFixedWidth(320)
        card.show()
        QApplication.processEvents()
        text = card.summary_label.text()
        if truncated:
            assert text.endswith("...") and len(text) < len(summary)
        else:
            assert "..." not in text
        card.close()

    badge = dialog._memory_meta_pill("relationship", "TagPill", 68)
    assert badge.width() >= badge.fontMetrics().horizontalAdvance("relationship") + 24

    dialog.close()


def test_obsidian_panel_translates_connection_and_parse_errors_after_language_switch():
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES)
    panel = ObsidianPanelWindow(bridge=SimpleNamespace(), obs_settings=_DummySettings())
    assert panel.windowTitle() == "Obsidian"
    assert panel.subtitle_label.text() == "ドラッグで移動 / チェックしたファイルはコンテキストに含まれます"
    assert panel.refresh_button.text() == "更新"
    panel._render_tree({"ok": False, "error": "boom"})
    assert panel.tree.topLevelItem(0).text(0) == "接続に失敗しました: boom"

    panel._on_obs_tree_updated("{bad-json")
    assert panel.tree.topLevelItem(0).text(0).startswith("接続に失敗しました: ツリーの解析に失敗しました:")
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES)
    panel.retranslate_ui()
    assert panel.tree.topLevelItem(0).text(0).startswith("Connection failed: Tree parse failed:")
    panel.close()


@pytest.mark.parametrize("enabled", [True, False])
def test_tray_menu_tracks_language_and_current_action(enabled):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES)
    tray = TrayIcon(show_on_create=False, drag_bar_visible=enabled, mouse_tracking_enabled=enabled)
    menu = tray.tray_icon.contextMenu()
    assert {"Settings", "Calendar", "Quit"} <= {action.text() for action in menu.actions()}
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES)
    tray.retranslate_ui()
    assert tray.tray_icon.toolTip() == "ENE - AIデスクトップパートナー"
    settings_requested = QSignalSpy(tray.settings_requested)
    actions = {action.text(): action for action in menu.actions() if not action.isSeparator()}
    assert {"設定", "エネ情報", "カレンダー", "終了"} <= actions.keys()
    actions["設定"].trigger()
    assert len(settings_requested) == 1
    for current in (enabled, not enabled):
        labels = {action.text() for action in menu.actions()}
        assert ("ドラッグバーを隠す" if current else "ドラッグバーを表示") in labels
        assert ("マウストラッキングを無効化" if current else "マウストラッキングを有効化") in labels
        tray.update_drag_bar_menu_text(is_visible=not current)
        tray.update_mouse_tracking_menu_text(is_enabled=not current)


def test_app_runtime_language_change_retranslates_open_windows(runtime_app):
    calls = []
    dialog_calls = []
    overlay_calls = []
    proactive_calls = []
    bridge = SimpleNamespace(
        enable_tts=False,
        refresh_proactive_settings=lambda: proactive_calls.append("proactive"),
    )
    app = runtime_app
    app.settings = _DummySettings({"ui_language": "ko", "enable_tts": False, "tts_provider": "gpt_sovits_http"})
    app.overlay_window = SimpleNamespace(apply_new_settings=lambda settings: overlay_calls.append(settings), bridge=bridge)
    app.tray_icon = SimpleNamespace(retranslate_ui=lambda: calls.append("tray"))
    app.obsidian_panel_window = SimpleNamespace(retranslate_ui=lambda: calls.append("obsidian"))
    app._settings_dialog = SimpleNamespace(
        isVisible=lambda: True,
        _retranslate_ui=lambda: dialog_calls.append("dialog"),
    )
    app.global_ptt = None
    app.interrupt_tts_on_ptt = True
    app._refresh_memory_runtime_bindings = lambda: calls.append("memory")
    app._refresh_tts_runtime_bindings = lambda: calls.append("tts")

    app._on_settings_changed({"ui_language": "ja", "interrupt_tts_on_ptt": True})

    assert overlay_calls == [{"ui_language": "ja", "interrupt_tts_on_ptt": True}]
    assert proactive_calls == ["proactive"]
    assert calls == ["tray", "obsidian"]
    assert dialog_calls == ["dialog"]


class _ReleasedQtProperty:
    """Qt 객체가 사라졌을 때의 속성 읽기를 재현한다."""

    def __get__(self, instance, owner):
        raise RuntimeError("표본 Qt 객체가 이미 해제되었습니다.")


@pytest.mark.parametrize("legacy", [False, True], ids=["save-handler", "save-signal"])
def test_settings_dialog_open_drag_release_persists_overlay_position(runtime_app, monkeypatch, legacy):
    class DragBar(QObject):
        position_changed = pyqtSignal(int, int)
        drag_finished = pyqtSignal(int, int)

    # 창 생성은 대역으로 격리하고 실제 Qt 드래그 종료 신호를 연결한다.
    from src.ui.settings_dialog import SettingsDialog
    dialog = Mock(spec=SettingsDialog)
    create = Mock(return_value=dialog)
    monkeypatch.setattr("src.core.app.SettingsDialog", create)
    if legacy:
        dialog.set_save_handler = None
        monkeypatch.setattr(type(runtime_app), "_overlay_drag_persistence_connected", _ReleasedQtProperty(), raising=False)
    overlay = QWidget()
    overlay.setGeometry(10, 20, 400, 600)
    overlay.drag_bar = DragBar(overlay)
    overlay.bridge = SimpleNamespace()
    runtime_app.overlay_window = overlay
    runtime_app.settings = _DummySettings({"window_x": 10, "window_y": 20, "window_width": 400, "window_height": 600})
    runtime_app.settings.secret_config = {"service_token": "SYNTHETIC-SETTINGS-VALUE"}
    runtime_app.memory_manager = None

    runtime_app._show_settings_dialog()
    assert create.call_args.args[0]["service_token"] == "SYNTHETIC-SETTINGS-VALUE"
    if legacy:
        dialog.settings_changed.connect.assert_called_once_with(runtime_app._on_settings_changed)
    else:
        dialog.set_save_handler.assert_called_once_with(runtime_app._on_settings_changed)
    dialog.show.assert_called_once()
    overlay.drag_bar.drag_finished.emit(333, 444)
    assert (runtime_app.settings.get("window_x"), runtime_app.settings.get("window_y")) == (333, 444)
    assert runtime_app.settings.saved


@pytest.mark.parametrize("provider, model, original, changes, rebuild", [
    ("voyage", "voyage-2", {}, {"embedding_model": "voyage-3"}, True),
    ("voyage", "voyage-3", {"embedding_api_keys": {"voyage": "old-key"}},
     {"embedding_api_keys": {"voyage": "new-key"}}, False),
    ("openai_compatible", "local-embedding", {
        "embedding_api_keys": {"openai_compatible": "local-key"},
        "embedding_provider_configs": {"openai_compatible": {"api_url": "http://localhost:8000/v1"}},
    }, {"embedding_provider_configs": {"openai_compatible": {"api_url": "http://localhost:9000/v1"}}}, False),
], ids=["model", "api-key", "api-url"])
def test_embedding_change_refreshes_runtime_and_rebuilds_only_for_new_source(
    runtime_app, provider, model, original, changes, rebuild,
):
    app = runtime_app
    baseline = {"ui_language": "en", "embedding_provider": provider, "embedding_model": model, **original}
    app.settings = _DummySettings({**baseline, "enable_tts": False, "tts_provider": "gpt_sovits_http"})
    bridge = SimpleNamespace(refresh_proactive_settings=lambda: None)
    app.overlay_window = SimpleNamespace(apply_new_settings=lambda values: None, bridge=bridge)
    app.global_ptt = None
    app.interrupt_tts_on_ptt = True
    marker = Mock(return_value=1)
    app.memory_manager = SimpleNamespace(mark_unknown_embeddings_source=marker)
    app._refresh_memory_runtime_bindings = Mock()
    app._refresh_tts_runtime_bindings = Mock()
    app._show_embedding_rebuild_prompt = Mock()

    app._on_settings_changed({**baseline, **changes, "interrupt_tts_on_ptt": True})
    app._refresh_memory_runtime_bindings.assert_called_once_with()
    app._refresh_tts_runtime_bindings.assert_not_called()
    if rebuild:
        marker.assert_called_once_with(provider, model)
        app._show_embedding_rebuild_prompt.assert_called_once_with(provider, changes["embedding_model"])
    else:
        marker.assert_not_called()
        app._show_embedding_rebuild_prompt.assert_not_called()


def test_embedding_rebuild_prompt_defaults_to_no_and_shows_count(runtime_app, monkeypatch):
    configure_i18n(language="en", locales_dir=_BUNDLED_LOCALES)
    stats = {"total": 5, "important": 0, "with_embedding": 3}
    runtime_app.memory_manager = SimpleNamespace(get_stats=lambda: stats)
    runtime_app.knowledge_map_manager = _DummyKnowledgeMapManager([_atlas_topic(_clue(embedding=[0.2]))])
    runtime_app.overlay_window = None
    question = Mock(return_value=QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "question", question)

    runtime_app._show_embedding_rebuild_prompt("voyage", "voyage-3")
    question.assert_called_once()
    _, title, text, _, default = question.call_args.args
    assert (title, text, default) == (
        "Embeddings need rebuilding",
        "Embedding settings changed to voyage/voyage-3. Rebuild 4 saved memory and topic memory "
        "embeddings with the new settings now? This may call the embedding API.",
        QMessageBox.StandardButton.No,
    )


def test_show_memory_dialog_warns_with_translated_text(runtime_app, monkeypatch):
    configure_i18n(language="ja", locales_dir=_BUNDLED_LOCALES)
    warning = Mock()
    monkeypatch.setattr(QMessageBox, "warning", warning)
    runtime_app.memory_manager = None
    runtime_app._show_memory_dialog()
    warning.assert_called_once_with(None, "メモリを利用できません", "メモリマネージャーが初期化されていません。")


@pytest.mark.parametrize("state", ["ready", "missing", "released"])
def test_show_memory_dialog_passes_managers_or_none(runtime_app, monkeypatch, state):
    bridge = SimpleNamespace() if state == "ready" else None
    knowledge = object() if state == "ready" else None
    if state == "ready":
        runtime_app.overlay_window = SimpleNamespace(bridge=bridge)
        runtime_app.knowledge_map_manager = knowledge
    elif state == "released":
        for name in ("overlay_window", "knowledge_map_manager"):
            monkeypatch.setattr(type(runtime_app), name, _ReleasedQtProperty(), raising=False)
    runtime_app.memory_manager = object()
    create = Mock()
    monkeypatch.setattr("src.ui.memory_dialog.MemoryDialog", create)
    runtime_app._show_memory_dialog()
    create.assert_called_once_with(runtime_app.memory_manager, bridge, knowledge_map_manager=knowledge)
    create.return_value.exec.assert_called_once_with()


@pytest.mark.parametrize("has_bridge", [False, True])
def test_settings_memory_section_forwards_managers_and_registers_tab_titles(make_settings_dialog, monkeypatch, has_bridge):
    from src.ui.settings_tabs import memory_tab, topic_memory_tab

    def create_topic_panel(manager, parent, *, translate):
        panel = TopicMemoryMindmapPanel(manager, parent, translate=translate)
        monkeypatch.setattr(panel, "apply_theme", Mock(wraps=panel.apply_theme))
        return panel

    memory = _DummyMemoryManager([])
    knowledge = _DummyKnowledgeMapManager([]) if has_bridge else None
    bridge = SimpleNamespace(knowledge_map_manager=knowledge, parent=lambda: None) if has_bridge else None
    create = Mock(wraps=MemoryDialog)
    monkeypatch.setattr(memory_tab, "MemoryDialog", create)
    monkeypatch.setattr(topic_memory_tab, "TopicMemoryMindmapPanel", create_topic_panel)
    dialog = make_settings_dialog(memory_manager=memory, bridge=bridge, **_PANEL_THEME)
    dialog.focus_section("memory")
    tabs = dialog.findChild(QTabWidget, "memoryManagementTabs")
    create.assert_called_once_with(memory, bridge, dialog, embedded=True,
                                   knowledge_map_manager=knowledge, include_topic_memory_tab=False)
    topic_panel = dialog._embedded_topic_memory_panel
    assert topic_panel.manager is knowledge
    topic_panel.apply_theme.assert_called_once_with(dialog._theme_values)
    assert {key: dialog._embedded_topic_memory_panel._theme_values[key] for key in _PANEL_THEME} == _PANEL_THEME
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["장기 기억", "주제 기억", "사용자/ENE 기억", "함께한 시간"]
    assert tabs.tabBar().tabData(tabs.currentIndex()) == "together"
    translations = {
        "settings.memory.tabs.long_term": "Long-Term Memory", "settings.memory.tabs.topic": "Topic Memory",
        "settings.memory.tabs.profile_memory": "Profile Memory", "settings.memory.tabs.together": "Together",
    }
    for setter, key, _ in dialog._ui_text_bindings:
        if key in translations:
            setter(translations[key])
    assert [tabs.tabText(i) for i in range(tabs.count())] == list(translations.values())
    _select_data(dialog.ui_language_combo, "ja")
    assert topic_panel.refresh_btn.text() == "マップを更新"


def test_profile_memory_tab_contains_organize_button_and_embedded_panels(monkeypatch):
    from src.ui.settings_tabs import ene_profile_tab, user_profile_tab
    from src.ui.settings_tabs.profile_memory_tab import build_profile_memory_tab

    monkeypatch.setattr(user_profile_tab, "build_user_profile_tab", lambda _dialog, embedded=False: QLabel("user"))
    monkeypatch.setattr(ene_profile_tab, "build_ene_profile_tab", lambda _dialog, embedded=False: QLabel("ene"))

    dialog = QWidget()
    dialog._register_text_binding = lambda setter, _key, fallback: setter(fallback)
    dialog._bind_widget_text = lambda widget, _key, fallback: widget.setText(fallback)
    dialog._translated_text = lambda _key, fallback: fallback
    dialog._translated_text_format = lambda _key, fallback, **kwargs: fallback.format(**kwargs)
    dialog._bridge = SimpleNamespace(llm_client=object())

    widget = build_profile_memory_tab(dialog)

    button = widget.findChild(QPushButton, "profileMemoryOrganizeButton")
    assert button is not None
    assert button.text() == "기억 정리 제안 만들기"
    labels = [label.text() for label in widget.findChildren(QLabel)]
    assert "user" in labels
    assert "ene" in labels


def test_profile_memory_review_dialog_shows_proposed_contents():
    from src.ui.settings_tabs.profile_memory_tab import ProfileMemoryReviewDialog

    parent = QWidget()
    parent._translated_text = lambda _key, fallback: fallback
    proposal = {
        "user_profile": {
            "basic_info": {"display_name": "테스트 사용자"},
            "preferences": {"likes": ["짧은 회의"], "dislikes": []},
            "facts": [{"content": "사용자는 짧은 상태 공유를 선호한다.", "category": "preference"}],
        },
        "ene_profile": {
            "core_profile": {
                "identity": ["에네는 작업을 차분히 정리한다."],
                "speaking_style": [],
                "relationship_tone": [],
            },
            "facts": [{"content": "에네는 적용 전 검토 단계를 유지한다.", "category": "habit"}],
        },
    }

    dialog = ProfileMemoryReviewDialog(parent, proposal)
    user_panel = dialog.findChild(QFrame, "profileMemoryReviewUserPanel")
    ene_panel = dialog.findChild(QFrame, "profileMemoryReviewEnePanel")
    header = dialog.findChild(QWidget, "profileMemoryReviewHeader")
    preview = dialog.findChild(QPlainTextEdit, "profileMemoryReviewText")
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    frame_names = [frame.objectName() for frame in dialog.findChildren(QFrame)]

    assert user_panel is not None
    assert ene_panel is not None
    assert header is not None
    assert header.cursor().shape() == Qt.CursorShape.ArrowCursor
    assert preview is None
    assert dialog.windowTitle() == ""
    assert dialog.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert dialog.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert "profileMemoryReviewSurface" in [widget.objectName() for widget in dialog.findChildren(QWidget)]
    assert "FooterCard" not in frame_names
    assert "사용자 정보" in labels
    assert "에네 정보" in labels
    assert any("테스트 사용자" in text for text in labels)
    assert any("사용자는 짧은 상태 공유를 선호한다." in text for text in labels)
    assert any("에네는 적용 전 검토 단계를 유지한다." in text for text in labels)
    dialog.close()


def test_profile_memory_review_dialog_drags_from_top_region():
    from src.ui.settings_tabs.profile_memory_tab import ProfileMemoryReviewDialog

    def mouse_event(kind, local, global_pos):
        event = QMouseEvent(kind, QPointF(*local), QPointF(*global_pos), Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        event.ignore()
        return event

    parent = QWidget()
    parent._translated_text = lambda _key, fallback: fallback
    dialog = ProfileMemoryReviewDialog(
        parent,
        {
            "user_profile": {"basic_info": {}, "preferences": {"likes": [], "dislikes": []}, "facts": []},
            "ene_profile": {"core_profile": {"identity": [], "speaking_style": [], "relationship_tone": []}, "facts": []},
        },
    )
    dialog._drag_region_height = lambda: 120
    dialog.move(100, 100)

    press = mouse_event(QEvent.Type.MouseButtonPress, (20, 20), (200, 200))
    dialog.mousePressEvent(press)
    move = mouse_event(QEvent.Type.MouseMove, (40, 40), (230, 245))
    dialog.mouseMoveEvent(move)
    dialog.mouseReleaseEvent(mouse_event(QEvent.Type.MouseButtonRelease, (40, 40), (230, 245)))

    assert press.isAccepted()
    assert move.isAccepted()
    assert dialog.pos() == QPoint(130, 145)
    assert dialog._drag_start_global_pos is None
    dialog.close()


def test_settings_memory_sidebar_routes_to_embedded_tabs_and_updates_theme(make_settings_dialog, monkeypatch):
    bridge = SimpleNamespace(ene_profile=_DummyEneProfile(), parent=lambda: None)
    dialog = make_settings_dialog(memory_manager=_DummyMemoryManager([]), bridge=bridge)
    assert "memory" in dialog._lazy_tab_builders
    assert {"topic_memory", "profile", "ene_profile"}.isdisjoint(dialog._lazy_tab_builders)
    memory_index = next(i for i, name in dialog._lazy_tab_index_to_id.items() if name == "memory")
    for section, index in (("ene_profile", 2), ("profile", 2), ("topic_memory", 1)):
        dialog.focus_section(section)
        assert dialog.content_stack.currentIndex() == memory_index
        assert dialog.findChild(QTabWidget, "memoryManagementTabs").currentIndex() == index

    panel = dialog._embedded_topic_memory_panel
    apply_theme = Mock(wraps=panel.apply_theme)
    monkeypatch.setattr(panel, "apply_theme", apply_theme)
    dialog._theme_values.update(_PANEL_THEME)
    dialog._apply_stylesheet()
    apply_theme.assert_called_once_with(dialog._theme_values)
    assert panel.view._theme["canvas"] == _PANEL_THEME["settings_input_bg_color"]


def test_show_ene_profile_dialog_routes_to_settings_tab(runtime_app):
    runtime_app._show_settings_dialog = Mock()
    runtime_app._show_ene_profile_dialog()
    runtime_app._show_settings_dialog.assert_called_once_with("ene_profile")


class _OfflineWebView(QWidget):
    """웹뷰 경계에서 전달받은 JS를 Qt 엔진에서 실행하고 공개 콜백의 인수를 기록한다."""

    loadStarted = pyqtSignal()
    loadFinished = pyqtSignal(bool)
    renderProcessTerminated = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.engine = QJSEngine(self)
        self.errors = []
        self.web_page = SimpleNamespace(
            setBackgroundColor=lambda color: None,
            setWebChannel=lambda channel: None,
            runJavaScript=self.run_script,
        )
        self.run_script("""
            var window = this, document = {body: {style: {}}, documentElement: {style: {}}};
            var received = {};
            for (const name of [
                'applyENEUiStrings', 'applyENEModelSettings', 'setMouseTrackingEnabled',
                'setMessageSplitConfig', 'setSyntheticGestureScale', 'setExpressiveMotionConfig',
                'setIdleSyntheticGestureConfig', 'setGoalButtonEnabled', 'setMoodToggleButtonEnabled',
                'setProactiveConversationButtonEnabled', 'setRerollButtonEnabled', 'setRecentEditButtonEnabled',
                'setManualSummaryButtonEnabled', 'setObsidianNoteButtonEnabled', 'setTokenUsageBubbleEnabled'
            ]) window[name] = (...args) => { received[name] = args; };
            window.eneResponseMotion = {configure: value => { received.motion = [value]; }};
        """)

    def run_script(self, source):
        value = self.engine.evaluate(source)
        if value.isError():
            self.errors.append(value.toString())
        return value

    def arguments(self, name):
        assert not self.errors, self.errors
        value = self.run_script(f"JSON.stringify(received[{json.dumps(name)}])")
        assert value.isString(), f"웹뷰가 {name} 콜백을 받지 못했습니다."
        return json.loads(value.toString())

    def page(self):
        return self.web_page

    def settings(self):
        return SimpleNamespace(setAttribute=lambda attribute, enabled: None)

    def setUrl(self, url):
        assert url.isLocalFile()

    def setZoomFactor(self, factor):
        pass


@pytest.fixture
def offline_overlay(tmp_path, isolated_ui_paths, monkeypatch):
    from src.core import overlay_window
    from src.core.settings import Settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(overlay_window, "QWebEngineView", _OfflineWebView)
    settings = Settings()
    settings.update({"ui_language": "ko", "mouse_tracking_enabled": False, "enable_away_nudge": False})
    configure_i18n(language="ko", locales_dir=_BUNDLED_LOCALES)
    overlay = overlay_window.OverlayWindow(settings)
    view = overlay.findChild(_OfflineWebView)
    view.loadFinished.emit(True)
    try:
        yield overlay, view
    finally:
        overlay.close()
        overlay.deleteLater()


def test_overlay_previews_translated_chat_strings_and_restores_saved_language(offline_overlay):
    overlay, view = offline_overlay
    assert view.arguments("applyENEUiStrings")[0]["resolvedLanguage"] == "ko"
    overlay.preview_settings({"ui_language": "ja"})
    strings, = view.arguments("applyENEUiStrings")
    assert strings["resolvedLanguage"] == "ja"
    assert strings["input"]["placeholder"] == "メッセージを入力してください..."
    assert (strings["send"], strings["loading"], strings["loadingSearching"]) == ("送信", "考え中...", "検索中...")
    assert {name: strings["actions"][name]["label"] for name in ("promises", "proactive", "goals", "live2dParameters")} == {
        "promises": "予定", "proactive": "先回り", "goals": "目標", "live2dParameters": "Live2D",
    }
    assert strings["proactivePanel"]["title"] == "先回り"
    assert strings["proactivePanel"]["remove"] == "先回り会話を削除"
    live2d = strings["live2dParameters"]
    assert [live2d[key] for key in ("title", "close", "search", "favorites")] == [
        "Live2Dパラメータ", "Live2Dパラメータパネルを閉じる", "パラメータを検索", "お気に入り",
    ]
    assert all(term in live2d["warning"] for term in ("表情", "リップシンク", "競合"))
    assert live2d["empty"] == "表示するパラメータはありません。"
    assert live2d["toastSaveSuccess"] == "Live2Dパラメータを保存しました。"
    assert [strings["goalPanel"][key] for key in ("label", "title", "shortTerm")] == ["目標", "エネの目標", "短期"]
    assert strings["promiseNotice"]["saved"] == "会話の約束を保存しました。"
    assert strings["promisePanel"]["empty"] == "予定された会話の約束はありません。"
    assert strings["mood"]["states"]["sensitive"] == "敏感"
    assert strings["mood"]["states"]["tense"] == "警戒気味"
    assert strings["mood"]["temporaryStates"]["drained"] == "ぐったり"
    assert "lonely" not in strings["mood"]["states"]

    overlay.restore_settings()
    restored, = view.arguments("applyENEUiStrings")
    assert restored["resolvedLanguage"] == "ko" and restored["send"] == "전송"


@pytest.mark.parametrize("language, favorites", [("ko", "즐겨찾기"), ("en", "Favorites"), ("ja", "お気に入り")])
def test_bundled_controls_have_localized_mood_motion_and_avatar_labels(language, favorites):
    locale = json.loads((_BUNDLED_LOCALES / f"{language}.json").read_text(encoding="utf-8-sig"))
    assert locale["chat.live2dParameters.favorites"] == favorites
    settings = locale["settings"]
    mood = settings["behavior"]["display"]
    model = settings["model"]
    for group, keys in (
        (mood, ("mood_system",)),
        (mood["mood_profile"], ("label", "calm", "balanced", "expressive")),
        (settings["behavior"]["idle"], ("expressive_pose_transitions_enable",)),
        (model["avatar_mode"], ("title", "live2d", "image")),
        (model["image"]["path"], ("title", "hint")),
        (model["image"]["path"]["dialog"], ("title",)),
        (model["image"]["emotions"], ("title",)),
        (model["image"]["placement"], ("title",)),
    ):
        for key in keys:
            assert isinstance(group[key], str) and group[key].strip(), (language, key)


def test_overlay_previews_voice_motion_and_chat_display_settings(offline_overlay):
    overlay, view = offline_overlay
    model = "samples/blue/avatar.model3.json"
    overlay.preview_settings({
        "model_json_path": model, "response_motion_mode": "accent", "synthetic_gesture_scale": 1.7,
        "response_gesture_repeat_limits": {model: 2}, "emotion_motion_overlap_percentages": {model: 60},
        "emotion_motion_overrides": {model: {"__proto__": "shy", "soft_smile": "none"}},
        "enable_expressive_motion": True, "expressive_motion_strength": 1.4, "expressive_motion_speed": 0.8,
        "expressive_motion_speech_boost": 0.0, "enable_expressive_pose_transitions": True,
        "enable_idle_synthetic_gestures": True, "idle_synthetic_gesture_frequency": "high",
        "message_split_enabled": True,
    })
    assert view.arguments("setMessageSplitConfig") == [{"enabled": True}]
    assert view.arguments("setSyntheticGestureScale") == [1.7]
    assert view.arguments("setExpressiveMotionConfig") == [True, 1.4, 0.8, 0.0, True]
    assert view.arguments("setIdleSyntheticGestureConfig") == [True, "high"]
    motion, = view.arguments("motion")
    assert (motion["mode"], motion["repeatLimit"], motion["overlapPercent"]) == ("accent", 2, 60)
    assert motion["emotionOverrides"] == {"__proto__": "shy", "soft_smile": "none"}


def test_overlay_action_buttons_follow_visible_and_enabled_preferences(offline_overlay):
    overlay, view = offline_overlay
    for feature, show, analysis in [(True, True, False), (True, False, True), (False, True, True)]:
        overlay.preview_settings({
            "enable_ene_goals": feature, "show_ene_goal_button": show,
            "enable_proactive_conversation": feature, "enable_mood_system": feature,
            "show_mood_toggle_button": show, "enable_response_analysis": analysis,
        })
        assert view.arguments("setGoalButtonEnabled") == [feature and show]
        assert view.arguments("setProactiveConversationButtonEnabled") == [feature]
        assert view.arguments("setMoodToggleButtonEnabled") == [feature and show]

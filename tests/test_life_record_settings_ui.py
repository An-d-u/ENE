from pathlib import Path
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QEvent, QRect, Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from src.ai import prompt_config
from src.core.i18n import configure_i18n


QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
_QAPP = None


def _get_qapp():
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


@pytest.fixture
def prompt_paths(tmp_path, monkeypatch, qt_application):
    runtime, defaults = (tmp_path / name for name in ("prompts", "defaults"))
    for directory, prefix in ((runtime, ""), (defaults, "DEFAULT_")):
        directory.mkdir()
        monkeypatch.setattr(prompt_config, prefix + "PROMPT_CONFIG_DIR", directory)
        for key, filename, body in (
            ("BASE_SYSTEM_PROMPT", "base_system_prompt.md", "기본 시스템 지침"),
            ("SUB_PROMPT_BODY", "sub_prompt_body.md", "보조 지침"),
            ("EMOTION_GUIDES", "emotion_guides.md", "### [감정 사용 가이드]\\n- normal: 기본 상태"),
            ("LIFE_WORLD_PROMPT", "life_world.md", "# 조용한 해안 마을\\n\\n등대와 작은 서점이 있다."),
        ):
            path = directory / filename
            path.write_text(body, encoding="utf-8")
            monkeypatch.setattr(prompt_config, f"{prefix}{key}_PATH", path)
    yield runtime, defaults
    # 테스트에는 상시 Qt 이벤트 루프가 없다. 이미 닫아 둔 창의 삭제 이벤트를 처리한다.
    qt_application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _dialog(prompt_paths, monkeypatch, settings=None):
    _get_qapp()
    configure_i18n(
        language="ko",
        locales_dir=Path(__file__).resolve().parents[1] / "src" / "locales",
        system_locale="ko_KR",
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    from src.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(
        {
            "ui_language": "ko",
            "llm_provider": "gemini",
            "tts_provider": "gpt_sovits_http",
            "enable_tts": False,
            **(settings or {}),
        }
    )
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    return dialog


def test_life_record_behavior_defaults_and_roundtrip(prompt_paths, monkeypatch):
    dialog = _dialog(prompt_paths, monkeypatch)
    assert dialog.enable_life_records_check.accessibleName()
    assert dialog.life_record_min_inactive_minutes_spin.accessibleName()
    assert dialog._life_record_min_inactive_label.buddy() is dialog.life_record_min_inactive_minutes_spin
    assert dialog.enable_life_records_check.isChecked() is False
    assert dialog._life_record_min_inactive_label.isEnabled() is False
    assert dialog.life_record_min_inactive_minutes_spin.isEnabled() is False
    assert dialog.life_record_min_inactive_minutes_spin.minimum() == 1
    assert dialog.life_record_min_inactive_minutes_spin.value() == 60

    dialog.enable_life_records_check.setChecked(True)
    assert dialog._life_record_min_inactive_label.isEnabled() is True
    assert dialog.life_record_min_inactive_minutes_spin.isEnabled() is True
    dialog.life_record_min_inactive_minutes_spin.setValue(95)
    values = dialog._get_current_values()
    dialog.close()

    reopened = _dialog(prompt_paths, monkeypatch, values)
    assert reopened.enable_life_records_check.isChecked() is True
    assert reopened.life_record_min_inactive_minutes_spin.isEnabled() is True
    assert reopened.life_record_min_inactive_minutes_spin.value() == 95
    reopened.close()


def test_life_world_navigation_default_reload_and_explicit_empty_save(prompt_paths, monkeypatch):
    runtime, defaults = (directory / "life_world.md" for directory in prompt_paths)
    runtime.write_text("사용자 작성 환경", encoding="utf-8")
    defaults.write_text("기본 제공 환경", encoding="utf-8")
    dialog = _dialog(prompt_paths, monkeypatch)
    dialog.show()
    dialog.focus_section("life_world")
    _get_qapp().processEvents()

    tab = dialog.content_stack.currentIndex()
    assert dialog._lazy_tab_index_to_id[tab] == "prompt" and "prompt" in dialog._lazy_tab_loaded
    editor = dialog.life_world_editor
    assert editor.hasFocus() and dialog._prompt_scroll.widgetResizable()
    assert editor.accessibleName() and dialog._life_world_label.buddy() is editor
    assert dialog._life_world_path_label.text() == str(runtime)
    assert dialog._life_world_group.property("fullWidth") is True
    assert dialog._life_world_token_label.text()

    editor.clear()
    dialog._load_default_life_world_prompt()
    assert editor.toPlainText() == "기본 제공 환경"
    assert runtime.read_text(encoding="utf-8") == "사용자 작성 환경"

    editor.setPlainText("현재 편집 중인 환경")
    defaults.unlink()
    dialog._load_default_life_world_prompt()
    assert editor.toPlainText() == "현재 편집 중인 환경"
    assert dialog._prompt_status_label.text() == "생활 환경 기본값을 불러오지 못했습니다."

    editor.clear()
    dialog._save_prompt_configuration()
    assert runtime.read_bytes() == b""
    assert dialog._life_world_warning_label.isVisibleTo(dialog._life_world_group)
    assert dialog._life_world_warning_label.text()
    dialog.close()


@pytest.mark.parametrize(("language", "load_title", "load_body", "save_title", "save_status", "save_body"), [
    ("ko", "프롬프트 불러오기 실패", "프롬프트를 불러오지 못했습니다. 파일을 확인한 뒤 다시 시도하세요.",
     "다시 불러오기 필요", "프롬프트를 다시 불러온 뒤 저장하세요.",
     "일부 프롬프트를 불러오지 못해 저장을 중단했습니다. 프롬프트를 다시 불러온 뒤 저장하세요."),
    ("en", "Prompt loading failed", "Could not load the prompts. Review the prompt files and try again.",
     "Reload required", "Reload the prompts before saving.",
     "Saving was stopped because some prompts could not be loaded. Reload the prompts before saving."),
    ("ja", "プロンプトの読み込みに失敗しました", "プロンプトを読み込めませんでした。ファイルを確認してから、もう一度お試しください。",
     "再読み込みが必要です", "プロンプトを再読み込みしてから保存してください。",
     "一部のプロンプトを読み込めなかったため、保存を中止しました。プロンプトを再読み込みしてから保存してください。"),
])
def test_failed_load_preserves_draft_blocks_save_and_keeps_private_errors_local(
    prompt_paths, monkeypatch, capsys, language, load_title, load_body, save_title, save_status, save_body
):
    runtime, _ = prompt_paths
    saved = _snapshot(runtime)
    dialog = _dialog(prompt_paths, monkeypatch, {"ui_language": language})
    dialog.focus_section("prompt")
    editors = (dialog.base_prompt_editor, dialog.sub_prompt_editor, dialog.life_world_editor)
    draft = ("draft base prompt", "draft sub prompt", "stale life world")
    for editor, text in zip(editors, draft):
        editor.setPlainText(text)
    emotions = [dict(item) for item in dialog._emotion_items]
    private = r"C:\\synthetic\\PrivateNotes\\life_world.md::PRIVATE_LOAD_DETAIL"
    monkeypatch.setattr(prompt_config, "load_life_world_prompt", Mock(side_effect=OSError(private)))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, body: warnings.append((title, body)))
    capsys.readouterr()
    dialog._load_prompt_configuration()
    assert tuple(editor.toPlainText() for editor in editors) == draft
    assert dialog._emotion_items == emotions and dialog._prompt_bundle_snapshot_valid is False
    assert dialog._prompt_status_label.text() == load_body and warnings == [(load_title, load_body)]
    dialog._save_prompt_configuration()
    assert dialog._prompt_status_label.text() == save_status
    assert warnings == [(load_title, load_body), (save_title, save_body)] and _snapshot(runtime) == saved
    output = repr((warnings, dialog._prompt_status_label.text(), capsys.readouterr()))
    assert all(secret not in output for secret in (private, "PRIVATE_LOAD_DETAIL", "prompt_bundle_load_required"))
    dialog.close()


def test_settings_geometry_clamps_to_1024_by_768_available_screen(prompt_paths, monkeypatch):
    from src.ui.settings_dialog import SettingsDialog

    monkeypatch.setattr(SettingsDialog, "_available_screen_geometry", lambda self: QRect(0, 0, 1024, 768))
    dialog = _dialog(prompt_paths, monkeypatch)

    assert dialog.minimumWidth() <= 1024
    assert dialog.minimumHeight() <= 768
    assert dialog.width() <= 1024
    assert dialog.height() <= 768
    assert QRect(0, 0, 1024, 768).contains(dialog.frameGeometry())
    dialog.close()


@pytest.mark.parametrize("available", [QRect(0, 0, 1024, 768), QRect(0, 0, 1280, 720)])
@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_prompt_token_hints_are_fully_laid_out_in_every_language(
    prompt_paths, monkeypatch, available, language
):
    from src.ui.settings_dialog import SettingsDialog

    monkeypatch.setattr(SettingsDialog, "_available_screen_geometry", lambda self: available)
    dialog = _dialog(prompt_paths, monkeypatch, {"ui_language": language})
    dialog.show()
    dialog.focus_section("prompt")
    dialog._prompt_path_label.setText("C:/" + ("very-long-runtime-folder/" * 20) + "base.md")
    dialog._sub_prompt_path_label.setText("C:/" + ("long-folder/" * 20) + "sub.md")
    dialog._life_world_path_label.setText("C:/" + ("world-folder/" * 20) + "life.md")
    dialog.base_prompt_editor.setPlainText("중립적인 시스템 설명 " * 80)
    dialog.sub_prompt_editor.setPlainText("중립적인 보조 설명 " * 80)
    dialog.life_world_editor.setPlainText("작은 공원과 우체국이 있는 가상 마을 " * 80)
    dialog._refresh_prompt_token_counts()
    _get_qapp().processEvents()

    for label in (
        dialog._base_prompt_token_label,
        dialog._sub_prompt_token_label,
        dialog._life_world_token_label,
    ):
        assert label.wordWrap() is True
        assert label.width() > 0
        assert label.height() >= label.heightForWidth(label.width())
        assert label.text().strip()
    assert dialog._prompt_scroll.horizontalScrollBar().maximum() == 0
    assert dialog._prompt_content.width() <= dialog._prompt_scroll.viewport().width()
    assert dialog.life_world_editor.viewport().width() > 0
    item_index = dialog._prompt_grid.indexOf(dialog._life_world_group)
    _row, column, _row_span, column_span = dialog._prompt_grid.getItemPosition(item_index)
    assert (column, column_span) == (0, 2)
    dialog.close()


def _snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


def _fail_on_call(fn, position, reason):
    calls = 0

    def write(*args):
        nonlocal calls
        calls += 1
        if calls == position:
            raise OSError(reason)
        return fn(*args)

    return write


def _save_bundle():
    prompt_config.save_prompt_bundle({
        "base_system_prompt": "새 시스템 지침", "sub_prompt_body": "새 보조 지침",
        "emotions": ["normal"], "emotion_guides": {"normal": "기본 상태"},
    }, "새 생활 환경")


def _visible_store(monkeypatch, visible):
    monkeypatch.setattr(prompt_config, "_should_sync_store_python_prompt_dirs", lambda: True)
    monkeypatch.setattr(prompt_config, "_get_visible_prompt_config_dir", lambda: visible)


@pytest.mark.parametrize("failure", [1, 2, 3, 4, "visible"], ids=str)
def test_prompt_save_rolls_back_on_each_replace_or_visible_store_failure(prompt_paths, monkeypatch, failure):
    runtime, _ = prompt_paths
    before = _snapshot(runtime)
    visible = runtime.parent / "visible"
    if failure == "visible":
        visible.mkdir()
        for name, data in before.items():
            (visible / name).write_bytes(data)
        _visible_store(monkeypatch, visible)
        monkeypatch.setattr(prompt_config, "_read_prompt_file_via_powershell",
                            lambda path: path.read_bytes() if path.exists() else None)
        monkeypatch.setattr(prompt_config, "_delete_prompt_file_via_powershell", lambda path: path.unlink(missing_ok=True))
        reason = "synthetic_visible_life_failure"
        monkeypatch.setattr(prompt_config, "_write_prompt_file_via_powershell", _fail_on_call(Path.write_bytes, 4, reason))
    else:
        reason = "synthetic_write_failure"
        replace = prompt_config._replace_prompt_bundle_file
        monkeypatch.setattr(prompt_config, "_replace_prompt_bundle_file", _fail_on_call(replace, failure, reason))
    dialog = _dialog(prompt_paths, monkeypatch)
    dialog.focus_section("prompt")
    dialog.base_prompt_editor.setPlainText("새 시스템 지침")
    dialog.sub_prompt_editor.setPlainText("새 보조 지침")
    dialog.life_world_editor.setPlainText("새 생활 환경")
    dialog._save_prompt_configuration()
    assert _snapshot(runtime) == before
    if failure == "visible":
        assert _snapshot(visible) == before
    assert dialog._prompt_status_label.text().startswith("저장 실패:")
    assert reason not in dialog._prompt_status_label.text()
    dialog.close()


def test_prompt_bundle_staging_failure_leaves_no_partial_files_or_temps(prompt_paths, monkeypatch):
    runtime, _ = prompt_paths
    before = _snapshot(runtime)
    stage = prompt_config._stage_prompt_bundle_file
    monkeypatch.setattr(prompt_config, "_stage_prompt_bundle_file", _fail_on_call(stage, 3, "synthetic_stage_failure"))
    with pytest.raises(RuntimeError, match="prompt_bundle_save_failed"):
        _save_bundle()
    assert _snapshot(runtime) == before
    assert not list(runtime.glob(".*.tmp"))


def test_store_visible_snapshot_failure_uses_fixed_error_without_raw_chain(prompt_paths, monkeypatch, capsys):
    runtime, _ = prompt_paths
    before = _snapshot(runtime)
    _visible_store(monkeypatch, runtime.parent / "visible")
    monkeypatch.setattr(prompt_config, "_read_prompt_file_via_powershell",
                        Mock(side_effect=OSError("RAW_SNAPSHOT_SENTINEL")))
    with pytest.raises(RuntimeError) as raised:
        _save_bundle()
    assert str(raised.value) == "prompt_bundle_visible_snapshot_failed"
    assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert "RAW_SNAPSHOT_SENTINEL" not in repr((raised.value, capsys.readouterr()))
    assert _snapshot(runtime) == before


def test_life_record_locale_keys_are_nonempty_in_all_languages():
    from src.core.i18n import I18n

    locale_dir = Path(__file__).resolve().parents[1] / "src" / "locales"
    required = {
        "settings.behavior.life_records.title",
        "settings.behavior.life_records.enable",
        "settings.behavior.life_records.min_inactive.label",
        "settings.behavior.life_records.min_inactive.suffix",
        "settings.behavior.life_records.hint",
        "settings.prompt.life_world.title",
        "settings.prompt.life_world.label",
        "settings.prompt.life_world.default",
        "settings.prompt.life_world.empty_warning",
        "settings.prompt.life_world.accessible_name",
    }
    for language in ("ko", "en", "ja"):
        i18n = I18n(language=language, locales_dir=locale_dir)
        assert all(i18n.t(key) != key and i18n.t(key).strip() for key in required)

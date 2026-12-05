import asyncio
import builtins
import json
from pathlib import Path
import sys

import pytest
from PyQt6.QtCore import QCoreApplication

from src.ai.chat_commands import parse_diary_command, parse_note_command, parse_obs_command
from src.ai.diary_service import DiaryService
from src.ai.prompt import get_system_prompt
from src.core.bridge import WebBridge


def _ensure_qt_app():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def _contains_any_section(text: str, *section_titles: str) -> bool:
    return any(f"### [{title}]" in text for title in section_titles)


def test_prompt_includes_sub_prompt_by_default():
    prompt_with_sub = get_system_prompt()
    prompt_without_sub = get_system_prompt(include_sub_prompt=False)

    assert _contains_any_section(prompt_with_sub, "감정 표현 규칙", "Emotion Expression Rules")
    assert _contains_any_section(prompt_with_sub, "응답 스타일 규칙", "Response Style Rules")
    assert not _contains_any_section(prompt_without_sub, "감정 표현 규칙", "Emotion Expression Rules")
    assert not _contains_any_section(prompt_without_sub, "응답 스타일 규칙", "Response Style Rules")


def test_prompt_falls_back_when_sub_prompt_is_missing(monkeypatch):
    original_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name.endswith("sub_prompt"):
            raise ModuleNotFoundError("sub_prompt not found")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.delitem(sys.modules, "src.ai.sub_prompt", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    prompt = get_system_prompt(include_sub_prompt=True)
    assert not _contains_any_section(prompt, "감정 표현 규칙", "Emotion Expression Rules")
    assert not _contains_any_section(prompt, "응답 스타일 규칙", "Response Style Rules")


def test_diary_command_parse():
    is_diary, body = parse_diary_command("/diary 오늘 있었던 일을 일기로 써줘")
    assert is_diary is True
    assert body == "오늘 있었던 일을 일기로 써줘"

    is_diary2, body2 = parse_diary_command("/diary   ")
    assert is_diary2 is True
    assert body2 == ""

    is_diary3, body3 = parse_diary_command("일반 메시지")
    assert is_diary3 is False
    assert body3 == ""


def test_obs_command_parse():
    is_obs, body = parse_obs_command("/obs ENE/Projects/AI.md에 회의 요약 추가")
    assert is_obs is True
    assert body == "ENE/Projects/AI.md에 회의 요약 추가"

    is_obs2, body2 = parse_obs_command("/obs   ")
    assert is_obs2 is True
    assert body2 == ""

    is_obs3, body3 = parse_obs_command("일반 메시지")
    assert is_obs3 is False
    assert body3 == ""


def test_note_command_parse():
    is_note, body = parse_note_command("/note test.md 요약해줘")
    assert is_note is True
    assert body == "test.md 요약해줘"

    is_note2, body2 = parse_note_command("/note   ")
    assert is_note2 is True
    assert body2 == ""

    is_note3, body3 = parse_note_command("일반 메시지")
    assert is_note3 is False
    assert body3 == ""


def test_diary_save_markdown_creates_utf8_file_without_bom(tmp_path: Path):
    service = DiaryService(tmp_path / "diary")
    result = service.save_markdown("기획서 초안을 써줘", "# 제목\n\n본문")

    saved_path = Path(result.absolute_path)
    assert saved_path.exists()
    assert saved_path.parent.name == "diary"
    assert saved_path.suffix == ".md"

    data = saved_path.read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")


def test_diary_save_local_only_when_cli_disabled(tmp_path: Path):
    class DummySettings:
        def get(self, key: str, default=None):
            values = {
                "obsidian_cli_enabled": False,
                "obsidian_cli_command": "obsidian-cli --file \"{file_path}\"",
            }
            return values.get(key, default)

    service = DiaryService(tmp_path / "diary", settings=DummySettings())
    result = service.save_markdown_via_priority("연결 테스트", "# 문서")
    assert result.storage_target == "local_only"
    assert result.obsidian_cli_invoked is False
    assert result.obsidian_cli_error == ""


def test_diary_save_cli_primary_success(tmp_path: Path, monkeypatch):
    class DummySettings:
        def get(self, key: str, default=None):
            values = {
                "obsidian_cli_enabled": True,
                "obsidian_cli_primary_for_diary": True,
                "diary_keep_local_copy_on_cli_success": False,
                "obsidian_cli_command": "obsidian-cli --file \"{file_path}\" --name \"{file_name}\"",
                "obsidian_cli_timeout_sec": 5,
            }
            return values.get(key, default)

    captured = {}

    class DummyCompleted:
        returncode = 0
        stderr = ""

    def fake_run(command, shell, text, capture_output, timeout, encoding=None, errors=None):
        captured["command"] = command
        captured["timeout"] = timeout
        return DummyCompleted()

    monkeypatch.setattr("src.ai.diary_service.subprocess.run", fake_run)

    service = DiaryService(tmp_path / "diary", settings=DummySettings())
    result = service.save_markdown_via_priority("연결 테스트", "# 문서")

    assert result.storage_target == "obsidian"
    assert result.obsidian_cli_invoked is True
    assert result.obsidian_cli_error == ""
    assert result.obsidian_output_path
    assert "obsidian-cli" in captured["command"]
    assert captured["timeout"] == 5
    assert list((tmp_path / "diary").glob("*.md")) == []


def test_diary_save_cli_primary_reads_cli_output_as_utf8(tmp_path: Path, monkeypatch):
    class DummySettings:
        def get(self, key: str, default=None):
            values = {
                "obsidian_cli_enabled": True,
                "obsidian_cli_primary_for_diary": True,
                "diary_keep_local_copy_on_cli_success": False,
                "obsidian_cli_command": "obsidian-cli --file \"{file_path}\"",
                "obsidian_cli_timeout_sec": 5,
            }
            return values.get(key, default)

    captured = {}

    class DummyCompleted:
        returncode = 0
        stdout = "저장 완료"
        stderr = ""

    def fake_run(command, **kwargs):
        captured.update(kwargs)
        return DummyCompleted()

    monkeypatch.setattr("src.ai.diary_service.subprocess.run", fake_run)

    service = DiaryService(tmp_path / "diary", settings=DummySettings())
    result = service.save_markdown_via_priority("연동 테스트", "# 문서")

    assert result.storage_target == "obsidian"
    assert captured["encoding"] == "utf-8"
    assert captured["errors"] == "replace"


def test_diary_save_cli_primary_failure_fallback_local(tmp_path: Path, monkeypatch):
    class DummySettings:
        def get(self, key: str, default=None):
            values = {
                "obsidian_cli_enabled": True,
                "obsidian_cli_primary_for_diary": True,
                "diary_keep_local_copy_on_cli_success": False,
                "obsidian_cli_command": "obsidian-cli --file \"{file_path}\"",
                "obsidian_cli_timeout_sec": 5,
            }
            return values.get(key, default)

    class DummyCompleted:
        returncode = 1
        stderr = "mock fail"

    def fake_run(command, shell, text, capture_output, timeout, encoding=None, errors=None):
        return DummyCompleted()

    monkeypatch.setattr("src.ai.diary_service.subprocess.run", fake_run)

    service = DiaryService(tmp_path / "diary", settings=DummySettings())
    result = service.save_markdown_via_priority("연결 테스트", "# 문서")

    assert result.storage_target == "local_fallback"
    assert result.obsidian_cli_invoked is True
    assert "mock fail" in result.obsidian_cli_error
    saved_files = list((tmp_path / "diary").glob("*.md"))
    assert len(saved_files) == 1
    assert not saved_files[0].read_bytes().startswith(b"\xef\xbb\xbf")


def test_bridge_handles_diary_without_conversation_buffer(monkeypatch):
    _ensure_qt_app()

    class DummyLLM:
        async def generate_markdown_document(self, message: str) -> str:
            return "# 테스트\n"

        async def generate_diary_completion_reply(self, context_message: str):
            return "성공적으로 파일 작성에 완료되었습니다.", "normal", "", []

    bridge = WebBridge()
    bridge.llm_client = DummyLLM()

    captured = {}

    def fake_start(body: str, message_with_time: str, use_obsidian_priority: bool = False):
        captured["body"] = body
        captured["message"] = message_with_time
        captured["use_obsidian_priority"] = use_obsidian_priority

    monkeypatch.setattr(bridge, "_start_diary_worker", fake_start)

    handled = bridge._handle_diary_command("/diary 오늘 있었던 일을 일기로 써줘")
    assert handled is True
    assert captured["body"] == "오늘 있었던 일을 일기로 써줘"
    assert "[현재 시각:" in captured["message"]
    assert captured["use_obsidian_priority"] is False
    assert bridge.conversation_buffer == []


def test_bridge_diary_empty_body_emits_error_message():
    _ensure_qt_app()

    class DummyLLM:
        pass

    bridge = WebBridge()
    bridge.llm_client = DummyLLM()

    received = []
    bridge.message_received.connect(lambda text, emotion, thought: received.append((text, emotion, thought)))

    handled = bridge._handle_diary_command("/diary")
    assert handled is True
    assert received
    assert "`/diary` 뒤에 작성할 내용을 함께 입력해 주세요." in received[-1][0]


def test_bridge_send_to_ai_routes_diary(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    called = {"diary": 0, "normal": 0}

    def fake_obs(message: str) -> bool:
        return False

    def fake_handle(message: str) -> bool:
        called["diary"] += 1
        return True

    def fake_start(*args, **kwargs):
        called["normal"] += 1

    monkeypatch.setattr(bridge, "_handle_obs_command", fake_obs)
    monkeypatch.setattr(bridge, "_handle_diary_command", fake_handle)
    monkeypatch.setattr(bridge, "_start_ai_worker", fake_start)

    bridge.send_to_ai("/diary 테스트")

    assert called["diary"] == 1
    assert called["normal"] == 0


def test_bridge_send_to_ai_routes_obs(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    called = {"obs": 0, "diary": 0}

    def fake_obs(message: str) -> bool:
        called["obs"] += 1
        return True

    def fake_diary(message: str) -> bool:
        called["diary"] += 1
        return False

    monkeypatch.setattr(bridge, "_handle_obs_command", fake_obs)
    monkeypatch.setattr(bridge, "_handle_diary_command", fake_diary)

    bridge.send_to_ai("/obs 테스트")

    assert called["obs"] == 1
    assert called["diary"] == 0


def test_bridge_send_to_ai_routes_note(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    called = {"note": 0, "obs": 0, "diary": 0}

    def fake_note(message: str) -> bool:
        called["note"] += 1
        return True

    def fake_obs(message: str) -> bool:
        called["obs"] += 1
        return False

    def fake_diary(message: str) -> bool:
        called["diary"] += 1
        return False

    monkeypatch.setattr(bridge, "_handle_note_command", fake_note)
    monkeypatch.setattr(bridge, "_handle_obs_command", fake_obs)
    monkeypatch.setattr(bridge, "_handle_diary_command", fake_diary)

    bridge.send_to_ai("/note 테스트")

    assert called["note"] == 1
    assert called["obs"] == 0
    assert called["diary"] == 0


def test_edit_last_user_message_reroutes_to_note_command(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()
    bridge.conversation_buffer = [
        ("user", "원래 질문", "2026-03-18 10:00"),
        ("assistant", "원래 답변", "2026-03-18 10:00"),
    ]
    bridge._last_request_payload = {
        "type": "text",
        "message": "원래 질문",
        "message_with_time": "[현재 시각: 2026-03-18 10:00]\n원래 질문",
        "images": [],
    }

    called = {"rollback": 0, "note": 0, "normal": 0}

    monkeypatch.setattr(bridge, "_rollback_last_turn_pair_for_retry", lambda: called.__setitem__("rollback", called["rollback"] + 1) or True)

    def fake_note(message: str) -> bool:
        called["note"] += 1
        assert message == "/note 테스트 문서를 만들어줘"
        return True

    def fake_start(*args, **kwargs):
        called["normal"] += 1

    monkeypatch.setattr(bridge, "_handle_note_command", fake_note)
    monkeypatch.setattr(bridge, "_handle_obs_command", lambda message: False)
    monkeypatch.setattr(bridge, "_handle_diary_command", lambda message: False)
    monkeypatch.setattr(bridge, "_start_ai_worker", fake_start)

    bridge.edit_last_user_message("/note 테스트 문서를 만들어줘")

    assert called["rollback"] == 1
    assert called["note"] == 1
    assert called["normal"] == 0
    assert bridge.conversation_buffer == []


def test_bridge_note_recent_context_includes_last_n_turns(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()
    bridge.conversation_buffer = [
        ("user", "첫 질문", "2026-03-07 00:01"),
        ("assistant", "첫 답변", "2026-03-07 00:01"),
        ("user", "둘째 질문", "2026-03-07 00:02"),
        ("assistant", "둘째 답변", "2026-03-07 00:02"),
    ]

    class DummySettings:
        def get(self, key, default=None):
            values = {
                "note_include_recent_context": True,
                "note_recent_context_turns": 1,
            }
            return values.get(key, default)

    bridge.settings = DummySettings()
    captured = {}

    def fake_start(note_request: str, message_with_time: str, note_recent_context: str = ""):
        captured["note_request"] = note_request
        captured["message_with_time"] = message_with_time
        captured["note_recent_context"] = note_recent_context

    monkeypatch.setattr(bridge, "_start_note_worker", fake_start)

    handled = bridge._handle_note_command("/note 샘플 문서 수정해줘")
    assert handled is True
    assert captured["note_request"] == "샘플 문서 수정해줘"
    assert "둘째 질문" in captured["note_recent_context"]
    assert "둘째 답변" in captured["note_recent_context"]
    assert "첫 질문" not in captured["note_recent_context"]


def test_bridge_note_recent_context_zero_includes_full_session(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()
    bridge.conversation_buffer = [
        ("user", "첫 질문", "2026-03-07 00:01"),
        ("assistant", "첫 답변", "2026-03-07 00:01"),
        ("user", "둘째 질문", "2026-03-07 00:02"),
        ("assistant", "둘째 답변", "2026-03-07 00:02"),
    ]

    class DummySettings:
        def get(self, key, default=None):
            values = {
                "note_include_recent_context": True,
                "note_recent_context_turns": 0,
            }
            return values.get(key, default)

    bridge.settings = DummySettings()
    captured = {}

    def fake_start(note_request: str, message_with_time: str, note_recent_context: str = ""):
        captured["note_recent_context"] = note_recent_context

    monkeypatch.setattr(bridge, "_start_note_worker", fake_start)

    handled = bridge._handle_note_command("/note 샘플 문서 수정해줘")
    assert handled is True
    assert "첫 질문" in captured["note_recent_context"]
    assert "첫 답변" in captured["note_recent_context"]
    assert "둘째 질문" in captured["note_recent_context"]
    assert "둘째 답변" in captured["note_recent_context"]


def test_bridge_general_chat_includes_checked_obsidian_context(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()
    bridge._obsidian_integration_activated = True
    bridge._cached_checked_files_signature = ("notes/test.md",)
    bridge._cached_checked_files_context = "[Obsidian 체크된 파일 본문]\n[파일:notes/test.md]\n# 테스트\n본문"
    monkeypatch.setattr(bridge.obs_settings, "get_checked_files", lambda: ["notes/test.md"])
    monkeypatch.setattr(bridge, "_validate_cached_checked_files_context", lambda signature: True)

    captured = {}

    def fake_note(message: str) -> bool:
        return False

    def fake_obs(message: str) -> bool:
        return False

    def fake_diary(message: str) -> bool:
        return False

    def fake_start(
        message_with_time: str,
        images_data=None,
        memory_search_text: str = "",
        latest_user_message: str = "",
        recent_memory_context: str = "",
        head_pat_count_before_message: int = 0,
        include_life_record_context: bool = False,
        prior_token_usage=None,
        mood_event_id: str = "",
        mood_occurred_at: str = "",
        request_ref=None,
        recent_memory_messages=None,
        memory_request_id=None,
    ):
        captured["message_with_time"] = message_with_time

    monkeypatch.setattr(bridge, "_handle_note_command", fake_note)
    monkeypatch.setattr(bridge, "_handle_obs_command", fake_obs)
    monkeypatch.setattr(bridge, "_handle_diary_command", fake_diary)
    monkeypatch.setattr(bridge, "_start_ai_worker", fake_start)

    bridge.send_to_ai("안녕")

    assert "[Obsidian 체크된 파일 본문]" in captured["message_with_time"]
    assert "[파일:notes/test.md]" in captured["message_with_time"]
    assert "# 테스트" in captured["message_with_time"]
    assert "[사용자 메시지]\n안녕" in captured["message_with_time"]


def test_bridge_general_chat_skips_obsidian_context_when_disconnected(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()
    monkeypatch.setattr(bridge.obs_settings, "get_checked_files", lambda: [])
    captured = {}

    def fake_note(message: str) -> bool:
        return False

    def fake_obs(message: str) -> bool:
        return False

    def fake_diary(message: str) -> bool:
        return False

    def fake_start(
        message_with_time: str,
        images_data=None,
        memory_search_text: str = "",
        latest_user_message: str = "",
        recent_memory_context: str = "",
        head_pat_count_before_message: int = 0,
        include_life_record_context: bool = False,
        prior_token_usage=None,
        mood_event_id: str = "",
        mood_occurred_at: str = "",
        request_ref=None,
        recent_memory_messages=None,
        memory_request_id=None,
    ):
        captured["message_with_time"] = message_with_time

    monkeypatch.setattr(bridge, "_handle_note_command", fake_note)
    monkeypatch.setattr(bridge, "_handle_obs_command", fake_obs)
    monkeypatch.setattr(bridge, "_handle_diary_command", fake_diary)
    monkeypatch.setattr(bridge, "_start_ai_worker", fake_start)

    bridge.send_to_ai("안녕")

    assert "[Obsidian 체크된 파일 본문]" not in captured["message_with_time"]
    assert captured["message_with_time"].endswith("\n안녕")


def test_bridge_general_chat_cache_miss_before_obsidian_activation_skips_background_refresh(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()
    monkeypatch.setattr(bridge.obs_settings, "get_checked_files", lambda: ["notes/test.md"])

    captured = {"refresh_called": 0}

    def fake_refresh(force: bool = False):
        captured["refresh_called"] += 1

    def fake_start(
        message_with_time: str,
        images_data=None,
        memory_search_text: str = "",
        latest_user_message: str = "",
        recent_memory_context: str = "",
        head_pat_count_before_message: int = 0,
        include_life_record_context: bool = False,
        prior_token_usage=None,
        mood_event_id: str = "",
        mood_occurred_at: str = "",
        request_ref=None,
        recent_memory_messages=None,
        memory_request_id=None,
    ):
        captured["message_with_time"] = message_with_time

    monkeypatch.setattr(bridge, "_schedule_checked_files_context_refresh", fake_refresh)
    monkeypatch.setattr(bridge, "_handle_note_command", lambda message: False)
    monkeypatch.setattr(bridge, "_handle_obs_command", lambda message: False)
    monkeypatch.setattr(bridge, "_handle_diary_command", lambda message: False)
    monkeypatch.setattr(bridge, "_start_ai_worker", fake_start)

    bridge.send_to_ai("안녕")

    assert captured["refresh_called"] == 0
    assert "[Obsidian 체크된 파일 본문]" not in captured["message_with_time"]


def test_bridge_general_chat_cache_miss_after_obsidian_activation_schedules_background_refresh(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()
    bridge._obsidian_integration_activated = True
    monkeypatch.setattr(bridge.obs_settings, "get_checked_files", lambda: ["notes/test.md"])

    captured = {"refresh_called": 0}

    def fake_refresh(force: bool = False):
        captured["refresh_called"] += 1

    def fake_start(
        message_with_time: str,
        images_data=None,
        memory_search_text: str = "",
        latest_user_message: str = "",
        recent_memory_context: str = "",
        head_pat_count_before_message: int = 0,
        include_life_record_context: bool = False,
        prior_token_usage=None,
        mood_event_id: str = "",
        mood_occurred_at: str = "",
        request_ref=None,
        recent_memory_messages=None,
        memory_request_id=None,
    ):
        captured["message_with_time"] = message_with_time

    monkeypatch.setattr(bridge, "_schedule_checked_files_context_refresh", fake_refresh)
    monkeypatch.setattr(bridge, "_handle_note_command", lambda message: False)
    monkeypatch.setattr(bridge, "_handle_obs_command", lambda message: False)
    monkeypatch.setattr(bridge, "_handle_diary_command", lambda message: False)
    monkeypatch.setattr(bridge, "_start_ai_worker", fake_start)

    bridge.send_to_ai("안녕")

    assert captured["refresh_called"] == 1
    assert "[Obsidian 체크된 파일 본문]" not in captured["message_with_time"]


def test_bridge_toggle_obs_panel_activates_obsidian_lazy_connection(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()

    class DummyPanel:
        def __init__(self):
            self._visible = False

        def isVisible(self):
            return self._visible

        def show(self):
            self._visible = True

        def hide(self):
            self._visible = False

        def raise_(self):
            return None

        def activateWindow(self):
            return None

        def _ensure_visible_on_screen(self):
            return None

    bridge.obs_panel_window = DummyPanel()

    captured = {"activated": 0, "scheduled": 0}

    monkeypatch.setattr(
        bridge,
        "_activate_obsidian_integration",
        lambda: captured.__setitem__("activated", captured["activated"] + 1),
        raising=False,
    )
    monkeypatch.setattr("src.core.bridge.QTimer.singleShot", lambda ms, callback: captured.__setitem__("scheduled", captured["scheduled"] + 1))

    bridge.toggle_obs_panel()

    assert captured["activated"] == 1
    assert captured["scheduled"] == 1


def test_bridge_obs_tree_failed_payload_schedules_retry(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()

    class DummyPanel:
        def isVisible(self):
            return True

    bridge.obs_panel_window = DummyPanel()
    bridge._obs_tree_retry_remaining = 2
    captured = {}

    monkeypatch.setattr(bridge.obs_tree_retry_timer, "start", lambda ms: captured.setdefault("ms", ms))

    bridge._on_obs_tree_ready('{"ok": false, "error": "mock fail", "nodes": []}')

    assert captured["ms"] == 30000
    assert bridge._obs_tree_retry_remaining == 1


def test_bridge_obs_append_command_emits_success():
    _ensure_qt_app()

    class DummyResult:
        def __init__(self, ok=True, message="ok", path="C:/Vault/test.md"):
            self.ok = ok
            self.message = message
            self.path = path

    bridge = WebBridge()
    bridge.llm_client = object()

    class DummyObsManager:
        def append_file(self, rel_path, content, create_if_missing=True):
            return DummyResult(ok=True, message="ok", path=f"C:/Vault/{rel_path}")

        def get_tree_lines(self, max_lines=120):
            return []

        def get_checked_file_contents(self, **kwargs):
            return []

    bridge.obsidian_manager = DummyObsManager()

    received = []
    bridge.chat_display_event.connect(lambda raw: received.append(json.loads(raw)))

    handled = bridge._handle_obs_command("/obs append test.md :: 추가 텍스트")
    assert handled is True
    assert received
    assert "추가 완료" in received[-1]["message"]["text"]


def test_bridge_obs_summarize_command_starts_ai_worker(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    class DummyObsManager:
        def read_file(self, rel_path):
            return "# 제목\n내용"

        def get_tree_lines(self, max_lines=120):
            return ["[FILE] test.md"]

        def get_checked_file_contents(self, **kwargs):
            return [("test.md", "체크 파일 내용")]

    bridge.obsidian_manager = DummyObsManager()

    captured = {}

    def fake_start(message_with_time: str, images_data=None, *, companion_file_result=False):
        assert companion_file_result is True
        captured["message_with_time"] = message_with_time

    monkeypatch.setattr(bridge, "_start_ai_worker", fake_start)
    handled = bridge._handle_obs_command("/obs summarize test.md")
    assert handled is True
    assert "[Obsidian 트리 구조]" in captured["message_with_time"]
    assert "[Obsidian 체크된 파일 본문]" in captured["message_with_time"]
    assert "[요약 대상 파일: test.md]" in captured["message_with_time"]


def test_bridge_note_command_activates_obsidian_lazy_connection(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    captured = {"activated": 0, "started": 0}

    monkeypatch.setattr(
        bridge,
        "_activate_obsidian_integration",
        lambda: captured.__setitem__("activated", captured["activated"] + 1),
        raising=False,
    )
    monkeypatch.setattr(
        bridge,
        "_start_note_worker",
        lambda note_request, message_with_time, note_recent_context="": captured.__setitem__("started", captured["started"] + 1),
    )

    handled = bridge._handle_note_command("/note 샘플 문서 수정해줘")

    assert handled is True
    assert captured["activated"] == 1

    assert captured["started"] == 1


def test_bridge_obs_command_activates_obsidian_lazy_connection(monkeypatch):
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    class DummyObsManager:
        def read_file(self, rel_path):
            return "# 제목\n내용"

        def get_tree_lines(self, max_lines=120):
            return []

        def get_checked_file_contents(self, **kwargs):
            return []

    bridge.obsidian_manager = DummyObsManager()

    captured = {"activated": 0}

    monkeypatch.setattr(
        bridge,
        "_activate_obsidian_integration",
        lambda: captured.__setitem__("activated", captured["activated"] + 1),
        raising=False,
    )
    monkeypatch.setattr(bridge, "_start_ai_worker", lambda message_with_time, images_data=None, companion_file_result=False: None)

    handled = bridge._handle_obs_command("/obs summarize test.md")

    assert handled is True
    assert captured["activated"] == 1


def test_bridge_obs_summarize_command_uses_configured_checked_file_limits(monkeypatch):
    _ensure_qt_app()

    class DummySettings:
        def get(self, key, default=None):
            values = {
                "obsidian_checked_max_chars_per_file": 9000,
                "obsidian_checked_total_max_chars": 18000,
            }
            return values.get(key, default)

    bridge = WebBridge()
    bridge.llm_client = object()
    bridge.settings = DummySettings()

    captured = {}

    class DummyObsManager:
        def read_file(self, rel_path):
            return "# 제목\n내용"

        def get_tree_lines(self, max_lines=120):
            return []

        def get_checked_file_contents(self, **kwargs):
            captured["kwargs"] = dict(kwargs)
            return []

    bridge.obsidian_manager = DummyObsManager()

    monkeypatch.setattr(bridge, "_start_ai_worker", lambda message_with_time, images_data=None, companion_file_result=False: None)

    handled = bridge._handle_obs_command("/obs summarize test.md")

    assert handled is True
    assert captured["kwargs"]["max_chars_per_file"] == 9000
    assert captured["kwargs"]["total_max_chars"] == 18000


def test_aiworker_diary_flow_uses_one_shot_and_does_not_need_history(tmp_path: Path):
    _ensure_qt_app()

    class DummyLLM:
        async def generate_markdown_document(self, message: str) -> str:
            return "# 문서\n\n내용"

        async def generate_diary_completion_reply(self, context_message: str):
            assert "성공적으로 파일 작성에 완료되었습니다." in context_message
            assert "[작성된 md 파일 본문]" in context_message
            assert "[저장 결과]" in context_message
            assert "- 대상:" in context_message
            assert "- 경로:" in context_message
            return "성공적으로 파일 작성에 완료되었습니다. 완료됐어요.", "smile", "", []

    from src.core.bridge import AIWorker

    service = DiaryService(tmp_path / "diary")
    worker = AIWorker(
        llm_client=DummyLLM(),
        message="[현재 시각: 2026-02-28 20:00]\n오늘 있었던 일을 일기로 써줘",
        diary_request="오늘 있었던 일을 일기로 써줘",
        diary_service=service,
    )

    result = asyncio.run(worker._run_diary_flow())
    assert result[0].startswith("성공적으로 파일 작성에 완료되었습니다.")
    saved_files = list((tmp_path / "diary").glob("*.md"))
    assert len(saved_files) == 1


def test_aiworker_diary_completion_prompt_uses_custom_user_name(tmp_path: Path):
    _ensure_qt_app()

    class DummyLLM:
        settings = {
            "ui_language": "en",
            "user_address_name": "Captain",
        }

        async def generate_markdown_document(self, message: str) -> str:
            return "# Note\n\nBody"

        async def generate_diary_completion_reply(self, context_message: str):
            assert "tell Captain that the file has been written" in context_message
            assert "tell Master" not in context_message
            return "The file has been written successfully.", "smile", "", []

    from src.core.bridge import AIWorker

    worker = AIWorker(
        llm_client=DummyLLM(),
        message="[Current Time: 2026-02-28 20:00]\nWrite a note",
        diary_request="Write a note",
        diary_service=DiaryService(tmp_path / "diary"),
    )

    result = asyncio.run(worker._run_diary_flow())

    assert result[0].startswith("The file has been written successfully.")


@pytest.mark.parametrize(("request_text", "commands", "fail", "expected", "target"), [
    ('"Notes/Sample Shape.md" 문서 작성', ['write "Notes/Sample Shape.md" ""'], "", ["create"], "Notes/Sample Shape.md"),
    ("견본 문서 작성", ['create "Notes/Other Shape.md"'], "", ["create", "create"], "Notes/Other Shape.md"),
    ("견본 문서 작성", ['daily:append content="형태"'], "rejected", ["daily:append", "create"], ""),
    ("견본 문서 작성", ['append path=견본.md content="> 형태"', "read path=견본.md"], "read", ["append", "read"], None),
    ("견본 문서 작성", ['prepend path=견본.md content="> 형태"'], "timeout", ["prepend"], None),
    ("Shapes.md 문서에 견본 표시 추가", ['append path=Shapes.md content="> 별"'], "existing", ["append"], None),
])
def test_aiworker_note_flow_keeps_the_target_and_confirmed_writes(request_text, commands, fail, expected, target, tmp_path):
    from subprocess import CompletedProcess
    from src.ai.note_service import NoteService
    from src.core.bridge import AIWorker

    _ensure_qt_app()
    calls = []
    markdown = "# 견본\n\n| 모양 | 수 |\n| --- | --- |\n> '원'"
    existing = tmp_path / "Shapes.md"
    existing.write_text("이전 견본", encoding="utf-8")

    class Planner:
        async def generate_note_command_plan(self, prompt):
            return "# NOTE PLAN\n## COMMANDS\n" + "\n".join(
                f"{i}. obsidian {command}" for i, command in enumerate(commands, 1)
            )

        async def generate_markdown_document(self, message):
            return markdown

        async def generate_note_execution_report(self, context):
            if fail in {"read", "timeout"}:
                assert "견본 보관소 응답 지연" in context
            if fail == "existing":
                assert "견본 추가 실패" in context
            return "완료 보고"

    class Vault:
        def get_tree_lines(self, **kwargs):
            return []

        def get_checked_file_contents(self, **kwargs):
            return []

        def execute_cli_args(self, args):
            calls.append(args)
            if fail == "existing":
                if args[0] == "append":
                    return CompletedProcess(args, 1, "", "견본 추가 실패")
                if args[0] == "create" and "overwrite" in args:
                    existing.write_text(markdown, encoding="utf-8")
            if fail == "timeout" or (fail == "read" and args[0] == "read"):
                raise TimeoutError("견본 보관소 응답 지연")
            code = 1 if fail == "rejected" and args[0] == "daily:append" else 0
            return CompletedProcess(args, code, "", "")

    worker = AIWorker(llm_client=Planner(), message=request_text, note_request=request_text,
                      note_service=NoteService(logs_dir=tmp_path / "runs"), obsidian_manager=Vault())
    assert asyncio.run(worker._run_note_flow()) == "완료 보고"
    assert existing.read_text(encoding="utf-8") == "이전 견본"
    assert [args[0] for args in calls] == expected
    if target is not None:
        path = calls[-1][1]
        if target:
            assert path == "path=" + target
        else:
            assert path.startswith("path=") and path.endswith(".md")
        assert calls[-1][2:] == ["content=" + markdown, "overwrite"]


def test_bridge_edit_without_payload_resets_pending_ui_state():
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    reroll_states = []
    notices = []
    bridge.reroll_state_changed.connect(lambda state: reroll_states.append(bool(state)))
    bridge.summary_notice.connect(lambda message, level: notices.append((message, level)))

    bridge.edit_last_user_message("수정 메시지")

    assert reroll_states and reroll_states[-1] is False
    assert notices
    assert "/diary 응답은 Edit로 다시 생성할 수 없어요." in notices[-1][0]
    assert notices[-1][1] == "info"


def test_bridge_reroll_without_payload_resets_pending_ui_state():
    _ensure_qt_app()

    bridge = WebBridge()
    bridge.llm_client = object()

    reroll_states = []
    notices = []
    bridge.reroll_state_changed.connect(lambda state: reroll_states.append(bool(state)))
    bridge.summary_notice.connect(lambda message, level: notices.append((message, level)))

    bridge.reroll_last_response()

    assert reroll_states and reroll_states[-1] is False
    assert notices
    assert notices[-1][1] == "info"

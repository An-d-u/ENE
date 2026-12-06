import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from src.ai.obsidian_manager import ObsidianManager
from src.core.bridge_workers import ObsidianCheckedFilesWorker


class DummySettings:
    def __init__(self):
        self._values = {
            "obsidian_cli_bin": "obsidian",
            "obsidian_cli_timeout_sec": 7,
            "obsidian_cli_retry_count": 2,
            "obsidian_cli_retry_delay_ms": 1,
        }

    def get(self, key, default=None):
        return self._values.get(key, default)


class DummyObsSettings:
    def __init__(self, checked_files=None):
        self.checked_files = list(checked_files or ["notes/a.md"])

    def get_checked_files(self):
        return list(self.checked_files)

    def set_checked_files(self, files):
        self.checked_files = list(files)


def test_parse_files_output_extracts_paths():
    output = """
notes/a.md
notes/folder/
├── notes/b.md
|-- notes/c.md
"""
    paths = ObsidianManager._parse_files_output(output)
    assert "notes/a.md" in paths
    assert "notes/b.md" in paths
    assert "notes/c.md" in paths


def test_build_tree_from_paths_creates_dir_and_file_nodes():
    paths = ["notes/a.md", "notes/sub/b.md"]
    nodes = ObsidianManager._build_tree_from_paths(paths)
    assert any(n.get("type") == "dir" and n.get("path") == "notes" for n in nodes)


def test_build_tree_uses_cli_files(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())

    class DummyCompleted:
        returncode = 0
        stdout = "notes/a.md\nnotes/sub/b.md\n"
        stderr = ""

    monkeypatch.setattr(manager, "_run_cli", lambda args, allow_retry=True: DummyCompleted())

    tree = manager.build_tree()
    assert tree["ok"] is True
    assert tree["checked_files"] == ["notes/a.md"]
    assert tree["nodes"]


def test_build_tree_prunes_checked_files_missing_from_cli_files(monkeypatch):
    obs_settings = DummyObsSettings(checked_files=["notes/old.md", "notes/current.md"])
    manager = ObsidianManager(settings=DummySettings(), obs_settings=obs_settings)

    class DummyCompleted:
        returncode = 0
        stdout = "notes/current.md\n"
        stderr = ""

    monkeypatch.setattr(manager, "_run_cli", lambda args, allow_retry=True: DummyCompleted())

    tree = manager.build_tree()

    assert tree["checked_files"] == ["notes/current.md"]
    assert obs_settings.get_checked_files() == ["notes/current.md"]


def test_read_file_calls_cli(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())

    class DummyCompleted:
        returncode = 0
        stdout = "hello"
        stderr = ""

    captured = {}

    def fake_run(args, allow_retry=True):
        captured["args"] = args
        captured["allow_retry"] = allow_retry
        return DummyCompleted()

    monkeypatch.setattr(manager, "_run_cli", fake_run)

    text = manager.read_file("notes/a.md")
    assert text == "hello"
    assert captured["args"] == ["read", "notes/a.md"]
    assert captured["allow_retry"] is True


def test_run_cli_windows_uses_powershell_fallback_without_shell_true(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())

    monkeypatch.setattr("src.ai.obsidian_manager.os.name", "nt")
    monkeypatch.setattr("src.ai.obsidian_manager.shutil.which", lambda _: None)

    calls = {"n": 0, "shell_true": 0, "powershell": 0}

    class DummyCompleted:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        if kwargs.get("shell") is True:
            calls["shell_true"] += 1
        if kwargs.get("shell") is False:
            if isinstance(cmd, list) and len(cmd) >= 3 and cmd[0] == "powershell" and cmd[1] == "-Command":
                calls["powershell"] += 1
                return DummyCompleted()
            raise FileNotFoundError("not found")
        raise AssertionError("shell=True는 호출되면 안 됩니다.")

    monkeypatch.setattr(subprocess, "run", fake_run)

    completed = manager._run_cli(["files"])
    assert completed.stdout == "ok"
    assert calls["n"] >= 2
    assert calls["shell_true"] == 0
    assert calls["powershell"] == 1


def install_test_alias(manager, monkeypatch, target):
    monkeypatch.setenv("ENE_NOTE_TEST_ALIAS_TARGET", str(target))
    run = manager._run_process

    def with_alias(command, **kwargs):
        if command[:2] == ["powershell", "-Command"]:
            alias = "Set-Alias ene-note-test-alias $env:ENE_NOTE_TEST_ALIAS_TARGET; "
            command = ["powershell", "-NoProfile", "-Command", alias + command[2]]
        return run(command, **kwargs)
    monkeypatch.setattr(manager, "_run_process", with_alias)


@pytest.mark.skipif(os.name != "nt", reason="Windows의 네이티브 CLI와 래퍼를 실행한다.")
@pytest.mark.parametrize("route", ["exe", "cmd", "portable", "powershell", "smart", "mismatch", "standalone"])
def test_markdown_reaches_selected_vault_intact(route, tmp_path, monkeypatch):
    from src.ai.note_service import NoteCommand, NotePlan, NoteService

    vault = tmp_path / "합성 보관소"
    vault.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ENE_NOTE_TEST_VAULT", str(vault))
    monkeypatch.setenv("ENE_NOTE_TEST_PYTHON", sys.executable)
    base = Path(sys.base_prefix)
    if route in {"portable", "cmd", "mismatch"}:
        native = "note-runner.exe" if route == "portable" else "Obsidian.com"
        shutil.copyfile(base / "python.exe", tmp_path / native)
    monkeypatch.setenv("PYTHONHOME", str(base))
    if route == "mismatch":
        monkeypatch.setenv("ENE_NOTE_TEST_OTHER", str(tmp_path))
    shell_dir = Path(shutil.which("powershell")).parent
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, (tmp_path, base, shell_dir))))
    # 실제 자식에 도착한 쓰기 인자와 vault 선택을 기록한다.
    probe = (
        "import json, os, sys\nfrom pathlib import Path\n"
        "exe = Path(sys.executable).name.lower()\n"
        "vault = Path.cwd() if exe in {'note-runner.exe', 'obsidian.com'} else Path(os.environ['ENE_NOTE_TEST_VAULT'])\n"
        "if exe == 'obsidian.com' and os.getenv('ENE_NOTE_TEST_OTHER'): vault = Path(os.environ['ENE_NOTE_TEST_OTHER'])\n"
        "if sys.argv[0] == 'vault': print(vault)\n"
        "else: (vault / 'receipt.json').write_text(json.dumps(sys.argv), encoding='utf-8')\n"
    )
    for folder in (tmp_path, vault):
        for command in ("vault", "append", "read"):
            (folder / command).write_text(probe, encoding="utf-8")
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    cli = sys.executable
    if route in {"cmd", "portable", "standalone", "mismatch"}:
        wrapper = tmp_path / ("note-runner.bat" if route == "portable" else "note-runner.cmd")
        wrapper.write_bytes(b'@"%ENE_NOTE_TEST_PYTHON%" %*\r\n')
        cli = str(wrapper)
    if route in {"powershell", "smart"}:
        cli = "ene-note-test-alias"
    manager = ObsidianManager({"obsidian_cli_bin": cli}, None)
    if route in {"powershell", "smart"}:
        install_test_alias(manager, monkeypatch, sys.executable)
    body = "| 칸 | 값 |\n| --- | --- |\n> '원'\n\n```text\n겹따옴표 \"별\"; " + r"줄\n자료\견본" + "\n```"
    if route == "smart":
        body = "The shape’s label"
    args = ["append", "path=합성 자료.md", "content=" + body, "inline"]
    plan = NotePlan("서식 확인", [NoteCommand(args)])
    service = NoteService()
    service.validate_plan(plan)
    result = service.execute_plan(manager, plan)[0]
    receipt = vault / "receipt.json"
    if route in {"mismatch", "standalone"}:
        assert not result.ok and not receipt.exists() and not (tmp_path / "receipt.json").exists()
        assert ("대상 보관소" if route == "mismatch" else "네이티브 실행 파일") in result.stderr
        if route == "standalone":
            plain = ["append", "path=자료.md", "content=일반 견본"]
            assert manager.execute_cli_args(plain).returncode == 0
            assert json.loads(receipt.read_text(encoding="utf-8")) == plain
    else:
        assert result.ok
        assert json.loads(receipt.read_text(encoding="utf-8")) == args

    if route in {"cmd", "portable"}:
        run = manager._run_process
        def read_safely(command, **kwargs):
            if command[0] == str(wrapper) and "read" in command:
                pytest.fail("해석이 필요한 읽기 인자는 배치에 전달할 수 없다.")
            return run(command, **kwargs)
        monkeypatch.setattr(manager, "_run_process", read_safely)
        for name in ("R&D.md", "%SAMPLE%.md"):
            manager.read_file(name)
            assert json.loads(receipt.read_text(encoding="utf-8")) == ["read", name]


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell의 실제 인자 전달을 확인한다.")
@pytest.mark.parametrize("via_alias", [False, True])
def test_resolved_powershell_script_receives_literal_smart_quotes(tmp_path, monkeypatch, via_alias):
    script = tmp_path / "도형’s tool.ps1"
    script.write_text("ConvertTo-Json -Compress -InputObject @($args)", encoding="ascii")
    cli = "ene-note-test-alias"
    monkeypatch.setattr(shutil, "which", lambda name: str(script) if not via_alias and name == cli else None)
    manager = ObsidianManager({"obsidian_cli_bin": cli + " preset"}, None)
    if via_alias:
        install_test_alias(manager, monkeypatch, script)
    args = ["read", "path=R&D (도형) ‘원’ ‚별‛ %SAMPLE%.md"]
    completed = manager.execute_cli_args(args, allow_retry=False)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == ["preset", *args]


def test_read_file_failure_marks_manager_disconnected(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())
    manager._tree_connection_ok = True

    class DummyCompleted:
        returncode = 1
        stdout = ""
        stderr = "mock fail"

    monkeypatch.setattr(manager, "_run_cli", lambda args, allow_retry=True: DummyCompleted())

    try:
        manager.read_file("notes/a.md", allow_retry=False)
    except RuntimeError:
        pass

    assert manager.is_connected() is False


def test_run_cli_supports_multi_token_cli_bin(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())
    manager.settings._values["obsidian_cli_bin"] = "npx obsidian"

    captured = {}

    class DummyCompleted:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["shell"] = kwargs.get("shell")
        return DummyCompleted()

    monkeypatch.setattr(subprocess, "run", fake_run)

    completed = manager._run_cli(["files"])
    assert completed.stdout == "ok"
    assert captured["shell"] is False
    assert Path(captured["cmd"][0]).stem.lower() == "npx"
    assert captured["cmd"][1:] == ["obsidian", "files"]


def test_run_cli_reads_obsidian_output_as_utf8(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())

    class DummyCompleted:
        returncode = 0
        stdout = "notes/샘플.md\n"
        stderr = ""

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["encoding"] = kwargs.get("encoding")
        captured["errors"] = kwargs.get("errors")
        return DummyCompleted()

    monkeypatch.setattr(subprocess, "run", fake_run)

    completed = manager._run_cli(["files"])

    assert completed.stdout == "notes/샘플.md\n"
    assert captured["encoding"] == "utf-8"
    assert captured["errors"] == "replace"


def test_run_cli_retries_non_mutating_command(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())
    call_count = {"n": 0}

    class FailedCompleted:
        returncode = 1
        stdout = ""
        stderr = ""

    class OkCompleted:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_once(_args):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return FailedCompleted()
        return OkCompleted()

    monkeypatch.setattr(manager, "_run_cli_once", fake_once)

    completed = manager._run_cli(["files"])
    assert completed.returncode == 0
    assert call_count["n"] == 2


def test_run_cli_does_not_retry_mutating_command(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())
    call_count = {"n": 0}

    class FailedCompleted:
        returncode = 1
        stdout = ""
        stderr = ""

    def fake_once(_args):
        call_count["n"] += 1
        return FailedCompleted()

    monkeypatch.setattr(manager, "_run_cli_once", fake_once)
    completed = manager._run_cli(["append", "notes/a.md", "hello"])
    assert completed.returncode == 1
    assert call_count["n"] == 1


def test_resolve_cli_candidates_excludes_desktop_app_fallback(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())
    monkeypatch.setattr("src.ai.obsidian_manager.os.name", "nt")
    monkeypatch.setattr("src.ai.obsidian_manager.shutil.which", lambda _: None)

    candidates = manager._resolve_cli_candidates()
    joined = "\n".join(candidates).lower()
    assert "program files\\obsidian\\obsidian.exe" not in joined
    assert "programs\\obsidian\\obsidian.exe" not in joined


def test_get_checked_file_contents_uses_settings_limits(monkeypatch):
    manager = ObsidianManager(settings=DummySettings(), obs_settings=DummyObsSettings())
    manager.settings._values["obsidian_checked_max_chars_per_file"] = 555
    manager.settings._values["obsidian_checked_total_max_chars"] = 777

    monkeypatch.setattr(manager, "read_file", lambda rel, allow_retry=True: "a" * 1000)

    checked_contents = manager.get_checked_file_contents()

    assert checked_contents == [("notes/a.md", "a" * 555)]


def test_get_checked_file_contents_reads_explicit_snapshot_not_current_settings(monkeypatch):
    obs_settings = DummyObsSettings(checked_files=["notes/current.md"])
    manager = ObsidianManager(settings=DummySettings(), obs_settings=obs_settings)
    captured = []

    def fake_read(rel, allow_retry=True):
        captured.append(rel)
        return f"content for {rel}"

    monkeypatch.setattr(manager, "read_file", fake_read)

    checked_contents = manager.get_checked_file_contents(checked_files=["notes/snapshot.md"])

    assert captured == ["notes/snapshot.md"]
    assert checked_contents == [("notes/snapshot.md", "content for notes/snapshot.md")]


def test_checked_files_worker_reads_its_snapshot():
    captured = {}

    class DummyManager:
        def get_checked_file_contents(self, **kwargs):
            captured["checked_files"] = kwargs.get("checked_files")
            return [("notes/snapshot.md", "snapshot body")]

    worker = ObsidianCheckedFilesWorker(DummyManager(), ["notes/snapshot.md"], language="ko")
    worker.run()

    assert captured["checked_files"] == ["notes/snapshot.md"]

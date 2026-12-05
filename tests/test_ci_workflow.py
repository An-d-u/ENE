"""두 CI 러너가 전체 소스를 측정하고 테스트 실패와 80% 기준을 각각 전달하는지 확인한다."""

import os
from pathlib import Path
import shlex
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[1]


def _coverage_steps():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["lint-and-test"]
    assert {"ubuntu-latest", "windows-latest"} <= set(job["strategy"]["matrix"]["os"])
    commands = []
    for step in job["steps"]:
        command = shlex.split(step.get("run", ""))
        if command[:3] == ["python", "-m", "coverage"]:
            assert "if" not in step and not step.get("continue-on-error")
            assert "--omit" not in {arg.partition("=")[0] for arg in command}
            commands.append(command)
    return commands


def test_ci_reports_all_source_and_preserves_both_failure_codes(tmp_path):
    collect, report = _coverage_steps()
    source = tmp_path / "src"
    core = source / "core"
    core.mkdir(parents=True)
    (source / "__init__.py").touch()
    (core / "__init__.py").touch()
    # 3,203/4,004는 소수 둘째 자리에서 80.00%로 표시되지만 실제로는 기준 미달이다.
    (source / "settings.py").write_text("value = 1\n" * 3202, encoding="utf-8")
    unused = source / "unused.py"
    unused.write_text("value = 2\n" * 800, encoding="utf-8")
    (core / "audio_player.py").write_text("def play():\n    return 7\n", encoding="utf-8")
    env = {
        **os.environ,
        "COVERAGE_FILE": str(tmp_path / ".coverage"),
        "PYTHONPATH": str(tmp_path),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }

    def run(command):
        return subprocess.run(
            [sys.executable, *command[1:]], cwd=tmp_path, env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )

    sample = tmp_path / "test_example.py"
    imports = "from src import settings\nfrom src.core.audio_player import play\n"
    sample.write_text(imports + "def test_value():\n    assert settings.value == 1\n", encoding="utf-8")
    measured = run(collect)
    assert measured.returncode == 0, measured.stdout + measured.stderr
    below = run(report)
    assert below.returncode == 2, below.stdout + below.stderr
    assert "src/core/audio_player.py" in below.stdout.replace("\\", "/")

    # 실행 1문장과 미실행 1문장을 더한다. 3,204/4,005는 정확히 80%다.
    unused.write_text("value = 2\n" * 801, encoding="utf-8")
    sample.write_text(imports + "def test_value():\n    assert play() == 0\n", encoding="utf-8")
    assert run(collect).returncode == 1
    boundary = run(report)
    assert boundary.returncode == 0, boundary.stdout + boundary.stderr

"""실제 CI 명령이 테스트 실패를 전달하고 선별 범위와 전체 범위를 함께 보고하는지 확인한다."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[1]


def _coverage_steps():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["lint-and-test"]
    assert {"ubuntu-latest", "windows-latest"} <= set(job["strategy"]["matrix"]["os"])
    steps = []
    for step in job["steps"]:
        command = shlex.split(step.get("run", ""))
        if command[:3] == ["python", "-m", "coverage"]:
            assert "if" not in step and not step.get("continue-on-error")
            steps.append(command)
    return steps


def test_ci_collects_all_src_and_propagates_failures(tmp_path):
    collect, full_report, previous_gate = _coverage_steps()
    source = tmp_path / "src"
    core = source / "core"
    core.mkdir(parents=True)
    (source / "__init__.py").touch()
    (core / "__init__.py").touch()
    (core / "audio_player.py").write_text(
        "def play(ready):\n    if ready:\n        return 7\n    return 0\ndef stop():\n    return 9\n",
        encoding="utf-8",
    )
    (source / "feature.py").write_text("def value():\n    return 5\n", encoding="utf-8")
    config = Path(".github/coverage-legacy.ini")
    (tmp_path / config.parent).mkdir()
    shutil.copyfile(ROOT / config, tmp_path / config)
    env = {**os.environ, "COVERAGE_FILE": str(tmp_path / ".coverage"),
           "PYTHONPATH": str(tmp_path), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}

    def run(command):
        return subprocess.run(
            [sys.executable, *command[1:]], cwd=tmp_path, env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )

    sample = tmp_path / "test_example.py"
    sample.write_text(
        "from src.core.audio_player import play\nfrom src.feature import value\n"
        "def test_value():\n    assert value() == 5 and play(True) == 7\n", encoding="utf-8",
    )
    measured = run(collect)
    assert measured.returncode == 0, measured.stdout + measured.stderr
    complete = run(full_report)
    assert complete.returncode == 0, complete.stdout + complete.stderr
    assert "src/core/audio_player.py" in complete.stdout.replace("\\", "/")
    total = next(line.split() for line in complete.stdout.splitlines() if line.startswith("TOTAL"))
    assert next(float(field[:-1]) for field in total if field.endswith("%")) == 75
    assert run(previous_gate).returncode == 0

    sample.write_text("def test_value():\n    assert False\n", encoding="utf-8")
    assert run(collect).returncode == 1
    assert run(previous_gate).returncode == 2

"""배포 채팅 스크립트를 Node의 테스트 DOM에서 실행한다."""

import json
from pathlib import Path
import subprocess


def run_dom_case(source, *options):
    completed = subprocess.run(
        ["node", str(Path(__file__).with_name("chat_dom_harness.js")), *options],
        input=source,
        capture_output=True,
        encoding="utf-8",
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)

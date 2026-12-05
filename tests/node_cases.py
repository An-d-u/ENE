"""Node 프로세스를 공유하고 각 웹 시나리오는 독립된 JS 문맥에서 실행한다."""

import atexit
import json
from pathlib import Path
import subprocess
from threading import Timer


_worker = None


def close_node_worker():
    global _worker
    if _worker is not None:
        process = _worker
        _worker = None
        process.kill()
        process.wait()
        try:
            process.stdin.close()
        finally:
            process.stdout.close()


atexit.register(close_node_worker)


def run_node_case(script=None, *, source=None, options=(), timeout=20):
    global _worker
    if _worker is None or _worker.poll() is not None:
        close_node_worker()
        _worker = subprocess.Popen(
            ["node", str(Path(__file__).with_name("node_cases.js"))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8",
        )
    timer = Timer(timeout, _worker.kill)
    timer.start()
    diagnostics = []
    try:
        _worker.stdin.write(json.dumps(dict(script=script, source=source, options=options)) + "\n")
        _worker.stdin.flush()
        for line in _worker.stdout:
            if line.startswith("ENE_CASE "):
                reply = json.loads(line.removeprefix("ENE_CASE "))
                if "error" in reply:
                    raise AssertionError(reply["error"])
                return reply["value"]
            diagnostics.append(line)
        close_node_worker()
        raise AssertionError(f"Node 검사 응답이 종료됐습니다 (제한 {timeout}초).\n" + "".join(diagnostics))
    finally:
        timer.cancel()
        timer.join()

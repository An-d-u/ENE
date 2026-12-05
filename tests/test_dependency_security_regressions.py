"""손상된 문서의 첨부 처리가 종료되는지 확인한다."""

from pathlib import Path
import subprocess
import sys

import pytest


def test_incomplete_pdf_attachment_returns_an_error_without_hanging():
    # GHSA-5849-834g-hvw5의 작은 합성 입력만 자식 프로세스에 전달한다.
    script = """
import base64
from src.core.chat_attachments import prepare_attachments

payload = b"%PDF-1.4\\nstartxref\\n28\\n%%EOF\\nxref\\n1 0\\nzzz"
encoded = base64.b64encode(payload).decode("ascii")
result = prepare_attachments([{
    "name": "synthetic-incomplete.pdf",
    "type": "application/pdf",
    "dataUrl": f"data:application/pdf;base64,{encoded}",
}])
assert len(result) == 1
assert result[0]["status"] == "error"
assert result[0]["error"]
"""
    try:
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("불완전한 PDF 첨부가 10초 안에 종료되지 않았습니다.")
    assert completed.returncode == 0, completed.stderr

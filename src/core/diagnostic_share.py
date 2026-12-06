"""원본 로그와 별도로, 공개를 허용한 값만 담은 진단 기록을 만든다."""

import json
from pathlib import Path
import re
import sys
from typing import Iterator

from .debug_logging import contains_log_credentials


# 플러그인이 추가한 임의의 공급자명은 공개하지 않는다.
_PUBLIC_PROVIDERS = {
    "llm": {"gemini", "openai", "anthropic", "openrouter", "deepseek", "ollama", "custom_api"},
    "tts": {"gpt_sovits_http", "genie_tts_http", "openai_audio_speech",
            "openai_compatible_audio_speech", "elevenlabs", "fish_audio"},
}
# 모델 별칭은 직접 입력할 수 있다. 주소와 파일 경로는 공유 대상에서 제외한다.
_MODEL_ADDRESS = re.compile(
    r"://|\\|[?&][^=&\s]+="
    r"|(?:^|[\s('\"\[])(?:/|[a-z]:/|~/|(?:https?|file|data|mailto):)"
    r"|(?:^|/)\.{1,2}(?:/|$)|@(?:[\w-]+\.)+[^\W\d_]{2,}\b",
    re.IGNORECASE,
)


def _error_category(code, error_type):
    if code == 429:
        return "rate_limit"
    if code in (401, 403):
        return "authorization"
    if code in (408, 504) or error_type in ("Timeout", "TimeoutError", "ReadTimeout", "ConnectTimeout"):
        return "timeout"
    if code is not None:
        return "http_error"
    if error_type in ("ConnectionError", "ClientConnectionError", "ClientConnectorError"):
        return "connection"
    return "other"


def _shareable_result(event) -> dict | None:
    if not isinstance(event, dict) or event.get("event") != "result":
        return None
    stage = event.get("stage")
    status = event.get("status")
    if stage not in ("llm", "tts") or status not in ("success", "error", "cancelled"):
        return None

    row = {"stage": stage, "status": status}
    provider = event.get("provider")
    if isinstance(provider, str) and provider in _PUBLIC_PROVIDERS[stage]:
        row["provider"] = provider
        model = event.get("model")
        if (isinstance(model, str) and model.strip() and model.isprintable()
                and not _MODEL_ADDRESS.search(model) and not contains_log_credentials(model)):
            row["model"] = model

    seconds = event.get("elapsed_seconds")
    if type(seconds) in (int, float) and 0 <= seconds <= sys.float_info.max:
        row["elapsed_seconds"] = round(seconds, 3)
    code = event.get("status_code")
    if type(code) is int and 100 <= code <= 599:
        row["status_code"] = code
    if status == "error":
        row["error_category"] = _error_category(row.get("status_code"), event.get("error_type"))
    return row


def diagnostic_records(path: Path) -> Iterator[dict | None]:
    """열었을 때의 파일 끝까지만 읽고, 한 줄씩 처리해 UI에 제어를 돌려준다."""
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        stream.seek(0)
        while stream.tell() < end:
            line = stream.readline(end - stream.tell())
            if not line:
                break
            try:
                row = _shareable_result(json.loads(line))
            except (ValueError, RecursionError):
                row = None
            yield row

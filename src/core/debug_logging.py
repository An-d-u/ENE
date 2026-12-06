"""사용자가 켠 동안에만 생성 요청과 원본 오류를 로컬 파일에 기록한다."""

from __future__ import annotations

from base64 import b64decode
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import datetime
from enum import Enum
import json
from pathlib import Path
import re
import sys
import threading
import time
import traceback
from urllib.parse import unquote, unquote_plus, urlsplit
from uuid import uuid4

from .app_paths import get_bundle_root


_lock = threading.RLock()
_enabled = False
_log_dir: Path | None = None
_generation = 0
_secrets: tuple[str, ...] = ()
_warned = False
_active_request = ContextVar("ene_debug_request", default=None)
_CREDENTIAL_NAME = (
    r"(?:authorization|proxy[-_]?authorization|(?:x[-_]?)?(?:goog[-_]?)?api[-_]?key|"
    r"password|(?:access[-_]?|refresh[-_]?)?token|(?:set[-_]?)?cookie)"
)
_CREDENTIAL_FIELD = re.compile(_CREDENTIAL_NAME, re.IGNORECASE)
_CREDENTIAL_REDACTION = "[인증 정보 삭제]"
_CREDENTIAL_ASSIGNMENT = re.compile(
    rf"""((?<![\w?&-]){_CREDENTIAL_NAME}["']?\s*[:=]\s*)(?:(?:Bearer|Basic)\s+)?"""
    r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|\[(?:인증 정보 삭제|…)\]|[^\s,;}]+)""",
    re.IGNORECASE,
)
_QUERY_KEY = rf"(?:key|{_CREDENTIAL_NAME})"
_QUERY_CREDENTIAL = re.compile(
    rf"""([?&]{_QUERY_KEY}=)[^&#\s<>'"\[\]{{}}]+|"""
    rf"""((?:%3f|%26){_QUERY_KEY}%3d)(?:(?!%26|%23)[^&#\s<>'"\[\]{{}}])+""", re.IGNORECASE,
)
_BASIC_CREDENTIAL = re.compile(r"\b(Basic\s+)([A-Za-z0-9+/]+={0,2})", re.IGNORECASE)
_LOCAL_DUMMY_KEYS = {"ollama", "none", "1"}
_CREDENTIAL_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:sk[-_]|hf_|gsk_|xai-|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{16,}"
    r"|AIza[A-Za-z0-9_-]{35}|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)


def get_debug_log_dir() -> Path:
    """패키지 임시 해제 폴더 대신 실행 파일이 놓인 폴더를 사용한다."""
    root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else get_bundle_root()
    return root / "log"


def _warn() -> None:
    global _warned
    if not _warned:
        _warned = True
        try:
            print("[디버그] 로그를 기록하지 못했습니다. log 폴더의 쓰기 권한과 디스크 공간을 확인하세요.")
        except Exception:
            pass


def _url_credentials(address) -> list[str]:
    if not isinstance(address, str):
        return []
    try:
        parts = urlsplit(address)
    except ValueError:
        return []
    values = []
    for field in parts.query.split("&"):
        name, _, raw = field.partition("=")
        name = unquote_plus(name)
        if raw and (name.lower() == "key" or _CREDENTIAL_FIELD.fullmatch(name)):
            values.extend((raw, unquote_plus(raw)))
    if parts.password:
        values.extend((parts.password, unquote(parts.password)))
    return values


def configure_debug_logging(settings, *, root: Path | None = None) -> None:
    """저장한 설정을 적용한다. 비활성화하면 진행 중 요청의 후속 기록도 멈춘다."""
    global _enabled, _log_dir, _generation, _secrets, _warned
    enabled = settings.get("debug_mode", False) is True
    directory = Path(root) / "log" if root is not None else get_debug_log_dir()
    secrets = []
    for key in ("llm_api_keys", "tts_api_keys", "embedding_api_keys", "web_search_api_keys",
                "custom_api_key_or_password", "gemini_api_key"):
        value = settings.get(key, {})
        values = value.values() if isinstance(value, dict) else (value,)
        secrets.extend(item.strip() for item in values if isinstance(item, str) and item.strip())
    secrets.extend(_url_credentials(settings.get("custom_api_url", "")))
    secrets.extend(_url_credentials(settings.get("tts_api_url", "")))
    for group in ("tts_provider_configs", "embedding_provider_configs"):
        configs = settings.get(group, {})
        if isinstance(configs, dict):
            for config in configs.values():
                if isinstance(config, dict):
                    secrets.extend(_url_credentials(config.get("api_url")))
    with _lock:
        if _enabled != enabled or _log_dir != directory:
            _generation += 1
        _enabled, _log_dir = enabled, directory
        _secrets = tuple(sorted(set(secrets), key=len, reverse=True))
        _warned = False
        if enabled:
            try:
                directory.mkdir(parents=True, exist_ok=True)
            except OSError:
                _warn()


def debug_logging_enabled() -> bool:
    return _enabled


def _mask_credentials(text, credentials, replacement, *, fields=False):
    # 원문에서 범위를 모아 한 번만 가린다. 키 일부가 먼저 지워져 나머지가 남지 않게 한다.
    spans = [m.span() for m in _CREDENTIAL_TOKEN.finditer(text)]
    for match in _QUERY_CREDENTIAL.finditer(text):
        spans.append((match.end(match.lastindex), match.end()))
    for match in re.finditer(r"(?i)\bBearer\s+([A-Za-z0-9._~+/:@%=-]+)", text):
        spans.append(match.span(1))
    for match in _BASIC_CREDENTIAL.finditer(text):
        # Basic으로 시작하는 설명이나 모델 별칭은 그대로 둔다.
        try:
            token = match[2]
            decoded = b64decode(token, validate=True)
            if b":" in decoded or token.endswith("=") or (decoded.isascii() and decoded.decode().isprintable()):
                spans.append(match.span(2))
        except ValueError:
            pass
    if fields:
        spans.extend((m.end(1), m.end()) for m in _CREDENTIAL_ASSIGNMENT.finditer(text))
    for secret in credentials:
        if not secret or secret not in text:
            continue
        pattern = re.escape(secret)
        if len(secret) < 8:
            # 더미 키와 같은 공급자명·모델 버전은 보존한다. 인증 필드와 헤더는 별도로 가린다.
            dummy = secret.casefold() in _LOCAL_DUMMY_KEYS
            if dummy and text == secret:
                continue
            letters = "A-Za-z0-9_./:@-" if dummy else "A-Za-z0-9_-"
            pattern = rf"(?<![{letters}]){pattern}(?![{letters}])"
        spans.extend(m.span() for m in re.finditer(pattern, text))
    if not spans:
        return text
    chunks, offset = [], 0
    for start, end in sorted(spans):
        if start >= offset:
            chunks.extend((text[offset:start], replacement))
        offset = max(offset, end)
    return "".join(chunks) + text[offset:]


def contains_log_credentials(text: str) -> bool:
    """기존 로그를 공유할 때도 설정된 키와 인증 표기를 다시 검사한다."""
    return (_CREDENTIAL_REDACTION in text or _CREDENTIAL_ASSIGNMENT.search(text) is not None
            or _mask_credentials(text, _secrets, "") != text)


def http_error_text_redactor(url, headers, images, sent_request):
    """실제 요청에 실린 인증 값과 이미지에 맞춰 응답 문자열을 가린다."""
    credentials = set(_secrets)
    for source in (headers or {}, getattr(sent_request, "headers", None) or {}):
        for name, value in source.items():
            if _CREDENTIAL_FIELD.fullmatch(name) and isinstance(value, str) and value:
                credentials.add(value)
                if name.lower() in {"authorization", "proxy-authorization"}:
                    scheme, _, token = value.partition(" ")
                    if token and scheme.lower() in {"bearer", "basic"}:
                        credentials.add(token.strip())
    for address in (url, getattr(sent_request, "url", "")):
        credentials.update(_url_credentials(address))
    ordered = sorted(credentials, key=len, reverse=True)

    def redact(text):
        text = _mask_credentials(text, ordered, "[…]", fields=True)
        text = re.sub(r"data:image/[\w.+-]+;base64,[A-Za-z0-9+/=_-]+", "[…]", text, flags=re.IGNORECASE)
        if not images:
            return text
        for image in images:
            text = text.replace(image, "[…]")

        def mask_fragment(match):
            token = match.group()
            return "[…]" if any(token in image for image in images) else token

        # URL-safe 조각을 먼저 찾고, 구분용 하이픈 뒤의 표준 Base64도 가린다.
        if "-" in text or "_" in text:
            text = re.sub(r"[A-Za-z0-9+/_-]{8,}={0,2}", mask_fragment, text)
        return re.sub(r"[A-Za-z0-9+/]{8,}={0,2}", mask_fragment, text)

    return redact


def redact_http_error_body(body, redact_text):
    """오류 JSON의 필드와 일반 텍스트 진단을 원래 형태로 읽을 수 있게 보존한다."""
    try:
        data = json.loads(body)
    except ValueError:
        return redact_text(body)
    cleaned = _clean(data, redact_text)
    return body if cleaned == data else json.dumps(cleaned, ensure_ascii=False)


def _clean(value, redact_text=None):
    """텍스트 전문은 유지하고 인증 정보와 바이너리만 제외한다."""
    if isinstance(value, str):
        if redact_text is not None:
            return redact_text(value)
        if value.startswith("data:") and ";base64," in value:
            return "[바이너리 첨부 생략]"
        return _mask_credentials(value, _secrets, _CREDENTIAL_REDACTION)
    if isinstance(value, bytes):
        return {"binary_omitted": True, "byte_count": len(value)}
    if isinstance(value, Enum):
        return _clean(value.value, redact_text)
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            key = str(key)
            name = redact_text(key) if redact_text else key
            if _CREDENTIAL_FIELD.fullmatch(key) and (redact_text is None or isinstance(item, str)):
                result[name] = _CREDENTIAL_REDACTION
            elif redact_text is None and name in {
                "error_message", "traceback", "original_error_message", "original_traceback",
            } and isinstance(item, str):
                result[name] = _mask_credentials(item, _secrets, _CREDENTIAL_REDACTION, fields=True)
            elif redact_text is None and (name in {"inline_data", "inlineData", "thought_signature", "thoughtSignature"}
                                          or (name == "data" and value.get("type") == "base64")):
                result[name] = "[바이너리 첨부 생략]"
            elif redact_text is None and name == "images":
                result[name] = {"binary_omitted": True, "count": len(item) if isinstance(item, list) else None}
            else:
                result[name] = _clean(item, redact_text)
        return result
    if isinstance(value, (list, tuple)):
        return [_clean(item, redact_text) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return _clean(dump(exclude_none=True), redact_text)
    return {"type": type(value).__name__}


def _write(event: dict, generation: int) -> None:
    with _lock:
        if not _enabled or _generation != generation or _log_dir is None:
            return
        try:
            now = datetime.now().astimezone()
            line = json.dumps(_clean({"timestamp": now.isoformat(), **event}), ensure_ascii=False)
            with (_log_dir / f"debug-{now:%Y-%m-%d}.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line + "\n")
        except Exception:
            # 저장 실패가 대화 실패로 전파되거나 오류 원문을 콘솔에 노출하지 않게 한다.
            _warn()


class debug_request:
    """한 번의 실제 생성 호출을 시작/완료 이벤트로 연결한다."""

    def __init__(self, stage: str, provider: str, model: str | None, request, *, bind_context=True):
        self.metadata = {"stage": stage, "provider": provider, "model": model}
        self.request = request
        self.details = {}
        self.generation = None
        self.token = None
        self.bind_context = bind_context

    def __enter__(self):
        with _lock:
            if not _enabled:
                return self
            self.generation = _generation
        self.metadata["request_id"] = uuid4().hex
        try:
            payload = self.request() if callable(self.request) else self.request
            _write({**self.metadata, "event": "request", "request": payload}, self.generation)
        except Exception:
            _warn()
        self.started = time.perf_counter()
        if self.bind_context:
            self.token = _active_request.set(self)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.generation is None:
            return False
        elapsed = time.perf_counter() - self.started
        if self.token is not None:
            _active_request.reset(self.token)
        result = {**self.metadata, "event": "result", "status": "success",
                  "elapsed_seconds": round(elapsed, 6), **self.details}
        if exc is not None:
            result.update(status="cancelled" if isinstance(exc, (GeneratorExit, KeyboardInterrupt))
                          or exc_type.__name__ == "CancelledError" else "error",
                          error_type=exc_type.__name__)
            try:
                result["error_message"] = str(exc)
                result["traceback"] = "".join(traceback.format_exception(exc_type, exc, tb))
            except Exception:
                pass
        _write(result, self.generation)
        return False


def record_debug_error(*, error_body: str | None = None, status_code: int | None = None,
                       exception: BaseException | None = None) -> None:
    """화면 표시용 오류로 변환하기 전 원문을 현재 호출에 첨부한다."""
    operation = _active_request.get()
    if operation is None:
        return
    operation.details["status"] = "error"
    if error_body is not None:
        operation.details["error_body"] = error_body
    if status_code is not None:
        operation.details["status_code"] = status_code
    if exception is not None:
        try:
            operation.details["original_error_message"] = str(exception)
            operation.details["original_traceback"] = "".join(traceback.format_exception(exception))
        except Exception:
            pass

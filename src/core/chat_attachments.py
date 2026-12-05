"""
채팅 첨부 파일 전처리 유틸리티.
이미지/문서 첨부를 분석하고 세션 프롬프트에 넣을 컨텍스트를 만든다.
"""

from __future__ import annotations

import base64
import codecs
import io
import math
from pathlib import Path
from typing import Iterable

try:
    import tiktoken
    import tiktoken_ext.openai_public  # noqa: F401
except ImportError:
    tiktoken = None
from PIL import Image

from ..ai.prompt_language import resolve_prompt_language


코드_데이터_MIME = {
    ".py": "text/x-python",
    ".json": "application/json",
    ".csv": "text/csv",
    ".log": "text/plain",
    ".js": "text/javascript",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".toml": "application/toml",
    ".xml": "application/xml",
    ".sql": "application/sql",
    ".html": "text/html",
    ".css": "text/css",
    **dict.fromkeys(
        (".ts", ".tsx", ".jsx", ".sh", ".bat", ".ini", ".c", ".cpp", ".h", ".rs", ".go", ".java"), "text/plain"
    ),
}
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
문서_MIME = {
    **코드_데이터_MIME,
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".pdf": "application/pdf",
    ".docx": DOCX_MIME,
}
삭제된_이미지_문구 = "[사진이 삭제되었습니다.]"


def _attachment_text_labels(language: str | None = None) -> dict[str, str]:
    resolved_language = resolve_prompt_language(language)
    return {
        "ko": {
            "file": "파일",
            "image": "이미지",
            "unnamed_document": "이름 없는 문서",
            "unnamed_image": "이미지",
            "deleted_image": 삭제된_이미지_문구,
        },
        "en": {
            "file": "File",
            "image": "Image",
            "unnamed_document": "Untitled document",
            "unnamed_image": "Image",
            "deleted_image": "[Image deleted.]",
        },
        "ja": {
            "file": "ファイル",
            "image": "画像",
            "unnamed_document": "名前のない文書",
            "unnamed_image": "画像",
            "deleted_image": "[画像は削除されました。]",
        },
    }[resolved_language]


def _parse_data_url(data_url: str, fallback_mime: str = "application/octet-stream") -> tuple[str, bytes]:
    raw = str(data_url or "").strip()
    if not raw:
        return fallback_mime, b""

    if "," not in raw:
        try:
            return fallback_mime, base64.b64decode(raw)
        except Exception:
            return fallback_mime, b""

    header, payload = raw.split(",", 1)
    mime_type = fallback_mime
    if header.startswith("data:"):
        header_type = header[5:].split(";", 1)[0].strip().lower()
        if header_type and header_type != "application/octet-stream":
            mime_type = header_type

    try:
        return mime_type, base64.b64decode(payload)
    except Exception:
        return mime_type, b""


def _decode_text_bytes(payload: bytes) -> str:
    if payload.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = payload.decode("utf-16")
    else:
        for encoding in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                text = payload.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = payload.decode("latin-1")

    if "\x00" in text or (
        text and not text.isspace()
        and not any(char.isprintable() and not char.isspace() for char in text)
    ):
        raise ValueError("텍스트 문서에서 바이너리 데이터를 발견했습니다.")
    return text


def _extract_pdf_text(payload: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("PDF 첨부를 읽으려면 pypdf 패키지가 필요합니다.") from exc

    reader = PdfReader(io.BytesIO(payload))
    pages: list[str] = []
    for index, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"[페이지 {index}]\n{text}")
    return "\n\n".join(pages).strip()


def _extract_docx_text(payload: bytes) -> str:
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("DOCX 첨부를 읽으려면 python-docx 패키지가 필요합니다.") from exc

    document = Document(io.BytesIO(payload))
    paragraphs = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    return "\n".join(paragraphs).strip()


def _guess_attachment_category(name: str, mime_type: str) -> str:
    suffix = Path(str(name or "")).suffix.lower()
    normalized = str(mime_type or "").split(";", 1)[0].strip().lower()
    if normalized.startswith("image/"):
        return "image"
    if suffix in 문서_MIME:
        return "document"
    if normalized.startswith("text/"):
        return "document"
    if normalized in {"application/json", "application/pdf", DOCX_MIME}:
        return "document"
    return "unsupported"


def _is_ready_attachment(item: dict) -> bool:
    return str((item or {}).get("status", "ready")).strip() == "ready"


def _estimate_text_tokens(text: str, model_name: str = "") -> int:
    content = str(text or "")
    if not content:
        return 0

    try:
        if tiktoken is None:
            raise RuntimeError("tiktoken 인코더를 사용할 수 없습니다.")
        if model_name:
            encoder = tiktoken.encoding_for_model(model_name)
        else:
            encoder = tiktoken.get_encoding("cl100k_base")
        return len(encoder.encode(content))
    except Exception:
        return max(1, math.ceil(len(content) / 4))


def _estimate_image_tokens(payload: bytes) -> tuple[int, int, int]:
    image = Image.open(io.BytesIO(payload))
    width, height = image.size
    tile_x = max(1, math.ceil(width / 512))
    tile_y = max(1, math.ceil(height / 512))
    token_estimate = max(256, tile_x * tile_y * 256)
    return token_estimate, width, height


def _extract_document_text(name: str, mime_type: str, payload: bytes) -> str:
    suffix = Path(str(name or "")).suffix.lower()
    if suffix in {".pdf", ".docx"}:
        mime_type = 문서_MIME[suffix]
    if mime_type == "application/pdf":
        return _extract_pdf_text(payload)
    if mime_type == DOCX_MIME:
        return _extract_docx_text(payload)
    text = _decode_text_bytes(payload)
    if suffix in 코드_데이터_MIME or mime_type in {"application/json", "text/json", "text/csv", "text/x-python"}:
        return text
    return text.strip()


def prepare_attachments(raw_attachments: Iterable[dict], model_name: str = "") -> list[dict]:
    """
    첨부 데이터를 분석해 UI/브리지에서 재사용 가능한 메타데이터로 변환한다.
    """
    prepared: list[dict] = []

    for item in raw_attachments or []:
        attachment_id = str((item or {}).get("id", "")).strip()
        name = str((item or {}).get("name", "")).strip() or "이름 없는 첨부"
        suffix = Path(name).suffix.lower()
        declared_type = str((item or {}).get("type") or "").split(";", 1)[0].strip().lower()
        if not declared_type or declared_type == "application/octet-stream":
            declared_type = 문서_MIME.get(suffix, "application/octet-stream")
        data_url = str((item or {}).get("dataUrl", "")).strip()
        mime_type, payload = _parse_data_url(data_url, fallback_mime=declared_type)
        # 운영체제가 TS를 동영상 등으로 보고해도 소스 파일은 텍스트로만 읽는다.
        mime_type = 코드_데이터_MIME.get(suffix, mime_type)
        category = _guess_attachment_category(name, mime_type)

        base_info = {
            "id": attachment_id,
            "name": name,
            "type": mime_type,
            "category": category,
            "dataUrl": data_url,
            "tokenEstimate": 0,
            "extractedText": "",
            "width": 0,
            "height": 0,
            "status": "ready",
            "error": "",
        }

        try:
            if category == "image":
                token_estimate, width, height = _estimate_image_tokens(payload)
                base_info["tokenEstimate"] = token_estimate
                base_info["width"] = width
                base_info["height"] = height
            elif category == "document":
                extracted_text = _extract_document_text(name, mime_type, payload)
                base_info["extractedText"] = extracted_text
                base_info["tokenEstimate"] = _estimate_text_tokens(extracted_text, model_name=model_name)
            else:
                raise ValueError(f"지원하지 않는 첨부 형식입니다: {name}")
        except Exception as exc:
            base_info["status"] = "error"
            base_info["error"] = str(exc)

        prepared.append(base_info)

    return prepared


def build_attachment_context_block(documents: Iterable[dict], language: str | None = None) -> str:
    """
    현재 세션에서 유지할 문서 첨부 컨텍스트를 구성한다.
    """
    deleted_images = []
    items = []
    for item in documents or []:
        if not _is_ready_attachment(item):
            continue
        category = str((item or {}).get("category", "")).strip()
        if category == "image" and item.get("deleted"):
            deleted_images.append(item)
            continue
        if category == "document":
            items.append(item)
            continue
        guessed = _guess_attachment_category(
            str((item or {}).get("name", "")),
            str((item or {}).get("type", "")),
        )
        if guessed == "document":
            items.append(item)
    if not items and not deleted_images:
        return ""

    resolved_language = resolve_prompt_language(language)
    attachment_labels = _attachment_text_labels(resolved_language)
    labels = {
        "ko": {
            "section": "현재 세션 첨부 자료",
            "deleted": "- 삭제된 이미지는 실제 이미지 대신 아래 문구만 참고해 주세요.",
            "docs": [
                "- 아래 문서들은 현재 대화 세션에서 계속 참고할 수 있는 자료입니다.",
                "- 파일명을 기준으로 구분해서 질문해 주세요.",
            ],
            "unnamed": "이름 없는 문서",
            "file": "파일",
            "type": "형식",
            "tokens": "추정 토큰",
            "empty": "문서에서 읽을 수 있는 텍스트를 찾지 못했습니다.",
        },
        "en": {
            "section": "Current Session Attachments",
            "deleted": "- Use the note below instead of the deleted image.",
            "docs": [
                "- The documents below remain available as reference material in the current conversation.",
                "- Ask by file name when distinguishing between them.",
            ],
            "unnamed": "Untitled document",
            "file": "File",
            "type": "Type",
            "tokens": "Estimated tokens",
            "empty": "No readable text was found in the document.",
        },
        "ja": {
            "section": "現在のセッション添付資料",
            "deleted": "- 削除された画像は実画像の代わりに以下の文言だけを参考にしてください。",
            "docs": [
                "- 以下の文書は現在の会話セッションで引き続き参照できる資料です。",
                "- ファイル名で区別して質問してください。",
            ],
            "unnamed": "名前のない文書",
            "file": "ファイル",
            "type": "形式",
            "tokens": "推定トークン",
            "empty": "文書から読めるテキストが見つかりませんでした。",
        },
    }[resolved_language]

    parts = [f"[{labels['section']}]"]

    if deleted_images:
        parts.append(labels["deleted"])
        for _ in deleted_images:
            parts.append(attachment_labels["deleted_image"])

    if items:
        parts.extend(labels["docs"])

    for item in items:
        name = str(item.get("name", "")).strip() or labels["unnamed"]
        mime_type = str(item.get("type", "")).strip() or "application/octet-stream"
        token_estimate = int(item.get("tokenEstimate", 0) or 0)
        extracted_text = str(item.get("extractedText", "") or "")
        parts.append(f"[{labels['file']}:{name}]")
        parts.append(f"- {labels['type']}: {mime_type}")
        parts.append(f"- {labels['tokens']}: {token_estimate}")
        parts.append(extracted_text or labels["empty"])

    return "\n".join(parts)


def build_general_chat_prompt(
    message: str,
    obsidian_context: str = "",
    attachment_context: str = "",
    language: str | None = None,
) -> str:
    """
    Obsidian 컨텍스트와 세션 첨부 자료를 함께 포함한 일반 채팅 프롬프트를 만든다.
    """
    sections: list[str] = []
    obs_context = str(obsidian_context or "").strip()
    attach_context = str(attachment_context or "")
    if obs_context:
        sections.append(obs_context)
    if attach_context.strip():
        sections.append(attach_context)
    resolved_language = resolve_prompt_language(language)
    message_label = {"ko": "사용자 메시지", "en": "User Message", "ja": "ユーザーメッセージ"}[resolved_language]
    sections.append(f"[{message_label}]\n{str(message or '').strip()}")
    return "\n\n".join(section for section in sections if section).strip()


def build_attachment_note(attachments: Iterable[dict], language: str | None = None) -> str:
    """
    대화 버퍼에 남길 첨부 요약 메모를 만든다.
    """
    labels = _attachment_text_labels(language)
    parts: list[str] = []
    for item in attachments or []:
        if not _is_ready_attachment(item):
            continue
        category = str((item or {}).get("category", "")).strip()
        name = str((item or {}).get("name", "")).strip()
        if category == "document":
            parts.append(f"{labels['file']}:{name or labels['unnamed_document']}")
            continue
        if category == "image":
            if bool((item or {}).get("deleted")):
                parts.append(labels["deleted_image"])
            else:
                parts.append(f"{labels['image']}:{name or labels['unnamed_image']}")

    if not parts:
        return ""
    return " [" + " | ".join(parts) + "]"

from __future__ import annotations

import base64
import io

from PIL import Image
import pytest

from src.core.chat_attachments import (
    build_attachment_context_block,
    build_attachment_note,
    build_general_chat_prompt,
    prepare_attachments,
)


def _make_data_url(mime_type: str, payload: bytes) -> str:
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


@pytest.mark.parametrize(("name", "mime_type"), [("notes.TXT", "text/plain"), ("notes.md", "")])
def test_plain_document_trims_outer_whitespace_and_estimates_tokens(name, mime_type):
    payload = "  첫 번째 줄\n두 번째 줄\n  ".encode("utf-8-sig")
    [prepared] = prepare_attachments([{
        "name": name,
        "type": mime_type,
        "dataUrl": _make_data_url(mime_type, payload),
    }])

    assert (prepared["category"], prepared["status"]) == ("document", "ready")
    assert prepared["extractedText"] == "첫 번째 줄\n두 번째 줄"
    assert prepared["tokenEstimate"] > 0


@pytest.mark.parametrize(("name", "declared_type", "wire_type", "encoding", "source"), [
    ("tiles.PY", "", "application/octet-stream", "utf-8-sig", "    면적 = 6  \n"),
    ("shapes.json", "application/octet-stream", "", "utf-8", '  { "폭": 3.0 }\n'),
    ("cells.CSV", "application/vnd.ms-excel", "application/vnd.ms-excel", "utf-16", " 너비,높이\r\n 2,3\r\n"),
    ("trace.LOG", "", "", "cp949", "\t시료 준비  \r\n"),
    ("palette.log", "text/plain", "text/plain", "latin-1", "\tcafé \x1b[32mOK\x1b[0m\r\n"),
    ("measurements", "application/json; charset=utf-8", "application/octet-stream", "utf-8", '  ["표본"]\n'),
    ("fragment", "text/x-python", "text/x-python", "utf-8", "    조각 = 3\n"),
    ("grid.TS", "video/mp2t", "video/mp2t", "utf-8", "\r\n\t도형 표본  \r\n"),
    ("tiles.XML", "image/svg+xml", "image/svg+xml", "utf-8", "  <tiles />\r\n"),
    ("blank.INI", "", "application/octet-stream", "utf-8", " \t\r\n"),
])
def test_code_and_data_files_keep_original_text_in_the_prompt(name, declared_type, wire_type, encoding, source):
    [prepared] = prepare_attachments([{
        "name": name,
        "type": declared_type,
        "dataUrl": _make_data_url(wire_type, source.encode(encoding)),
    }])

    assert (prepared["category"], prepared["status"]) == ("document", "ready")
    assert prepared["tokenEstimate"] > 0
    assert prepared["extractedText"] == source
    context = build_attachment_context_block([prepared], language="ko")
    prompt = build_general_chat_prompt("도형의 크기를 비교해 줘.", attachment_context=context, language="ko")
    assert name in prompt and f"\n{source}\n\n[사용자 메시지]" in prompt


@pytest.mark.parametrize(("name", "mime_type", "payload"), [
    ("values.json", "application/octet-stream", None),
    ("values.bin", "application/octet-stream", None),
    ("values.bin", "text/plain", None),
    ("trace.log", "text/plain", b"\x01\x02\x03"),
    ("tiles.TS", "video/mp2t", b"G\x00\x01\x02"),
    ("trace.log", "text/plain", "시료\x00기록".encode("utf-16")),
])
def test_binary_attachment_is_excluded_from_document_context(name, mime_type, payload):
    if payload is None:
        buffer = io.BytesIO()
        Image.new("RGB", (2, 3)).save(buffer, format="PNG")
        payload = buffer.getvalue()
    [prepared] = prepare_attachments([{
        "name": name,
        "dataUrl": _make_data_url(mime_type, payload),
    }])

    assert prepared["status"] == "error"
    assert prepared["error"]
    assert build_attachment_context_block([prepared]) == ""


def test_docx_extension_selects_document_reader_even_with_text_mime():
    from docx import Document

    buffer = io.BytesIO()
    docx = Document()
    docx.add_paragraph("합성 도형 자료")
    docx.save(buffer)
    [prepared] = prepare_attachments([{
        "name": "shape.DOCX", "dataUrl": _make_data_url("text/plain", buffer.getvalue()),
    }])
    assert prepared["status"] == "ready"
    assert prepared["extractedText"] == "합성 도형 자료"


def test_prepare_image_attachment_returns_dimension_based_token_estimate():
    image = Image.new("RGB", (640, 480), color="navy")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    attachments = [
        {
            "id": "img-1",
            "name": "참고이미지.png",
            "type": "image/png",
            "dataUrl": _make_data_url("image/png", buffer.getvalue()),
        }
    ]

    prepared = prepare_attachments(attachments)

    assert prepared[0]["category"] == "image"
    assert prepared[0]["tokenEstimate"] >= 256
    assert prepared[0]["width"] == 640
    assert prepared[0]["height"] == 480


def test_build_attachment_context_block_uses_file_names_for_follow_up_reference():
    context = build_attachment_context_block(
        [
            {
                "name": "회의록.pdf",
                "type": "application/pdf",
                "tokenEstimate": 321,
                "extractedText": "이번 주 일정은 수요일 회의입니다.",
            },
            {
                "name": "아이디어.md",
                "type": "text/markdown",
                "tokenEstimate": 128,
                "extractedText": "버전 1에서는 문서 첨부와 이미지 첨부를 함께 지원합니다.",
            },
        ]
    )

    assert "회의록.pdf" in context
    assert "아이디어.md" in context
    assert "이번 주 일정은 수요일 회의입니다." in context
    assert "버전 1에서는 문서 첨부와 이미지 첨부를 함께 지원합니다." in context


def test_build_general_chat_prompt_combines_obsidian_and_attachment_contexts():
    prompt = build_general_chat_prompt(
        "이 자료들 기준으로 일정만 정리해줘.",
        obsidian_context="[Obsidian 체크된 파일 본문]\n- 오늘 할 일",
        attachment_context="[현재 세션 첨부 자료]\n[파일:회의록.pdf]\n회의 내용",
    )

    assert "[Obsidian 체크된 파일 본문]" in prompt
    assert "[현재 세션 첨부 자료]" in prompt
    assert "[사용자 메시지]\n이 자료들 기준으로 일정만 정리해줘." in prompt


def test_general_chat_prompt_uses_selected_language():
    prompt = build_general_chat_prompt(
        "Use these notes.",
        attachment_context="[Current Session Attachments]\n[File:notes.pdf]\nBody",
        language="en",
    )

    assert "[User Message]\nUse these notes." in prompt


@pytest.mark.parametrize(("language", "section", "file_label", "image_label", "deleted", "empty"), [
    pytest.param(None, "현재 세션 첨부 자료", "파일", "이미지", "[사진이 삭제되었습니다.]",
                 "문서에서 읽을 수 있는 텍스트를 찾지 못했습니다.", id="ko-default"),
    pytest.param("en", "Current Session Attachments", "File", "Image", "[Image deleted.]",
                 "No readable text was found in the document.", id="en"),
    pytest.param("ja", "現在のセッション添付資料", "ファイル", "画像", "[画像は削除されました。]",
                 "文書から読めるテキストが見つかりませんでした。", id="ja"),
])
def test_attachment_context_and_note_localize_documents_and_images(
    language, section, file_label, image_label, deleted, empty,
):
    attachments = [
        {"name": "tiles.md", "category": "document", "extractedText": "사각형은 네 변을 가진다."},
        {"name": "blank.pdf", "category": "document", "extractedText": ""},
        {"name": "scene.png", "category": "image", "deleted": False},
        {"name": "removed.png", "category": "image", "deleted": True},
    ]
    note = build_attachment_note(attachments, language=language)
    context = build_attachment_context_block(attachments, language=language)

    expected = (f"{file_label}:tiles.md", f"{file_label}:blank.pdf", f"{image_label}:scene.png", deleted)
    assert all(label in note for label in expected)
    assert f"[{section}]" in context
    assert f"[{file_label}:tiles.md]" in context
    assert "사각형은 네 변을 가진다." in context
    assert f"[{file_label}:blank.pdf]" in context
    assert empty in context
    assert deleted in context
    assert "scene.png" not in context
    assert "removed.png" not in context
    if language in {"en", "ja"}:
        assert "[사진이 삭제되었습니다.]" not in context

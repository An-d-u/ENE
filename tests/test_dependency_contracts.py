"""실제 설치된 SDK와 코덱을 통한 ENE의 첨부 처리를 확인한다."""

from __future__ import annotations

import base64
import io

from google.genai import _transformers, types
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)
import pytest

from src.core.chat_attachments import prepare_attachments
from tests.gemini_structured_fixtures import valid_envelope_json


def test_gemini_length_retry_config_is_accepted_by_installed_sdk(gemini_harness):
    client = gemini_harness.client([
        gemini_harness.response('{"reply":"합성 미완성', finish_reason="MAX_TOKENS"),
        valid_envelope_json(reply="합성 검증 응답"),
    ], max_tokens=1024)
    client.model_name = "gemini-3-flash-preview"

    assert client.send_message("합성 자료를 설명하세요.")[0] == "합성 검증 응답"

    retry_config = gemini_harness.sdk.send_message_configs[-1]
    parsed = types.GenerateContentConfig.model_validate(retry_config)
    assert parsed.thinking_config.thinking_level == types.ThinkingLevel.LOW
    assert parsed.max_output_tokens == 8192
    assert len(gemini_harness.sdk.send_message_configs) == 2


@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "JPEG2000"])
def test_image_attachment_and_sdk_conversion_use_installed_codecs(image_format):
    # 외부 파일 대신 정상적인 작은 이미지를 생성해 실제 디코더를 거친다.
    payload = io.BytesIO()
    Image.new("RGB", (12, 8), color="navy").save(payload, format=image_format)
    encoded = base64.b64encode(payload.getvalue()).decode("ascii")
    prepared = prepare_attachments([{
        "name": "synthetic-image.bin",
        "type": "image/png",
        "dataUrl": f"data:image/png;base64,{encoded}",
    }])
    assert prepared[0]["width"] == 12
    assert prepared[0]["height"] == 8
    assert prepared[0]["status"] == "ready"

    with Image.open(io.BytesIO(payload.getvalue())) as image:
        blob = _transformers.pil_to_blob(image)
    assert blob.mime_type == "image/png"
    with Image.open(io.BytesIO(blob.data)) as converted:
        converted.load()
        assert converted.size == (12, 8)
        assert converted.format == "PNG"


@pytest.mark.parametrize(("with_cmap", "mime"), [
    (False, "application/pdf"), (True, "application/pdf"), (False, "text/plain"),
], ids=["base-font", "unicode-cmap", "incorrect-mime"])
def test_pdf_attachment_extracts_text_with_installed_reader(with_cmap, mime):
    # 폰트와 텍스트 스트림을 직접 만든 정상 PDF만 사용한다.
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    expected_text = "Synthetic document"
    if with_cmap:
        # 작은 합성 CMap으로 첫 글자만 그리스 문자로 바꿔 실제 매핑 경로를 확인한다.
        cmap = DecodedStreamObject()
        cmap.set_data(
            b"begincmap\n"
            b"1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
            b"1 beginbfchar\n<53> <03A3>\nendbfchar\nendcmap"
        )
        font[NameObject("/ToUnicode")] = cmap
        expected_text = "\u03a3ynthetic document"
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 100 Td (Synthetic document) Tj ET")
    page[NameObject("/Contents")] = stream
    payload = io.BytesIO()
    writer.write(payload)
    encoded = base64.b64encode(payload.getvalue()).decode("ascii")

    prepared = prepare_attachments([{
        "name": "synthetic.PDF",
        "type": mime,
        "dataUrl": f"data:{mime};base64,{encoded}",
    }])

    assert prepared[0]["status"] == "ready"
    assert expected_text in prepared[0]["extractedText"]

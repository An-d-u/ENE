"""공개 허용된 정지 사진 사본만 제한된 썸네일로 변환한다."""

import base64
from io import BytesIO

from PIL import Image

from .input_protocol import IMAGE_MIME_BY_FORMAT, UPLOAD_LIMITS
from .input_uploads import InputBudget, InputError, open_still_image


_FORMAT_BY_HEADER = {f"data:{mime};base64": fmt for fmt, mime in IMAGE_MIME_BY_FORMAT.items()}


def thumbnail(data_url, *, budget=None):
    if not isinstance(data_url, str) or len(data_url) > 4 * ((UPLOAD_LIMITS["image"] + 2) // 3) + 32:
        raise InputError("image_unavailable", 404)
    try:
        header, encoded = data_url.split(",", 1)
        expected = _FORMAT_BY_HEADER[header]
        raw = base64.b64decode(encoded, validate=True)
        with open_still_image(raw, "image", budget or InputBudget()) as source:
            if source.format != expected:
                raise ValueError()
            # 구형 앱도 읽을 수 있게 투명도를 담을 수 있는 PNG 또는 JPEG로 반환한다.
            format = "JPEG" if source.format == "JPEG" else "PNG"
            source.thumbnail((320, 320), Image.Resampling.LANCZOS)
            # 별도 픽셀 사본으로 EXIF·텍스트 청크를 전파하지 않는다.
            pixels = Image.new("RGBA" if format == "PNG" else "RGB", source.size)
            pixels.paste(source)
        try:
            while True:
                output = BytesIO()
                pixels.save(output, format, quality=85)
                body = output.getvalue()
                if len(body) <= 128 * 1024:
                    return body, "image/png" if format == "PNG" else "image/jpeg"
                pixels.thumbnail((max(1, pixels.width * 3 // 4), max(1, pixels.height * 3 // 4)), Image.Resampling.LANCZOS)
        finally:
            pixels.close()
    except InputError:
        raise
    except Exception:
        raise InputError("image_unavailable", 404) from None

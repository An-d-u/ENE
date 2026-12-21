"""사진과 PCM 입력의 목적별 계약. 바이너리는 이 봉투에 포함하지 않는다."""

from .protocol import MAX_TEXT_BYTES, ProtocolError, integer_value, text_value, uuid_value


UPLOAD_TYPES = frozenset({"input_reserve", "input_reserved", "input_cancel"})
IMAGE_TYPES = frozenset({"chat_images_send", "chat_images_request", "chat_images_state",
                         "chat_images_invalidated", "chat_images_limits_request", "chat_images_limits"})
STT_TYPES = frozenset({"stt_limits_request", "stt_limits", "stt_begin", "stt_ready",
                      "stt_transcribe", "stt_result", "stt_cancel"})
CAMERA_TYPES = frozenset({"camera_share", "camera_state", "camera_question", "camera_observation"})
UPLOAD_FEATURES = {"image": "chat_images_v1", "pcm": "stt_input_v1", "camera": "camera_v1"}
PCM_MAX_MS = 30_000
PCM_BYTES_PER_MS = 32  # 16kHz 모노 PCM16
MAX_IMAGE_COUNT = 4
MAX_IMAGE_EDGE = 4096
IMAGE_MIME_BY_FORMAT = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
UPLOAD_LIMITS = {"image": 10 * 1024 * 1024, "pcm": PCM_MAX_MS * PCM_BYTES_PER_MS, "camera": 1024 * 1024}
INPUT_TYPES = UPLOAD_TYPES | IMAGE_TYPES | STT_TYPES | CAMERA_TYPES
INPUT_FROM_PHONE = frozenset({"input_reserve", "input_cancel", "chat_images_send", "chat_images_request",
                             "chat_images_limits_request", "stt_limits_request", "stt_begin", "stt_transcribe", "stt_cancel",
                             "camera_share", "camera_question", "camera_observation"})


def input_feature(kind, body):
    if kind in IMAGE_TYPES:
        return "chat_images_v1"
    if kind in STT_TYPES:
        return "stt_input_v1"
    if kind in CAMERA_TYPES:
        return "camera_v1"
    return UPLOAD_FEATURES.get(body.get("purpose"))


def camera_frame_reference(value):
    from .extension_protocol import _choice, _digest, _object

    frame = _object(value)
    if set(frame) != {"upload_id", "sha256", "byte_length", "mime"}:
        raise ProtocolError()
    return dict(upload_id=uuid_value(frame["upload_id"]), sha256=_digest(frame["sha256"]),
                byte_length=integer_value(frame["byte_length"], 1, UPLOAD_LIMITS["camera"]),
                mime=_choice(frame["mime"], {"image/jpeg"}))


def normalize_input(kind, body):
    from .extension_protocol import _bool, _choice, _code, _digest, _object

    get = body.get
    result = {"conversation_id": uuid_value(get("conversation_id"))}
    if kind in UPLOAD_TYPES | {"stt_begin", "stt_ready", "stt_transcribe", "stt_result", "stt_cancel"}:
        result["command_id"] = uuid_value(get("command_id"))
    if kind in {"chat_images_request", "chat_images_state", "chat_images_limits_request", "chat_images_limits",
                "stt_limits_request", "stt_limits"}:
        result["query_id"] = uuid_value(get("query_id"))
    if kind in UPLOAD_TYPES:
        purpose = result["purpose"] = _choice(get("purpose"), UPLOAD_FEATURES)
        if kind == "input_reserve":
            length = result["byte_length"] = integer_value(get("byte_length"), 1, UPLOAD_LIMITS[purpose])
            if purpose == "camera":
                result["generation"] = integer_value(get("generation"), 1)
            if purpose == "pcm" and length % 2:
                raise ProtocolError()
            result["sha256"] = _digest(get("sha256"))
        else:
            result["upload_id"] = uuid_value(get("upload_id"))
    elif kind in CAMERA_TYPES:
        result["generation"] = integer_value(get("generation"), 1)
        if kind == "camera_share":
            result.update(lens=_choice(get("lens"), {"front", "back"}), question=_bool(get("question")),
                          observe=_bool(get("observe")))
        elif kind == "camera_state":
            result.update(available=_bool(get("available")), observe_allowed=_bool(get("observe_allowed")),
                          model=text_value(get("model"), max_bytes=256), remote=_bool(get("remote")))
            if result["observe_allowed"] and not result["available"]:
                raise ProtocolError()
        else:
            result["frame"] = camera_frame_reference(get("frame"))
            if kind == "camera_question":
                result.update(request_id=uuid_value(get("request_id")),
                              text=text_value(get("text"), max_bytes=MAX_TEXT_BYTES, limit_code="text_too_large", nonblank=True))
    elif kind == "chat_images_send":
        result.update(request_id=uuid_value(get("request_id")), text=text_value(get("text"), max_bytes=MAX_TEXT_BYTES, limit_code="text_too_large"))
        images = get("images")
        if not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGE_COUNT:
            raise ProtocolError()
        result["images"] = []
        for item in images:
            item = _object(item)
            result["images"].append({
                "upload_id": uuid_value(item.get("upload_id")), "sha256": _digest(item.get("sha256")),
                "byte_length": integer_value(item.get("byte_length"), 1, UPLOAD_LIMITS["image"]),
                "mime": _choice(item.get("mime"), IMAGE_MIME_BY_FORMAT.values()),
            })
        if len({item["upload_id"] for item in result["images"]}) != len(images):
            raise ProtocolError()
    elif kind in {"chat_images_request", "chat_images_state", "chat_images_invalidated"}:
        result["message_id"] = uuid_value(get("message_id"))
        if kind != "chat_images_invalidated":
            result["conversation_revision"] = integer_value(get("conversation_revision"))
        if kind != "chat_images_request":
            result["attachment_revision"] = integer_value(get("attachment_revision"))
        if kind == "chat_images_state":
            images = get("images")
            if not isinstance(images, list) or len(images) > MAX_IMAGE_COUNT:
                raise ProtocolError()
            result["images"] = []
            for item in images:
                item = _object(item)
                result["images"].append({
                    "id": uuid_value(item.get("id")), "width": integer_value(item.get("width"), 1, MAX_IMAGE_EDGE),
                    "height": integer_value(item.get("height"), 1, MAX_IMAGE_EDGE),
                    "mime": _choice(item.get("mime"), IMAGE_MIME_BY_FORMAT.values()),
                })
            if len({item["id"] for item in result["images"]}) != len(images):
                raise ProtocolError()
    elif kind in {"stt_limits", "stt_ready"}:
        minimum = result["min_ms"] = integer_value(get("min_ms"), 0, PCM_MAX_MS)
        result["max_ms"] = integer_value(get("max_ms"), max(1, minimum), PCM_MAX_MS)
        if kind == "stt_limits":
            for name, value in (("sample_rate", 16000), ("channels", 1), ("sample_width", 2)):
                result[name] = integer_value(get(name), value, value)
    elif kind == "stt_transcribe":
        result.update(upload_id=uuid_value(get("upload_id")), sha256=_digest(get("sha256")),
                      byte_length=integer_value(get("byte_length"), 2, UPLOAD_LIMITS["pcm"]))
        if result["byte_length"] % 2:
            raise ProtocolError()
    elif kind == "stt_result":
        status = result["status"] = _choice(get("status"), {"complete", "failed", "cancelled"})
        value = result["text"] = text_value(get("text"), max_bytes=MAX_TEXT_BYTES, limit_code="text_too_large")
        result["reason"] = _code(get("reason"))
        if (status == "complete" and not value.strip()) or (status != "complete" and value):
            raise ProtocolError()
    if kind in {"chat_images_limits", "stt_limits"}:
        result.update(allowed=_bool(get("allowed")), reason=_code(get("reason")))
        if result["allowed"] != (result["reason"] == "ready"):
            raise ProtocolError()
        if kind == "chat_images_limits":
            result["max_count"] = integer_value(get("max_count"), MAX_IMAGE_COUNT, MAX_IMAGE_COUNT)
    return result

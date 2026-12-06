"""현재 연결이 예약한 입력만 보관한다. 검증된 입력은 Qt에서 한 번 원자 이전한다."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import re
import threading
import time
from uuid import uuid4

from PIL import Image

from .input_protocol import IMAGE_MIME_BY_FORMAT, MAX_IMAGE_COUNT, MAX_IMAGE_EDGE, UPLOAD_LIMITS
from .protocol import ProtocolError, uuid_value


IMAGE_BYTES = UPLOAD_LIMITS["image"]
PCM_BYTES = UPLOAD_LIMITS["pcm"]
TOTAL_BYTES = MAX_IMAGE_COUNT * IMAGE_BYTES + PCM_BYTES
TOTAL_DECODE_PIXELS = MAX_IMAGE_EDGE ** 2
DECODE_WAIT_SECONDS = 1.0
UPLOAD_TTL = 120


class InputError(ValueError):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)


class DecodeBusy(InputError):
    """유효한 입력이 다른 디코더의 픽셀 반환을 기다리다 기한을 넘겼다."""

    def __init__(self):
        super().__init__("input_limit", 429)


@dataclass(frozen=True, repr=False)
class VerifiedInput:
    body: bytes
    sha256: str
    mime: str
    width: int = 0
    height: int = 0

    @property
    def byte_length(self):
        return len(self.body)


def _webp_canvas_size(body):
    """WebP 디코더가 캔버스를 할당하기 전에 세 가지 표준 헤더에서 크기만 읽는다."""
    chunk = body[12:16]
    if chunk == b"VP8X" and len(body) >= 30:
        return int.from_bytes(body[24:27], "little") + 1, int.from_bytes(body[27:30], "little") + 1
    if chunk == b"VP8L" and len(body) >= 25 and body[20] == 0x2F:
        bits = int.from_bytes(body[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8 " and len(body) >= 30 and body[23:26] == bytes.fromhex("9d012a"):
        return int.from_bytes(body[26:28], "little") & 0x3FFF, int.from_bytes(body[28:30], "little") & 0x3FFF
    raise ValueError()


@contextmanager
def open_still_image(body, purpose, budget):
    if not 0 < len(body) <= UPLOAD_LIMITS[purpose]:
        raise ValueError()
    with ExitStack() as resources:
        header = None
        if purpose == "image" and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
            fmt, size = "WEBP", _webp_canvas_size(body)
        else:
            formats = ("JPEG",) if purpose == "camera" else ("JPEG", "PNG")
            header = resources.enter_context(Image.open(BytesIO(body), formats=formats))
            if header.format not in formats or getattr(header, "n_frames", 1) != 1:
                raise ValueError()
            fmt, size = header.format, header.size
        long_edge, short_edge = (1280, 720) if purpose == "camera" else (MAX_IMAGE_EDGE, MAX_IMAGE_EDGE)
        if not 0 < min(size) <= short_edge or max(size) > long_edge:
            raise ValueError()
        resources.enter_context(budget.decoding(size[0] * size[1]))
        if header is not None:
            header.verify()
        with Image.open(BytesIO(body), formats=(fmt,)) as image:
            if image.size != size or getattr(image, "n_frames", 1) != 1:
                raise ValueError()
            yield image


def verify_input(body, purpose, expected_hash, *, budget=None):
    if sha256(body).hexdigest() != expected_hash:
        raise InputError("upload_mismatch")
    if purpose == "pcm":
        if not 0 < len(body) <= PCM_BYTES or len(body) % 2:
            raise InputError("invalid_audio")
        return VerifiedInput(body, expected_hash, "audio/pcm")
    if purpose not in {"image", "camera"}:
        raise InputError("invalid_image")
    try:
        with open_still_image(body, purpose, budget or InputBudget()) as image:
            image.load()
            return VerifiedInput(body, expected_hash, IMAGE_MIME_BY_FORMAT[image.format], *image.size)
    except InputError:
        raise
    except Exception:
        raise InputError("invalid_image") from None


class InputBudget:
    """이전 연결의 검증 worker가 끝나기 전에도 전체 예약량 상한을 유지한다."""

    def __init__(self):
        self._lock = threading.Condition()
        self._bytes = 0
        self._pixels = 0

    @contextmanager
    def decoding(self, pixels):
        with self._lock:
            if not 0 < pixels <= TOTAL_DECODE_PIXELS:
                raise InputError("input_limit", 429)
            if not self._lock.wait_for(lambda: pixels <= TOTAL_DECODE_PIXELS - self._pixels, DECODE_WAIT_SECONDS):
                raise DecodeBusy()
            self._pixels += pixels
        try:
            yield
        finally:
            with self._lock:
                self._pixels -= pixels
                self._lock.notify_all()

    def acquire(self, size):
        with self._lock:
            if self._bytes + size > TOTAL_BYTES:
                raise InputError("input_limit", 429)
            self._bytes += size

    def release(self, size):
        with self._lock:
            self._bytes -= size


@dataclass(repr=False)
class _Slot:
    command_id: str
    purpose: str
    length: int
    digest: str
    expires: float
    observation_epoch: int | None = None
    buffer: BytesIO | None = field(default=None)
    received: int = 0
    pending_body: bytes | None = None
    verified: VerifiedInput | None = None
    validating: bool = False
    removed: bool = False


class UploadStore:
    def __init__(self, context, *, clock=time.monotonic, budget=None):
        self.context = context
        self._clock = clock
        self.budget = budget or InputBudget()
        self._lock = threading.RLock()
        self._slots = {}
        self._active = None
        self._closed = False
        self._camera_generation = 0
        self._camera_requested = frozenset()
        self._camera_modes = frozenset()
        self._observation_epoch = 0

    @property
    def reserved_bytes(self):
        with self._lock:
            self._expire()
            return sum(slot.length for slot in self._slots.values())

    def _check(self, context):
        if self._closed or context != self.context:
            raise InputError("stale_extension", 409)
        self._expire()

    def _expire(self):
        for key, slot in tuple(self._slots.items()):
            if self._clock() >= slot.expires:
                self._discard(key)

    def _discard(self, key):
        slot = self._slots.pop(key, None)
        if slot is None:
            return
        slot.removed = True
        if self._active == key:
            self._active = None
        if slot.buffer is not None:
            slot.buffer.close()
            slot.buffer = None
        slot.verified = slot.pending_body = None
        # 검증 중인 바이트는 worker가 실제로 끝날 때 예산을 반환한다.
        if not slot.validating:
            self.budget.release(slot.length)

    def _slot(self, context, key):
        self._check(context)
        slot = self._slots.get(key)
        if slot is None:
            raise InputError("upload_not_found", 404)
        return slot

    def configure_camera(self, context, generation, *, question, observe, admitted=True):
        """렌즈나 공유 모드를 바꾸면 이전 수신·검증·전송 권한을 함께 폐기한다."""
        with self._lock:
            self._check(context)
            if type(generation) is not int or generation <= self._camera_generation:
                raise InputError("stale_extension", 409)
            self._camera_requested = self._camera_modes = frozenset()
            self._discard_camera_slots()
            if admitted:
                # 제한 중에도 이전 프레임은 폐기한다. 거절된 새 세대는 다시 시도할 수 있다.
                self._camera_generation = generation
                self._camera_requested = frozenset(mode for mode, enabled in (("question", question), ("observe", observe))
                                                   if enabled)

    def _discard_camera_slots(self):
        for key, slot in tuple(self._slots.items()):
            if slot.purpose == "camera":
                self._discard(key)

    def camera_availability(self, context, generation, *, available, observe_allowed):
        """모델과 관찰 기기가 바뀌면 이전 권한으로 예약한 장면을 재사용하지 않는다."""
        with self._lock:
            if self._closed or self.context != context or self._camera_generation != generation:
                return
            if not available:
                # 모델 교체 뒤에는 새 공유 동작만 카메라를 다시 허용한다.
                self._camera_requested = frozenset()
            allowed = self._camera_requested
            if not observe_allowed:
                allowed = allowed - {"observe"}
            if ("observe" in allowed) != ("observe" in self._camera_modes):
                self._observation_epoch += 1
            self._camera_modes = allowed
            if not allowed:
                self._discard_camera_slots()

    def camera_current(self, context, generation, mode):
        with self._lock:
            return (not self._closed and self.context == context and self._camera_generation == generation
                    and mode in self._camera_modes)

    def _require_camera(self, generation):
        if not self._camera_modes or type(generation) is not int or generation != self._camera_generation:
            raise InputError("stale_extension", 409)

    def reserve(self, context, command_id, purpose, byte_length, digest, *, generation=None):
        with self._lock:
            self._check(context)
            try:
                uuid_value(command_id)
            except ProtocolError:
                raise InputError("invalid_request") from None
            if purpose == "camera":
                self._require_camera(generation)
            limit = UPLOAD_LIMITS.get(purpose, 0)
            if (type(byte_length) is not int or not 0 < byte_length <= limit
                    or (purpose == "pcm" and byte_length % 2)
                    or not isinstance(digest, str) or re.fullmatch("[a-f0-9]{64}", digest) is None):
                raise InputError("invalid_request")
            for key, slot in self._slots.items():
                if slot.command_id == command_id:
                    if (slot.purpose, slot.length, slot.digest) != (purpose, byte_length, digest):
                        raise InputError("request_conflict", 409)
                    return key
            if sum(slot.purpose == purpose for slot in self._slots.values()) >= (MAX_IMAGE_COUNT if purpose == "image" else 1):
                raise InputError("input_limit", 429)
            self.budget.acquire(byte_length)
            key = str(uuid4())
            epoch = self._observation_epoch if purpose == "camera" and "observe" in self._camera_modes else None
            self._slots[key] = _Slot(command_id, purpose, byte_length, digest, self._clock() + UPLOAD_TTL,
                                     observation_epoch=epoch)
            return key

    def purpose(self, context, key):
        with self._lock:
            return self._slot(context, key).purpose

    def begin(self, context, key, length):
        with self._lock:
            slot = self._slot(context, key)
            if type(length) is not int or length != slot.length:
                raise InputError("upload_mismatch")
            if self._active is not None:
                raise InputError("upload_busy", 409)
            if slot.buffer is not None or slot.verified is not None or slot.validating:
                raise InputError("upload_already_received", 409)
            self._active = key
            slot.pending_body = None
            slot.received = 0
            slot.buffer = BytesIO()

    def append(self, context, key, chunk):
        with self._lock:
            slot = self._slot(context, key)
            if self._active != key or slot.buffer is None:
                raise InputError("upload_not_ready", 409)
            if slot.received + len(chunk) > slot.length:
                self._discard(key)
                raise InputError("upload_mismatch")
            slot.buffer.write(chunk)
            slot.received += len(chunk)

    def finish(self, context, key):
        with self._lock:
            slot = self._slot(context, key)
            if slot.pending_body is not None and self._active is None and not slot.validating:
                body, slot.pending_body = slot.pending_body, None
                self._active = key
            else:
                if self._active != key or slot.buffer is None:
                    raise InputError("upload_not_ready", 409)
                if slot.received != slot.length:
                    self._discard(key)
                    raise InputError("upload_mismatch")
                body = slot.buffer.getvalue()
                slot.buffer.close()
                slot.buffer = None
            slot.validating = True
        try:
            verified = verify_input(body, slot.purpose, slot.digest, budget=self.budget)
            with self._lock:
                self._slot(context, key)
                if slot.removed:
                    raise InputError("upload_not_found", 404)
                slot.verified = verified
                self._active = None
        except DecodeBusy:
            with self._lock:
                self._slot(context, key)
                slot.pending_body = body
                self._active = None
            raise
        except BaseException:
            with self._lock:
                self._discard(key)
            raise
        finally:
            with self._lock:
                slot.validating = False
                if slot.removed:
                    self.budget.release(slot.length)

    def claim(self, context, descriptors, purpose, *, generation=None, mode="question"):
        with self._lock:
            self._check(context)
            if purpose == "camera":
                self._require_camera(generation)
                if mode not in self._camera_modes:
                    raise InputError("stale_extension", 409)
            limit = MAX_IMAGE_COUNT if purpose == "image" else 1
            if not 1 <= len(descriptors) <= limit:
                raise InputError("invalid_request")
            keys = [item["upload_id"] for item in descriptors]
            if len(set(keys)) != len(keys):
                raise InputError("upload_mismatch")
            result = []
            for key, declared in zip(keys, descriptors):
                slot = self._slot(context, key)
                if purpose == "camera" and mode == "observe" and slot.observation_epoch != self._observation_epoch:
                    raise InputError("stale_extension", 409)
                item = slot.verified
                if item is None:
                    raise InputError("upload_not_ready", 409)
                if slot.purpose != purpose or (item.sha256, item.byte_length, item.mime) != (
                        declared["sha256"], declared["byte_length"], declared["mime"]):
                    raise InputError("upload_mismatch")
                result.append(item)
            for key in keys:
                self._discard(key)
            return tuple(result)

    def discard_rejected(self, context, purpose, ref, *, generation=None):
        """지금 거절된 입력과 일치하는 완료 슬롯만 반환한다."""
        key = ref["upload_id"]
        with self._lock:
            slot = self._slots.get(key)
            if (self.context != context or slot is None or slot.verified is None or slot.purpose != purpose
                    or slot.length != ref["byte_length"] or slot.digest != ref["sha256"]
                    or ("mime" in ref and slot.verified.mime != ref["mime"])
                    or (purpose == "camera" and self._camera_generation != generation)):
                return
            self._discard(key)

    def cancel(self, context, key):
        with self._lock:
            self._check(context)
            self._discard(key)

    def reset(self, context):
        with self._lock:
            for key in tuple(self._slots):
                self._discard(key)
            self.context = context
            self._camera_generation = 0
            self._camera_requested = frozenset()
            self._camera_modes = frozenset()

    def close(self):
        with self._lock:
            self._closed = True
            self.reset(self.context)

    def expire(self):
        with self._lock:
            self._expire()

"""실제 사진 대신 생성한 단색 픽셀로 업로드 소유권과 상한을 검사한다."""

import importlib
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from threading import Event

from PIL import Image, PngImagePlugin, WebPImagePlugin
import pytest

from src.core.companion.extension_protocol import ExtensionContext
from tests.companion_helpers import sample_id


SCOPE = ExtensionContext(1, sample_id(1), sample_id(2), sample_id(3))


def api():
    module = "src.core.companion.input_uploads"
    assert importlib.util.find_spec(module) is not None, "제한된 입력 업로드 저장소가 필요하다"
    return importlib.import_module(module)


def picture(size=(16, 12), format="PNG", **options):
    output = BytesIO()
    Image.new("RGB", size, (20, 40, 80)).save(output, format, **options)
    return output.getvalue()


def reserve(store, data, number=10, purpose="image"):
    return store.reserve(SCOPE, sample_id(number), purpose, len(data), sha256(data).hexdigest())


def ready(store, data, number=10, purpose="image"):
    key = reserve(store, data, number, purpose)
    store.begin(SCOPE, key, len(data))
    store.append(SCOPE, key, data)
    store.finish(SCOPE, key)
    return key


def descriptor(key, data, mime="image/png"):
    return dict(upload_id=key, byte_length=len(data), sha256=sha256(data).hexdigest(), mime=mime)


def test_reservation_is_idempotent_but_conflicting_body_is_not():
    mod = api()
    store = mod.UploadStore(SCOPE)
    data = picture()
    assert reserve(store, data) == reserve(store, data)
    with pytest.raises(mod.InputError, match="request_conflict"):
        reserve(store, b"different")
    assert store.reserved_bytes == len(data)


def test_only_complete_validated_images_can_be_claimed_once():
    mod = api()
    store = mod.UploadStore(SCOPE)
    data = picture()
    key = reserve(store, data)
    with pytest.raises(mod.InputError, match="upload_not_ready"):
        store.claim(SCOPE, [descriptor(key, data)], "image")
    store.begin(SCOPE, key, len(data))
    for offset in range(0, len(data), 7):
        store.append(SCOPE, key, data[offset:offset + 7])
    store.finish(SCOPE, key)
    result = store.claim(SCOPE, [descriptor(key, data)], "image")
    assert [(item.width, item.height, item.mime, item.body) for item in result] == [(16, 12, "image/png", data)]
    assert store.reserved_bytes == 0
    store.close()
    assert result[0].body == data
    with pytest.raises(mod.InputError):
        store.claim(SCOPE, [descriptor(key, data)], "image")


def test_claim_is_atomic_and_checks_ordered_descriptors():
    mod = api()
    store = mod.UploadStore(SCOPE)
    first, second = picture(), picture((12, 16))
    a, b = ready(store, first), ready(store, second, 11)
    bad = descriptor(b, second) | {"mime": "image/jpeg"}
    with pytest.raises(mod.InputError, match="upload_mismatch"):
        store.claim(SCOPE, [descriptor(a, first), bad], "image")
    result = store.claim(SCOPE, [descriptor(b, second), descriptor(a, first)], "image")
    assert [item.body for item in result] == [second, first]


@pytest.mark.parametrize("change", [dict(registration_generation=2), dict(server_epoch=sample_id(4)),
                                   dict(connection_generation=sample_id(4)), dict(conversation_id=sample_id(4))])
def test_scope_checked_at_every_boundary(change):
    mod = api()
    store = mod.UploadStore(SCOPE)
    data = picture()
    key = reserve(store, data)
    other = replace(SCOPE, **change)
    for operation in (lambda: store.begin(other, key, len(data)), lambda: store.append(other, key, data),
                      lambda: store.finish(other, key), lambda: store.claim(other, [descriptor(key, data)], "image"),
                      lambda: store.cancel(other, key)):
        with pytest.raises(mod.InputError, match="stale_extension"):
            operation()
    assert store.reserved_bytes == len(data)


def test_single_receiver_and_bounded_slot_counts():
    mod = api()
    store = mod.UploadStore(SCOPE)
    data = picture()
    keys = [reserve(store, data, number) for number in range(10, 14)]
    with pytest.raises(mod.InputError, match="input_limit"):
        reserve(store, data, 15)
    pcm = reserve(store, b"\0\0", 20, "pcm")
    with pytest.raises(mod.InputError, match="input_limit"):
        reserve(store, b"\0\0", 21, "pcm")
    store.begin(SCOPE, keys[0], len(data))
    with pytest.raises(mod.InputError, match="upload_busy"):
        store.begin(SCOPE, pcm, 2)
    store.cancel(SCOPE, keys[0])
    store.begin(SCOPE, pcm, 2)


@pytest.mark.parametrize("purpose,length", [("image", 0), ("image", 10 * 1024**2 + 1), ("pcm", 960001), ("pcm", 3)])
def test_rejects_bad_declared_lengths_before_reserving(purpose, length):
    mod = api()
    store = mod.UploadStore(SCOPE)
    with pytest.raises(mod.InputError):
        store.reserve(SCOPE, sample_id(10), purpose, length, "0" * 64)
    assert store.reserved_bytes == 0


@pytest.mark.parametrize("mode", ["short", "long", "hash", "garbage", "oversized_pixels", "animated", "animated_webp"])
def test_failed_input_is_disposed(mode):
    mod = api()
    store = mod.UploadStore(SCOPE)
    data = picture((4097, 1)) if mode == "oversized_pixels" else picture()
    if mode in {"animated", "animated_webp"}:
        output = BytesIO()
        first = Image.new("RGB", (2, 2), "blue")
        first.save(output, "WEBP" if mode == "animated_webp" else "PNG", save_all=True, append_images=[Image.new("RGB", (2, 2), "red")])
        data = output.getvalue()
    if mode == "garbage":
        data = b"not an image"
    key = reserve(store, data)
    store.begin(SCOPE, key, len(data))
    payload = data[:-1] if mode == "short" else data + b"x" if mode == "long" else bytes(len(data)) if mode == "hash" else data
    with pytest.raises(mod.InputError):
        store.append(SCOPE, key, payload)
        store.finish(SCOPE, key)
    assert store.reserved_bytes == 0


def test_shared_byte_budget_accepts_four_full_photos_and_pcm_then_releases():
    mod = api()
    budget = mod.InputBudget()
    store = mod.UploadStore(SCOPE, budget=budget)
    other = mod.UploadStore(replace(SCOPE, connection_generation=sample_id(4)), budget=budget)
    limit = 10 * 1024**2
    digest = "b" * 64
    keys = [store.reserve(SCOPE, sample_id(n), "image", limit, digest) for n in range(10, 14)]
    store.reserve(SCOPE, sample_id(15), "pcm", 960000, digest)
    assert store.reserved_bytes == 4 * limit + 960000
    with pytest.raises(mod.InputError, match="input_limit"):
        other.reserve(other.context, sample_id(16), "image", 1, digest)
    store.cancel(SCOPE, keys[0])
    other.reserve(other.context, sample_id(16), "image", limit, digest)
    store.close()
    other.close()


def test_disconnected_decoder_holds_actual_pixel_and_byte_budgets_until_finished(monkeypatch):
    mod = api()
    budget = mod.InputBudget()
    monkeypatch.setattr(mod, "DECODE_WAIT_SECONDS", 0)
    first = mod.UploadStore(SCOPE, budget=budget)
    second = mod.UploadStore(SCOPE, budget=budget)
    size = (32, 24)
    old, normal, small = picture(size), picture((20, 16)), picture((8, 8))
    monkeypatch.setattr(mod, "TOTAL_DECODE_PIXELS", 32 * 24 + 8 * 8)
    monkeypatch.setattr(mod, "TOTAL_BYTES", len(old) + len(normal) + len(small))
    entered, resume = Event(), Event()
    load = PngImagePlugin.PngImageFile.load

    def delayed(image):
        if image.size == size:
            entered.set()
            assert resume.wait(5)
        return load(image)

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", delayed)
    key = reserve(first, old)
    first.begin(SCOPE, key, len(old))
    first.append(SCOPE, key, old)
    with ThreadPoolExecutor(max_workers=1) as workers:
        finished = workers.submit(first.finish, SCOPE, key)
        try:
            assert entered.wait(5)
            first.close()
            with pytest.raises(mod.InputError, match="input_limit"):
                second.reserve(SCOPE, sample_id(22), "image", len(normal) + len(small) + 1, "b" * 64)
            with pytest.raises(mod.InputError, match="input_limit"):
                ready(second, normal)
            assert second.reserved_bytes == len(normal)
            pending = reserve(second, normal)
            with pytest.raises(mod.InputError, match="upload_not_ready"):
                second.claim(SCOPE, [descriptor(pending, normal)], "image")
            small_key = ready(second, small, 11)
            second.claim(SCOPE, [descriptor(small_key, small)], "image")
        finally:
            resume.set()
        with pytest.raises(mod.InputError, match="stale_extension"):
            finished.result()
    second.finish(SCOPE, pending)
    second.claim(SCOPE, [descriptor(pending, normal)], "image")
    assert second.reserved_bytes == 0


@pytest.mark.parametrize("options", [{}, {"lossless": True}, {"xmp": b"<synthetic/>"}], ids=["lossy", "lossless", "extended"])
def test_webp_canvas_is_charged_before_open_for_upload_and_thumbnail(monkeypatch, options):
    from src.core.companion.image_thumbnail import thumbnail

    mod = api()
    budget = mod.InputBudget()
    width, height = 32, 24
    data = picture((width, height), "WEBP", **options)
    digest = sha256(data).hexdigest()
    url = "data:image/webp;base64," + b64encode(data).decode("ascii")
    opened = []
    original = WebPImagePlugin.WebPImageFile._open

    def record(image):
        opened.append(True)
        return original(image)

    monkeypatch.setattr(WebPImagePlugin.WebPImageFile, "_open", record)
    monkeypatch.setattr(mod, "TOTAL_DECODE_PIXELS", width * height)
    monkeypatch.setattr(mod, "DECODE_WAIT_SECONDS", 0)
    with budget.decoding(1):
        for operation in (lambda: mod.verify_input(data, "image", digest, budget=budget),
                          lambda: thumbnail(url, budget=budget)):
            with pytest.raises(mod.InputError, match="input_limit"):
                operation()
        assert not opened
    item = mod.verify_input(data, "image", digest, budget=budget)
    assert (item.width, item.height, item.mime) == (width, height, "image/webp")
    assert thumbnail(url, budget=budget)[1] == "image/png"


def test_original_byte_and_pixel_boundaries_apply_to_upload_and_thumbnail(monkeypatch):
    from src.core.companion.image_thumbnail import thumbnail

    mod = api()
    size = (4096, 4096)
    data = picture(size, "JPEG")
    digest = sha256(data).hexdigest()
    url = "data:image/jpeg;base64," + b64encode(data).decode("ascii")
    monkeypatch.setitem(mod.UPLOAD_LIMITS, "image", len(data))
    item = mod.verify_input(data, "image", digest)
    assert (item.width, item.height) == size and thumbnail(url)[1] == "image/jpeg"
    monkeypatch.setitem(mod.UPLOAD_LIMITS, "image", len(data) - 1)
    with pytest.raises(mod.InputError, match="invalid_image"):
        mod.verify_input(data, "image", digest)
    with pytest.raises(mod.InputError, match="image_unavailable"):
        thumbnail(url)


def test_expiry_and_reset_reject_late_completion():
    mod = api()
    now = [0.0]
    store = mod.UploadStore(SCOPE, clock=lambda: now[0])
    data = picture()
    key = reserve(store, data)
    store.begin(SCOPE, key, len(data))
    now[0] = 120.0
    with pytest.raises(mod.InputError, match="upload_not_found"):
        store.append(SCOPE, key, data)
    assert store.reserved_bytes == 0
    key = reserve(store, data, 11)
    store.reset(replace(SCOPE, conversation_id=sample_id(4)))
    with pytest.raises(mod.InputError):
        store.finish(SCOPE, key)
    assert store.reserved_bytes == 0


def test_pcm_is_memory_only_and_even_length():
    store = api().UploadStore(SCOPE)
    data = b"\0\0" * 1600
    key = ready(store, data, purpose="pcm")
    item, = store.claim(SCOPE, [descriptor(key, data, "audio/pcm")], "pcm")
    assert item.body == data and item.mime == "audio/pcm"


def test_other_decode_waits_for_released_pixels():
    from concurrent.futures import TimeoutError
    mod = api()
    budget = mod.InputBudget()
    started = Event()
    def work():
        started.set()
        with budget.decoding(1):
            return True
    with ThreadPoolExecutor(max_workers=1) as pool:
        with budget.decoding(mod.TOTAL_DECODE_PIXELS):
            pending = pool.submit(work)
            assert started.wait(2)
            with pytest.raises(TimeoutError):
                pending.result(.04)
        assert pending.result(2)


def test_cancelled_upload_is_not_reported_as_retryable(monkeypatch):
    mod, data = api(), picture()
    store = mod.UploadStore(SCOPE)
    key = reserve(store, data)
    store.begin(SCOPE, key, len(data))
    store.append(SCOPE, key, data)
    def cancel_during_wait(*args, **kwargs):
        store.cancel(SCOPE, key)
        raise mod.DecodeBusy()
    monkeypatch.setattr(mod, "verify_input", cancel_during_wait)
    with pytest.raises(mod.InputError, match="upload_not_found"):
        store.finish(SCOPE, key)
    assert store.reserved_bytes == 0

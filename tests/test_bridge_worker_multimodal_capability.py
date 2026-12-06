from PyQt6.QtCore import QCoreApplication

from src.ai.response_protocol import ChatRequestHTTPError, ResponseDeliveryMetadata
from src.core.bridge_workers import AIWorker
from src.core.screen_frame import ScreenFrame


STRUCTURED_METADATA = ResponseDeliveryMetadata(
    response_mode="json_schema",
    schema_version="1",
    promises_authoritative=True,
    repair_performed=False,
)


def _ensure_qt_app():
    return QCoreApplication.instance() or QCoreApplication([])


def test_ai_worker_rejects_images_when_client_declares_no_image_support(capsys):
    _ensure_qt_app()

    class DummyLLM:
        supports_image_input = False

        async def send_message_with_images(self, *_args, **_kwargs):
            raise AssertionError("이미지 미지원 공급자에서는 멀티모달 호출을 하면 안 됩니다.")

    errors = []
    worker = AIWorker(
        llm_client=DummyLLM(),
        message="이미지 설명해줘",
        images=[{"dataUrl": "data:image/png;base64,QUJD"}],
    )
    worker.error_occurred.connect(errors.append)

    worker.run()

    assert len(errors) == 1
    assert "이미지 입력을 지원하지 않습니다" in errors[0]
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "이미지 설명해줘" not in combined
    assert "category=validation_error" in combined


def test_ai_worker_sends_images_when_client_declares_image_support():
    _ensure_qt_app()

    class DummyLLM:
        supports_image_input = True

        def __init__(self):
            self.calls = []

        def get_last_response_delivery_metadata(self):
            return STRUCTURED_METADATA

        async def send_message_with_images(self, message, images, *_args, **_kwargs):
            self.calls.append((message, images))
            return "이미지 응답", "normal", "", [], {}, [], "", {}

    client = DummyLLM()
    responses = []
    worker = AIWorker(
        llm_client=client,
        message="이미지 설명해줘",
        images=[{"dataUrl": "data:image/png;base64,QUJD"}],
    )
    worker.response_ready.connect(lambda text, *_args: responses.append(text))

    worker.run()

    assert client.calls == [("이미지 설명해줘", [{"dataUrl": "data:image/png;base64,QUJD"}])]
    assert responses == ["이미지 응답"]
    assert worker.response_metadata == STRUCTURED_METADATA


def test_ai_worker_does_not_forward_http_detail_from_a_screen_question(capsys):
    class ScreenClient:
        async def send_screen_question(self, *_args, **_kwargs):
            raise ChatRequestHTTPError("422", "합성 화면의 비공개 도형")

    errors = []
    frame = ScreenFrame(b"synthetic-frame", lambda: True)
    worker = AIWorker(ScreenClient(), "합성 화면 점검", screen_frame=frame)
    worker.error_occurred.connect(errors.append)
    worker.run()
    assert errors == ["provider_error"]
    assert "합성 화면의 비공개 도형" not in capsys.readouterr().out


def test_ai_worker_forwards_defensive_per_call_mood_context_to_final_calls():
    _ensure_qt_app()

    class DummyLLM:
        def __init__(self):
            self.contexts = []

        async def send_message_with_memory(self, *_args, mood_event_context=None, **_kwargs):
            self.contexts.append(mood_event_context)
            return "Synthetic reply.", "normal", "", [], {}, [], "", {}, [], "", None

    source = {
        "event_id": "d7d5a32c-a2b0-4b6e-a4da-a103230423b6",
        "occurred_at_utc": "2099-01-01T00:00:00+00:00",
        "ignored": "must-not-cross",
    }
    client = DummyLLM()
    worker = AIWorker(client, "Synthetic prompt.", mood_event_context=source)
    source["event_id"] = "mutated"

    worker.run()

    assert client.contexts == [
        {
            "event_id": "d7d5a32c-a2b0-4b6e-a4da-a103230423b6",
            "occurred_at_utc": "2099-01-01T00:00:00+00:00",
        }
    ]


def test_ai_worker_forwards_progress_callback_to_memory_client():
    _ensure_qt_app()

    stages = []

    class DummyLLM:
        def get_last_response_delivery_metadata(self):
            return STRUCTURED_METADATA

        async def send_message_with_memory(
            self, *args, progress_callback=None, mood_event_context=None
        ):
            if progress_callback:
                progress_callback("searching")
            self.call_args = args
            self.progress_callback = progress_callback
            self.mood_event_context = mood_event_context
            return "Synthetic response.", "normal", "", [], {}, [], "", {}, [], ""

    client = DummyLLM()
    responses = []
    progress_callback = stages.append
    worker = AIWorker(
        llm_client=client,
        message="Synthetic prompt.",
        progress_callback=progress_callback,
    )
    worker.response_ready.connect(lambda text, *_args: responses.append(text))

    worker.run()

    assert client.progress_callback is progress_callback
    assert client.mood_event_context is None
    assert stages == ["searching"]
    assert responses == ["Synthetic response."]
    assert worker.response_metadata == STRUCTURED_METADATA


def test_ai_worker_logs_chat_metadata_without_content(capsys):
    _ensure_qt_app()

    user_text = "Synthetic user text visible in logs"
    response_text = "Synthetic response text visible in logs"
    tts_text = "Synthetic TTS text visible in logs"

    class DummyLLM:
        def get_last_response_delivery_metadata(self):
            return STRUCTURED_METADATA

        async def send_message_with_memory(self, *_args, **_kwargs):
            return response_text, "normal", tts_text, [], {}, [], "", {}, [], ""

    worker = AIWorker(
        llm_client=DummyLLM(),
        message=user_text,
    )

    worker.run()

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert user_text not in combined
    assert response_text not in combined
    assert tts_text not in combined
    assert "response_mode=json_schema" in combined
    assert "reply_chars=" in combined
    assert "tts_chars=" in combined


def test_ai_worker_cancelled_before_start_does_not_call_provider_or_emit():
    _ensure_qt_app()

    class DummyLLM:
        async def send_message_with_memory(self, *_args, **_kwargs):
            raise AssertionError("취소된 worker는 공급자를 호출하면 안 됩니다.")

    responses = []
    errors = []
    worker = AIWorker(llm_client=DummyLLM(), message="Synthetic request.")
    worker.response_ready.connect(lambda *_args: responses.append("response"))
    worker.error_occurred.connect(errors.append)
    worker.requestInterruption()

    worker.run()

    assert responses == []
    assert errors == []


def test_ai_worker_cancelled_after_network_await_does_not_emit_result():
    _ensure_qt_app()
    responses = []
    errors = []
    worker = None

    class DummyLLM:
        def __init__(self):
            self.metadata_calls = 0

        async def send_message_with_memory(self, *_args, **_kwargs):
            worker.requestInterruption()
            return "Synthetic response.", "normal", "", [], {}, [], "", {}, [], ""

        def get_last_response_delivery_metadata(self):
            self.metadata_calls += 1
            return STRUCTURED_METADATA

    client = DummyLLM()
    worker = AIWorker(llm_client=client, message="Synthetic request.")
    worker.response_ready.connect(lambda *_args: responses.append("response"))
    worker.error_occurred.connect(errors.append)

    worker.run()

    assert responses == []
    assert errors == []
    assert client.metadata_calls == 0


def test_ai_worker_cancelled_provider_error_does_not_emit_error():
    _ensure_qt_app()
    errors = []
    worker = None

    class DummyLLM:
        async def send_message_with_memory(self, *_args, **_kwargs):
            worker.requestInterruption()
            raise RuntimeError("Synthetic private provider detail")

    worker = AIWorker(llm_client=DummyLLM(), message="Synthetic request.")
    worker.error_occurred.connect(errors.append)

    worker.run()

    assert errors == []


def test_image_turn_reports_a_text_only_followup_http_error():
    class Client:
        supports_image_input = True
        async def send_message_with_images(self, *args, **kwargs):
            raise ChatRequestHTTPError("429", "합성 격자 요청 한도")

    errors = []
    worker = AIWorker(Client(), "가상 격자", images=[{"dataUrl": "data:image/png;base64,QUJD"}])
    worker.error_occurred.connect(errors.append)
    worker.run()
    assert errors == ["chat_request_error:HTTP 429 — 합성 격자 요청 한도"]

"""임시 사용자 저장소와 오프라인 응답 작업자를 사용하는 브리지 테스트 준비물."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QEvent, QObject, QThread, pyqtSignal

from src.ai.response_protocol import ResponseDeliveryMetadata


class FakeWorker(QObject):
    response_ready = pyqtSignal(str, str, str, list)
    error_occurred = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.running = False
        self.request_options = kwargs
        self.response_metadata = ResponseDeliveryMetadata.empty()

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

    def reply(self, text="가상 정원에 둥근 화분을 배치했습니다.", spoken=""):
        self.response_ready.emit(text, "normal", spoken, [])
        self.running = False
        self.finished.emit()


@pytest.fixture
def offline_chat_bridge(tmp_path, monkeypatch, qt_application):
    from src.core.bridge import WebBridge
    from src.core.bridge_mixins import chat_flow

    monkeypatch.setenv("ENE_USER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat_flow, "AIWorker", FakeWorker)
    owner = WebBridge(settings={"enable_life_records": False})
    owner.llm_client = SimpleNamespace(clear_context=lambda: None)
    yield owner
    # 요약 결과가 먼저 도착할 수 있다. 브리지가 살아 있을 때 작업자의 마지막 신호를 전달한다.
    worker = owner.summary_review_state.worker
    if isinstance(worker, QThread):
        assert worker.wait(5000), "테스트 요약 작업자가 종료되지 않았습니다."
    qt_application.sendPostedEvents(None, QEvent.Type.MetaCall)
    owner.deleteLater()
    qt_application.sendPostedEvents(owner, QEvent.Type.DeferredDelete)


@pytest.fixture
def bridge(offline_chat_bridge):
    owner = offline_chat_bridge
    owner._build_general_chat_prompt = lambda text, **kwargs: "가상 도형 배치 지시"
    owner._build_memory_search_inputs = lambda *args, **kwargs: {
        "memory_search_text": "",
        "latest_user_message": "",
        "recent_context_text": "",
    }
    return owner


def prepare(bridge, text="가상 정원의 화분은 둥근 모양입니다."):
    return bridge._prepare_chat_request(
        received_at=datetime(2030, 2, 3, tzinfo=timezone.utc),
        request_type="text",
        message=text,
    )

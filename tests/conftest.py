# 일부 경량 단위 테스트가 SDK 부재 환경용 모듈 대역을 등록하므로,
# 실제 의존성을 먼저 고정해 전체 수집 순서가 SDK 계약 테스트를 오염시키지 않게 한다.
from google import genai as _google_genai  # noqa: F401
import pytest

from tests.bridge_fixtures import bridge, offline_chat_bridge  # noqa: F401


@pytest.fixture(scope="session", autouse=True)
def qt_application():
    """실제 앱처럼 Qt 앱 객체를 하나만 소유해 시험 사이의 파괴·재생성을 막는다."""
    import os
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    application = QApplication.instance()
    if application is None:
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
        application = QApplication([])
    yield application


_HTTP_LLM_TEST_MODULES = {
    "test_http_llm_clients_multimodal_history",
    "test_http_screen_transport",
    "test_http_llm_clients_openai",
    "test_http_llm_clients_provider_parity",
    "test_http_llm_privacy_logging",
    "test_http_llm_structured_outputs",
    "test_life_record_http_native_providers",
    "test_life_record_http_format_parity",
    "test_response_capabilities",
}


@pytest.fixture(autouse=True)
def _skip_store_python_prompt_sync_for_http_llm_tests(monkeypatch, request):
    """HTTP LLM 테스트는 Store Python 프롬프트 동기화 비용을 검증 범위에서 제외한다."""
    module_name = getattr(request.module, "__name__", "").rsplit(".", 1)[-1]
    if module_name not in _HTTP_LLM_TEST_MODULES:
        return

    monkeypatch.setattr(
        "src.ai.prompt_config._should_sync_store_python_prompt_dirs",
        lambda: False,
    )


@pytest.fixture(autouse=True)
def _reset_http_response_capability_cache(request):
    """HTTP 관련 테스트 사이에 process-local capability 판정이 새지 않게 한다."""
    module_name = getattr(request.module, "__name__", "").rsplit(".", 1)[-1]
    if module_name not in _HTTP_LLM_TEST_MODULES:
        yield
        return

    from src.ai.http_llm_common import clear_http_response_capability_cache

    clear_http_response_capability_cache()
    yield
    clear_http_response_capability_cache()


@pytest.fixture
def gemini_harness(monkeypatch):
    from tests.gemini_structured_fixtures import GeminiHarness

    return GeminiHarness(monkeypatch)


@pytest.fixture(autouse=True)
def _reset_gemini_response_capability_cache():
    """Gemini capability 판정이 테스트 사이에 새지 않게 한다."""
    from src.ai.llm_client import clear_gemini_response_capability_cache

    clear_gemini_response_capability_cache()
    yield
    clear_gemini_response_capability_cache()

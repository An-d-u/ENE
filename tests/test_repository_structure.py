import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_web_setup_checks_project_resources_from_another_working_directory(tmp_path):
    from scripts.setup_web_libs import check_local_core

    # 현재 작업 폴더를 잘못 검사하면 설치 여부와 무관하게 반대 결과가 나오게 한다.
    project_has_core = check_local_core(ROOT)
    if not project_has_core:
        core = tmp_path / "assets/web/lib/live2dcubismcore.min.js"
        core.parent.mkdir(parents=True)
        core.write_bytes(b"synthetic-core")
        manifest = tmp_path / "contracts/companion/character-runtime.json"
        manifest.parent.mkdir(parents=True)
        entry = {
            "target": "lib/live2dcubismcore.min.js",
            "sha256": hashlib.sha256(core.read_bytes()).hexdigest(),
        }
        manifest.write_text(json.dumps({"files": [entry]}), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/setup_web_libs.py"), "--check-core"],
        cwd=tmp_path, capture_output=True, timeout=15,
    )
    assert result.returncode == (0 if project_has_core else 1), result.stderr


def test_http_llm_clients_facade_preserves_legacy_helper_exports():
    from src.ai import http_llm_clients

    for name in [
        "build_runtime_system_prompt",
        "build_summary_prompt",
        "build_summary_prompt_from_text",
        "parse_summary_response",
        "parse_summary_memory_meta",
        "resolve_prompt_language",
        "get_available_emotions",
        "extract_analysis_block",
        "extract_legacy_japanese_tts_lines",
        "extract_tts_text",
        "is_japanese",
        "parse_analysis_lines",
        "parse_llm_response",
        "extract_goal_update_metadata",
        "extract_thought_metadata",
        "build_markdown_document_prompt",
        "prepend_message_time",
        "build_common_memory_context",
        "resolve_prompt_persona_names",
    ]:
        assert callable(getattr(http_llm_clients, name)), name


def test_legacy_http_imports_build_document_and_parse_reply():
    from src.ai.http_llm_clients import build_markdown_document_prompt, parse_llm_response

    prompt = build_markdown_document_prompt("조립 순서", memory_context="모형 부품 셋", language="ko")
    assert "조립 순서" in prompt and "모형 부품 셋" in prompt

    reply = parse_llm_response("모형 완성 [spark]", available_emotions=["normal", "spark"])
    assert reply[:2] == ("모형 완성", "spark")


def test_main_prepares_rendering_before_qt_and_application_imports(tmp_path):
    result = subprocess.run(
        [sys.executable, __file__],
        cwd=ROOT,
        env={
            **os.environ,
            "ENE_USER_DATA_DIR": str(tmp_path / "ene"),
            "APPDATA": str(tmp_path / "roaming"),
            "LOCALAPPDATA": str(tmp_path / "local"),
            "XDG_DATA_HOME": str(tmp_path / "xdg"),
            "QTWEBENGINE_CHROMIUM_FLAGS": "--lang=ko --disable-zero-copy",
            "PYTHONIOENCODING": "utf-8",
        },
        capture_output=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    flags, shared_contexts = json.loads(result.stdout.splitlines()[-1])
    required = {
        "--lang=ko", "--disable-gpu-compositing", "--disable-zero-copy",
        "--disable-gpu-rasterization", "--disable-accelerated-2d-canvas",
    }
    assert required <= set(flags)
    assert flags.count("--disable-zero-copy") == 1
    assert shared_contexts


def _observe_main_imports():
    """새 인터프리터에서 실제 진입점을 실행하고 앱 import 직전의 Qt 상태를 돌려준다."""
    import runpy
    from types import ModuleType

    flags = None

    class ApplicationReached(BaseException):
        """앱 자체의 예외 처리에 잡히기 전에 관찰을 끝낸다."""

    class ImportObserver:
        def find_spec(self, fullname, path, target=None):
            nonlocal flags
            if fullname == "PyQt6" and flags is None:
                flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
            if fullname == "src.core.app":
                qt = sys.modules.get("PyQt6.QtCore")
                shared = qt is not None and qt.QCoreApplication.testAttribute(
                    qt.Qt.ApplicationAttribute.AA_ShareOpenGLContexts
                )
                raise ApplicationReached(flags or [], shared)

    # 선택 STT 모듈과 실제 ENE 창을 시작하지 않고 Qt 속성은 실제 런타임에서 읽는다.
    sys.modules["faster_whisper"] = ModuleType("faster_whisper")
    sys.path.insert(0, str(ROOT))
    sys.meta_path.insert(0, ImportObserver())
    try:
        runpy.run_path(str(ROOT / "main.py"), run_name="__main__")
    except ApplicationReached as result:
        return result.args
    raise AssertionError("앱 진입점이 ENE 앱을 불러오지 않았습니다.")


if __name__ == "__main__":
    print(json.dumps(_observe_main_imports()))

"""의존성을 변경하거나 배포를 검증할 때 명시적으로 실행하는 환경 검사."""

from importlib.metadata import version
from pathlib import Path
import sys

from packaging.requirements import Requirement
from packaging.version import Version
import pytest


_REQUIREMENTS = [
    Requirement(line)
    for raw in (Path(__file__).parents[1] / "requirements.txt").read_text(
        encoding="utf-8"
    ).splitlines()
    if (line := raw.split("#", 1)[0].strip())
]


@pytest.mark.parametrize("requirement", _REQUIREMENTS, ids=lambda item: item.name)
def test_installed_runtime_satisfies_declared_requirement(requirement):
    if requirement.marker is not None and not requirement.marker.evaluate():
        pytest.skip("현재 플랫폼에 적용되지 않는 의존성입니다.")
    installed = version(requirement.name)
    assert requirement.specifier.contains(installed), (
        f"설치 환경 불일치: {requirement.name} {installed}, 선언 {requirement}"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 고정 DLL 조합을 검증합니다.")
def test_windows_qt_runtime_includes_webengine_security_fixes():
    from PyQt6.QtCore import qVersion
    from PyQt6.QtWebEngineCore import (
        qWebEngineChromiumSecurityPatchVersion,
        qWebEngineVersion,
    )

    assert Version(qVersion()) == Version(version("PyQt6-Qt6"))
    assert Version(qWebEngineVersion()) == Version(version("PyQt6-WebEngine-Qt6"))
    assert Version(qWebEngineVersion()) >= Version("6.140.0")
    # 같은 패키지 버전의 wheel도 재빌드에 따라 보안 패치 수준이 달라질 수 있다.
    assert Version(qWebEngineChromiumSecurityPatchVersion()) >= Version("153.0.8010.48")


class _ReceiveProtocol:
    def __init__(self):
        self._reading_paused = False

    def pause_reading(self):
        self._reading_paused = True

    def resume_reading(self):
        self._reading_paused = False


def test_empty_websocket_messages_trigger_receive_backpressure_and_resume():
    import asyncio
    from aiohttp import WSMessage, WSMsgType
    from aiohttp._websocket.reader import WebSocketDataQueue

    async def scenario():
        protocol = _ReceiveProtocol()
        queue = WebSocketDataQueue(protocol, 64, loop=asyncio.get_running_loop())
        message = WSMessage(WSMsgType.TEXT, "", "")
        # 페이로드가 비어 있어도 큐의 메시지 객체에는 메모리 비용이 있다.
        for _ in range(100):
            queue.feed_data(message, 0)
        assert protocol._reading_paused, "빈 메시지 누적에 수신 제한이 작동하지 않습니다."

        for _ in range(100):
            received = await queue.read()
            assert received.type == WSMsgType.TEXT
            assert received.data == ""
        assert not protocol._reading_paused

    asyncio.run(scenario())

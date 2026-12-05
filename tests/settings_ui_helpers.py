"""설정 창 테스트에서 사용자에게 보이는 위젯을 찾고 프롬프트 접근을 격리한다."""

import sys
from contextlib import contextmanager
from types import ModuleType

import pytest


@contextmanager
def stub_prompt_module():
    prompt = ModuleType("src.ai.prompt")
    prompt.get_available_emotions = lambda: ["eyeclose", "shy"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, "src.ai.prompt", prompt)
        yield


def visible_widgets(root, widget_type):
    return [widget for widget in root.findChildren(widget_type) if widget.isVisible()]


def visible_control(root, widget_type, text):
    matches = [
        widget for widget in visible_widgets(root, widget_type)
        if text in (widget.text(), widget.accessibleName())
    ]
    assert len(matches) == 1, f"화면에서 {text!r} 컨트롤 {len(matches)}개를 찾았습니다."
    return matches[0]

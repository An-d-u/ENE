"""선택 모델의 화면 입력 지원과 네이티브 공급자의 요청 정책."""

import re


ANTHROPIC_DEFAULT_MODEL = "claude-sonnet-4-6"

# https://aistudio.google.com/docs/thinking#thinking-levels
# 같은 세대에도 지원 수준이 달라, 확인된 모델 ID만 허용한다.
_STANDARD = ("low", "medium", "high")
_WITH_MINIMAL = ("minimal", *_STANDARD)
_WITH_XHIGH = (*_STANDARD, "xhigh")
_GEMINI_THINKING_LEVELS = {
    "gemini-helium": (*_WITH_MINIMAL, "xhigh"),
    "gemini-4-hydrogen": _WITH_XHIGH,
    "gemini-4-neon": _WITH_XHIGH,
    "gemini-4-carbon": _STANDARD,
    "gemini-4-argon": _STANDARD,
    "gemini-3.8-flash": _STANDARD,
    "gemini-3.6-flash": _WITH_MINIMAL,
    "gemini-3.5-flash-lite": _WITH_MINIMAL,
    "gemini-3.1-pro-preview": _STANDARD,
    "gemini-3.1-pro-preview-customtools": _STANDARD,
    "gemini-3.1-flash-lite": _WITH_MINIMAL,
    "gemini-3-flash-preview": _WITH_MINIMAL,
    "gemini-3-pro-preview": ("low", "high"),
    "gemini-2.5-flash-lite": _STANDARD,
    "gemini-robotics-er-2-preview": _WITH_MINIMAL,
    "gemini-nano-banana-3": ("minimal", "medium", "high"),
    "gemini-nano-banana-2.1": ("minimal", "medium", "high"),
    "gemini-3.1-flash-lite-image": ("minimal", "high"),
}

# 이미지 질문에 쓸 수 없다고 확인된 네이티브 모델만 제외한다.
_NON_SCREEN_MODELS = {
    "gemini": {"gemini-embedding-001", "gemini-3.8-flash-tts"},
    "openai": {"gpt-4o-mini-tts", "tts-1", "tts-1-hd", "o3-mini"},
    "anthropic": {"claude-2.1"},
    "deepseek": {"deepseek-chat", "deepseek-reasoner"},
}


def supports_screen_model(provider: str, model_name: str) -> bool:
    """새 모델과 사용자가 선택한 별칭도 화면 질문을 시도할 수 있다."""
    model = str(model_name or "").strip()
    if provider == "gemini":
        model = model.removeprefix("models/")
    return model not in _NON_SCREEN_MODELS.get(provider, ())


def resolve_anthropic_model(model_name: str) -> str:
    """종료된 기존 기본 별칭만 대체하고 사용자가 고른 다른 모델은 유지한다."""
    model = str(model_name or "").strip()
    if model in {"", "claude-3-5-sonnet-latest"}:
        return ANTHROPIC_DEFAULT_MODEL
    return model


def gemini_thinking_levels(model_name: str) -> tuple[str, ...]:
    model = str(model_name or "").strip().lower().removeprefix("models/")
    return _GEMINI_THINKING_LEVELS.get(model, ())


def normalize_gemini_thinking_level(model_name: str, value: object) -> str | None:
    """미지정·미지원 값은 요청에서 생략해 모델 자체의 기본 동작을 유지한다."""
    level = value.strip().lower() if isinstance(value, str) else ""
    return level if level and level in gemini_thinking_levels(model_name) else None


def supports_native_sampling(provider: str, model_name: str) -> bool:
    """최신 네이티브 모델에서 거부하거나 무시하는 샘플링 값을 생략한다."""
    if provider == "anthropic":
        return False
    if provider != "gemini":
        return True
    model = str(model_name or "").strip().lower().removeprefix("models/")
    if model == "gemini-helium" or (model.startswith("gemini-") and model.endswith("-latest")):
        return False
    match = re.match(r"^gemini-(\d+)(?:\.(\d+))?(?:-|$)", model)
    if not match:
        return True
    major, minor = int(match[1]), int(match[2] or 0)
    return not (
        major > 3
        or (major == 3 and minor >= 6)
        or (major == 3 and minor == 5 and "flash-lite" in model)
    )


def native_sampling_params(provider: str, model_name: str, params: dict) -> dict:
    if not supports_native_sampling(provider, model_name):
        return {}
    return {"temperature": params["temperature"], "top_p": params["top_p"]}

"""
LLM 공급자 추상화 레이어.
현재는 Gemini를 기본 제공하며, 동일 인터페이스로 공급자를 확장할 수 있다.
"""
from dataclasses import dataclass, field
from enum import Enum
import inspect
from typing import Callable, Dict, List, Mapping, Protocol, Tuple, runtime_checkable

from .response_protocol import OneShotGenerationResult
from .native_model_policy import ANTHROPIC_DEFAULT_MODEL, resolve_anthropic_model, supports_screen_model

LLM_RESPONSE_TUPLE = Tuple[str, str, str | None, List[Dict], Dict[str, str], List[Dict], str, Dict[str, str], List[Dict], str, Dict[str, object] | None]
SUMMARY_RESPONSE_TUPLE = (
    tuple[str, list[str], list[str], dict]
    | tuple[str, list[str], list[str], dict, list]
)


@runtime_checkable
class LLMClientProtocol(Protocol):
    async def generate_life_record_once(
        self,
        prompt: str,
    ) -> OneShotGenerationResult:
        ...

    async def send_message_with_memory(
        self,
        message: str,
        memory_search_text: str | None = None,
        latest_user_message: str | None = None,
        recent_memory_context: str | None = None,
        head_pat_count_before_message: int | None = None,
        progress_callback=None,
        include_life_record_context: bool = False,
        *,
        recent_memory_messages: list[dict] | None = None,
        memory_request_id: str | None = None,
        mood_event_context: Mapping[str, str] | None = None,
        request_device: str | None = None,
    ) -> LLM_RESPONSE_TUPLE:
        ...

    async def send_message_with_images(
        self,
        message: str,
        images_data: list,
        memory_search_text: str | None = None,
        latest_user_message: str | None = None,
        recent_memory_context: str | None = None,
        head_pat_count_before_message: int | None = None,
        progress_callback=None,
        include_life_record_context: bool = False,
        *,
        recent_memory_messages: list[dict] | None = None,
        memory_request_id: str | None = None,
        mood_event_context: Mapping[str, str] | None = None,
        request_device: str | None = None,
    ) -> LLM_RESPONSE_TUPLE:
        ...

    def send_message(
        self,
        message: str,
        history_user_content: str | None = None,
        *,
        mood_event_context: Mapping[str, str] | None = None,
        request_device: str | None = None,
    ) -> LLM_RESPONSE_TUPLE:
        ...

    async def summarize_conversation(
        self,
        messages: list,
        loaded_topic_memory_context: str = "",
    ) -> SUMMARY_RESPONSE_TUPLE:
        ...

    async def generate_markdown_document(self, message: str) -> str:
        ...

    async def generate_diary_completion_reply(self, context_message: str) -> LLM_RESPONSE_TUPLE:
        ...

    async def generate_note_command_plan(self, context_message: str) -> str:
        ...

    async def generate_note_execution_report(self, context_message: str) -> LLM_RESPONSE_TUPLE:
        ...

    def clear_context(self):
        ...

    def rollback_last_assistant_turn(self) -> bool:
        ...

    def rebuild_context_from_conversation(self, conversation_buffer: list) -> bool:
        ...

    def get_conversation_history(self):
        ...


@dataclass
class LLMProviderConfig:
    provider: str = "gemini"
    api_key: str = ""
    model_name: str = ""
    generation_params: dict | None = None


class LLMFormat(str, Enum):
    GEMINI = "gemini"
    OPENAI_COMPATIBLE = "openai_compatible"
    OPENAI_RESPONSE_API = "openai_response_api"
    ANTHROPIC = "anthropic"
    MISTRAL = "mistral"
    GOOGLE_CLOUD = "google_cloud"
    COHERE = "cohere"
    OLLAMA = "ollama"
    CUSTOM = "custom"


class LLMCapability(str, Enum):
    IMAGE_INPUT = "image_input"
    AUDIO_INPUT = "audio_input"
    VIDEO_INPUT = "video_input"
    STREAMING = "streaming"
    THINKING = "thinking"


@dataclass(frozen=True)
class LLMProviderMeta:
    provider: str
    display_name: str
    format: LLMFormat
    default_model: str
    key_identifier: str
    recommended: bool = True
    capabilities: list[LLMCapability] = field(default_factory=list)


ProviderBuilder = Callable[..., LLMClientProtocol]


_NAMED_RESPONSE_WIRE_FORMATS = {
    "gemini": "gemini",
    "openai": "openai_responses",
    "openrouter": "openai_chat",
    "deepseek": "openai_chat",
    "anthropic": "anthropic",
    "ollama": "ollama",
}

_CUSTOM_RESPONSE_WIRE_FORMATS = {
    LLMFormat.OPENAI_COMPATIBLE.value: "openai_chat",
    LLMFormat.OPENAI_RESPONSE_API.value: "openai_responses",
    LLMFormat.ANTHROPIC.value: "anthropic",
    LLMFormat.MISTRAL.value: "mistral",
    LLMFormat.GOOGLE_CLOUD.value: "google_cloud",
    LLMFormat.COHERE.value: "cohere",
    LLMFormat.OLLAMA.value: "ollama",
}

# 사용자 첨부를 마지막 메시지에 직렬화하는 내장 Custom API 포맷이다.
_CUSTOM_IMAGE_WIRE_FORMATS = {"openai_chat", "openai_responses", "anthropic", "google_cloud", "mistral"}


def _normalized_custom_api_format(settings) -> str:
    default_format = LLMFormat.OPENAI_COMPATIBLE.value
    if settings is None:
        return default_format
    try:
        value = settings.get("custom_api_format", default_format)
    except Exception:
        return default_format
    if isinstance(value, LLMFormat):
        value = value.value
    return str(value or default_format).strip().lower()


def _apply_response_identity(
    client,
    provider: str,
    wire_format: str | None = None,
) -> None:
    normalized_provider = str(provider or "").strip().lower()
    if wire_format is None:
        wire_format = _NAMED_RESPONSE_WIRE_FORMATS.get(normalized_provider)
    if wire_format is None:
        return
    client.provider_name = normalized_provider
    client.wire_format = str(wire_format).strip().lower()


def _build_gemini_client(
    *,
    api_key: str,
    model_name: str,
    generation_params=None,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    # 순환 의존성과 불필요한 import 비용을 피하기 위해 지연 import를 사용한다.
    from .llm_client import GeminiClient

    resolved_model = model_name or "gemini-3-flash-preview"
    return GeminiClient(
        api_key=api_key,
        model_name=resolved_model,
        generation_params=generation_params,
        memory_manager=memory_manager,
        user_profile=user_profile,
        ene_profile=ene_profile,
        settings=settings,
        calendar_manager=calendar_manager,
        mood_manager=mood_manager,
        goal_manager=goal_manager,
    )


def _build_openai_client(
    *,
    api_key: str,
    model_name: str,
    generation_params=None,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    from .http_llm_clients import OpenAIResponseAPIClient

    return OpenAIResponseAPIClient(
        api_key=api_key,
        model_name=model_name or "gpt-4o-mini",
        endpoint="https://api.openai.com/v1/responses",
        provider_name="openai",
        generation_params=generation_params,
        memory_manager=memory_manager,
        user_profile=user_profile,
        ene_profile=ene_profile,
        settings=settings,
        calendar_manager=calendar_manager,
        mood_manager=mood_manager,
        goal_manager=goal_manager,
    )


def _build_openrouter_client(
    *,
    api_key: str,
    model_name: str,
    generation_params=None,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    from .http_llm_clients import OpenAICompatibleClient

    return OpenAICompatibleClient(
        api_key=api_key,
        model_name=model_name or "openai/gpt-4o-mini",
        endpoint="https://openrouter.ai/api/v1/chat/completions",
        provider_name="openrouter",
        generation_params=generation_params,
        memory_manager=memory_manager,
        user_profile=user_profile,
        ene_profile=ene_profile,
        settings=settings,
        calendar_manager=calendar_manager,
        mood_manager=mood_manager,
        goal_manager=goal_manager,
    )


def _build_deepseek_client(
    *,
    api_key: str,
    model_name: str,
    generation_params=None,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    from .http_llm_clients import OpenAICompatibleClient

    return OpenAICompatibleClient(
        api_key=api_key,
        model_name=model_name or "deepseek-chat",
        endpoint="https://api.deepseek.com/chat/completions",
        provider_name="deepseek",
        generation_params=generation_params,
        memory_manager=memory_manager,
        user_profile=user_profile,
        ene_profile=ene_profile,
        settings=settings,
        calendar_manager=calendar_manager,
        mood_manager=mood_manager,
        goal_manager=goal_manager,
    )


def _build_anthropic_client(
    *,
    api_key: str,
    model_name: str,
    generation_params=None,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    from .http_llm_clients import AnthropicClient

    return AnthropicClient(
        api_key=api_key,
        model_name=resolve_anthropic_model(model_name),
        endpoint="https://api.anthropic.com/v1/messages",
        generation_params=generation_params,
        memory_manager=memory_manager,
        user_profile=user_profile,
        ene_profile=ene_profile,
        settings=settings,
        calendar_manager=calendar_manager,
        mood_manager=mood_manager,
        goal_manager=goal_manager,
    )


def _build_ollama_client(
    *,
    api_key: str,
    model_name: str,
    generation_params=None,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    from .http_llm_clients import OllamaClient

    endpoint = "http://127.0.0.1:11434/api/chat"
    return OllamaClient(
        api_key=api_key,
        model_name=model_name or "llama3.1",
        endpoint=endpoint,
        generation_params=generation_params,
        memory_manager=memory_manager,
        user_profile=user_profile,
        ene_profile=ene_profile,
        settings=settings,
        calendar_manager=calendar_manager,
        mood_manager=mood_manager,
        goal_manager=goal_manager,
    )


def _build_custom_api_client(
    *,
    api_key: str,
    model_name: str,
    generation_params=None,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    from .http_llm_clients import (
        AnthropicClient,
        CohereClient,
        GoogleCloudClient,
        MistralClient,
        OllamaClient,
        OpenAICompatibleClient,
        OpenAIResponseAPIClient,
    )

    format_value = _normalized_custom_api_format(settings)
    endpoint = str(settings.get("custom_api_url", "") if settings else "").strip()
    if not endpoint:
        if format_value == LLMFormat.OLLAMA.value:
            endpoint = "http://127.0.0.1:11434/api/chat"
        elif format_value == LLMFormat.OPENAI_RESPONSE_API.value:
            endpoint = "http://127.0.0.1:8000/v1/responses"
        elif format_value == LLMFormat.ANTHROPIC.value:
            endpoint = "http://127.0.0.1:8000/v1/messages"
        elif format_value == LLMFormat.MISTRAL.value:
            endpoint = "http://127.0.0.1:8000/v1/chat/completions"
        elif format_value == LLMFormat.GOOGLE_CLOUD.value:
            endpoint = "http://127.0.0.1:8000/v1beta/models/{model}:generateContent"
        elif format_value == LLMFormat.COHERE.value:
            endpoint = "http://127.0.0.1:8000/v1/chat"
        else:
            endpoint = "http://127.0.0.1:8000/v1/chat/completions"

    request_model = str(settings.get("custom_api_request_model", "") if settings else "").strip() or model_name or "custom-model"

    if format_value == LLMFormat.ANTHROPIC.value:
        client = AnthropicClient(
            api_key=api_key,
            model_name=request_model,
            endpoint=endpoint,
            generation_params=generation_params,
            memory_manager=memory_manager,
            user_profile=user_profile,
            ene_profile=ene_profile,
            settings=settings,
            calendar_manager=calendar_manager,
            mood_manager=mood_manager,
            goal_manager=goal_manager,
        )
    elif format_value == LLMFormat.OPENAI_RESPONSE_API.value:
        client = OpenAIResponseAPIClient(
            api_key=api_key,
            model_name=request_model,
            endpoint=endpoint,
            provider_name="custom_api",
            generation_params=generation_params,
            memory_manager=memory_manager,
            user_profile=user_profile,
            ene_profile=ene_profile,
            settings=settings,
            calendar_manager=calendar_manager,
            mood_manager=mood_manager,
            goal_manager=goal_manager,
        )
    elif format_value == LLMFormat.MISTRAL.value:
        client = MistralClient(
            api_key=api_key,
            model_name=request_model,
            endpoint=endpoint,
            provider_name="custom_api",
            generation_params=generation_params,
            memory_manager=memory_manager,
            user_profile=user_profile,
            ene_profile=ene_profile,
            settings=settings,
            calendar_manager=calendar_manager,
            mood_manager=mood_manager,
            goal_manager=goal_manager,
        )
    elif format_value == LLMFormat.GOOGLE_CLOUD.value:
        client = GoogleCloudClient(
            api_key=api_key,
            model_name=request_model,
            endpoint=endpoint,
            generation_params=generation_params,
            memory_manager=memory_manager,
            user_profile=user_profile,
            ene_profile=ene_profile,
            settings=settings,
            calendar_manager=calendar_manager,
            mood_manager=mood_manager,
            goal_manager=goal_manager,
        )
    elif format_value == LLMFormat.COHERE.value:
        client = CohereClient(
            api_key=api_key,
            model_name=request_model,
            endpoint=endpoint,
            generation_params=generation_params,
            memory_manager=memory_manager,
            user_profile=user_profile,
            ene_profile=ene_profile,
            settings=settings,
            calendar_manager=calendar_manager,
            mood_manager=mood_manager,
            goal_manager=goal_manager,
        )
    elif format_value == LLMFormat.OLLAMA.value:
        client = OllamaClient(
            api_key=api_key,
            model_name=request_model,
            endpoint=endpoint,
            generation_params=generation_params,
            memory_manager=memory_manager,
            user_profile=user_profile,
            ene_profile=ene_profile,
            settings=settings,
            calendar_manager=calendar_manager,
            mood_manager=mood_manager,
            goal_manager=goal_manager,
        )
    else:
        client = OpenAICompatibleClient(
            api_key=api_key,
            model_name=request_model,
            endpoint=endpoint,
            provider_name="custom_api",
            generation_params=generation_params,
            memory_manager=memory_manager,
            user_profile=user_profile,
            ene_profile=ene_profile,
            settings=settings,
            calendar_manager=calendar_manager,
            mood_manager=mood_manager,
            goal_manager=goal_manager,
        )

    _apply_response_identity(
        client,
        "custom_api",
        _CUSTOM_RESPONSE_WIRE_FORMATS.get(format_value, "openai_chat"),
    )
    return client


PROVIDER_BUILDERS: Dict[str, ProviderBuilder] = {
    "gemini": _build_gemini_client,
    "openai": _build_openai_client,
    "openrouter": _build_openrouter_client,
    "deepseek": _build_deepseek_client,
    "anthropic": _build_anthropic_client,
    "ollama": _build_ollama_client,
    "custom_api": _build_custom_api_client,
}
_BUILTIN_PROVIDER_BUILDERS = dict(PROVIDER_BUILDERS)


# RisuAI의 모델/공급자 메타 관리 방식을 참고해,
# 실행 로직과 별개로 공급자 카탈로그를 유지한다.
PROVIDER_CATALOG: Dict[str, LLMProviderMeta] = {
    "gemini": LLMProviderMeta(
        provider="gemini",
        display_name="Google Gemini",
        format=LLMFormat.GEMINI,
        default_model="gemini-3-flash-preview",
        key_identifier="gemini",
        capabilities=[
            LLMCapability.IMAGE_INPUT,
            LLMCapability.AUDIO_INPUT,
            LLMCapability.VIDEO_INPUT,
            LLMCapability.STREAMING,
            LLMCapability.THINKING,
        ],
    ),
    "openai": LLMProviderMeta(
        provider="openai",
        display_name="OpenAI",
        format=LLMFormat.OPENAI_RESPONSE_API,
        default_model="gpt-4o-mini",
        key_identifier="openai",
        capabilities=[LLMCapability.IMAGE_INPUT, LLMCapability.STREAMING],
    ),
    "anthropic": LLMProviderMeta(
        provider="anthropic",
        display_name="Anthropic Claude",
        format=LLMFormat.ANTHROPIC,
        default_model=ANTHROPIC_DEFAULT_MODEL,
        key_identifier="anthropic",
        capabilities=[LLMCapability.IMAGE_INPUT, LLMCapability.STREAMING, LLMCapability.THINKING],
    ),
    "openrouter": LLMProviderMeta(
        provider="openrouter",
        display_name="OpenRouter",
        format=LLMFormat.OPENAI_COMPATIBLE,
        default_model="openai/gpt-4o-mini",
        key_identifier="openrouter",
        capabilities=[LLMCapability.IMAGE_INPUT, LLMCapability.STREAMING],
    ),
    "deepseek": LLMProviderMeta(
        provider="deepseek",
        display_name="DeepSeek",
        format=LLMFormat.OPENAI_COMPATIBLE,
        default_model="deepseek-chat",
        key_identifier="deepseek",
        capabilities=[LLMCapability.STREAMING, LLMCapability.THINKING],
    ),
    "ollama": LLMProviderMeta(
        provider="ollama",
        display_name="Ollama",
        format=LLMFormat.OLLAMA,
        default_model="llama3.1",
        key_identifier="ollama",
        capabilities=[],
    ),
    "custom_api": LLMProviderMeta(
        provider="custom_api",
        display_name="Custom API",
        format=LLMFormat.CUSTOM,
        default_model="",
        key_identifier="custom_api",
        capabilities=[LLMCapability.STREAMING],
        recommended=False,
    ),
}


def register_llm_provider(name: str, builder: ProviderBuilder):
    """외부 모듈에서 새 공급자를 등록할 때 사용."""
    normalized = (name or "").strip().lower()
    if not normalized:
        raise ValueError("Provider name cannot be empty")
    PROVIDER_BUILDERS[normalized] = builder


def get_supported_llm_providers() -> list[str]:
    return sorted(PROVIDER_BUILDERS.keys())


def get_llm_provider_catalog() -> dict[str, LLMProviderMeta]:
    return dict(PROVIDER_CATALOG)


def get_llm_provider_meta(provider: str) -> LLMProviderMeta | None:
    normalized = (provider or "").strip().lower()
    return PROVIDER_CATALOG.get(normalized)


def llm_requires_api_key(provider: str, settings=None) -> bool:
    """Ollama 포맷은 로컬·원격 모두 서버 정책에 따라 인증을 선택한다."""
    normalized = str(provider or "").strip().lower()
    return not (
        normalized == "ollama"
        or (normalized == "custom_api" and _normalized_custom_api_format(settings) == LLMFormat.OLLAMA.value)
    )


def _filter_builder_kwargs(builder: ProviderBuilder, kwargs: dict) -> dict:
    try:
        signature = inspect.signature(builder)
    except (TypeError, ValueError):
        return kwargs
    parameters = signature.parameters
    if any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return kwargs
    return {
        key: value
        for key, value in kwargs.items()
        if key in parameters
    }


def create_llm_client(
    config: LLMProviderConfig,
    *,
    memory_manager=None,
    knowledge_map_manager=None,
    user_profile=None,
    ene_profile=None,
    settings=None,
    calendar_manager=None,
    mood_manager=None,
    goal_manager=None,
) -> LLMClientProtocol:
    provider = (config.provider or "").strip().lower() or "gemini"
    builder = PROVIDER_BUILDERS.get(provider)
    if builder is None:
        supported = ", ".join(get_supported_llm_providers())
        raise ValueError(f"지원하지 않는 LLM 공급자입니다: {provider} (지원: {supported})")

    builder_kwargs = {
        "api_key": config.api_key,
        "model_name": config.model_name,
        "generation_params": config.generation_params or {},
        "memory_manager": memory_manager,
        "knowledge_map_manager": knowledge_map_manager,
        "user_profile": user_profile,
        "ene_profile": ene_profile,
        "settings": settings,
        "calendar_manager": calendar_manager,
        "mood_manager": mood_manager,
        "goal_manager": goal_manager,
    }
    client = builder(**_filter_builder_kwargs(builder, builder_kwargs))
    if _BUILTIN_PROVIDER_BUILDERS.get(provider) is builder:
        _apply_response_identity(client, provider)
    try:
        client.knowledge_map_manager = knowledge_map_manager
    except Exception:
        pass
    meta = PROVIDER_CATALOG.get(provider)
    if meta is not None:
        capability_values = {capability.value for capability in meta.capabilities}
        wire_format = getattr(client, "wire_format", None)
        if wire_format == "ollama":
            capability_values.discard(LLMCapability.STREAMING.value)
            if settings and settings.get("ollama_image_input_enabled", False) is True:
                capability_values.add(LLMCapability.IMAGE_INPUT.value)
        elif builder is _build_custom_api_client and wire_format in _CUSTOM_IMAGE_WIRE_FORMATS:
            capability_values.add(LLMCapability.IMAGE_INPUT.value)
        try:
            client.llm_capabilities = {
                capability.value: capability.value in capability_values
                for capability in LLMCapability
            }
            client.supports_image_input = bool(client.llm_capabilities[LLMCapability.IMAGE_INPUT.value])
            if _BUILTIN_PROVIDER_BUILDERS.get(provider) is builder:
                # 수동 첨부와 별도로 선택한 서버의 화면 전송 기능을 사용한다.
                wire_supports_screen = (
                    client.supports_image_input if wire_format in {"gemini", "ollama"}
                    else getattr(client, "supports_screen_transport", False)
                )
                client.screen_model_supported = wire_supports_screen and supports_screen_model(provider, client.model_name)
        except Exception:
            pass
    return client

"""HTTP 공급자별 생성자와 실제 요청 메서드를 한 표로 관리한다."""

from src.ai.http_llm_clients import (
    AnthropicClient, CohereClient, GoogleCloudClient, MistralClient, OllamaClient,
    OpenAICompatibleClient, OpenAIResponseAPIClient,
)
from tests.http_structured_fixtures import structured_settings


HTTP_WIRES = {
    "openai_chat": (OpenAICompatibleClient, "_request_openai", "/v1/chat/completions"),
    "openai_responses": (OpenAIResponseAPIClient, "_request_responses", "/v1/responses"),
    "mistral": (MistralClient, "_request_openai", "/v1/chat/completions"),
    "google_cloud": (GoogleCloudClient, "_request_google", "/v1beta/models/{model}:generateContent"),
    "cohere": (CohereClient, "_request_cohere", "/v1/chat"),
    "anthropic": (AnthropicClient, "_request_anthropic", "/v1/messages"),
    "ollama": (OllamaClient, "_request_ollama", "/api/chat"),
}
_NATIVE_ORIGINS = {
    "openai_chat": "https://api.openai.com",
    "openai_responses": "https://api.openai.com",
    "anthropic": "https://api.anthropic.com",
    "ollama": "http://localhost:11434",
}


def make_http_client(wire, *, structured=False, **overrides):
    client_type, _, path = HTTP_WIRES[wire]
    origin = _NATIVE_ORIGINS.get(wire, "https://example.com") if structured else "https://example.com"
    options = dict(api_key="synthetic-key", model_name="synthetic-model", endpoint=origin + path)
    if wire == "openai_chat":
        options["provider_name"] = "openai" if structured else "compat"
    elif wire == "mistral":
        options["provider_name"] = "custom_api" if structured else "mistral"
    if structured:
        options["settings"] = structured_settings()
    return client_type(**(options | overrides))


def final_request(client, wire, prompt):
    content = [{"type": "text", "text": prompt}] if wire == "anthropic" else prompt
    return getattr(client, HTTP_WIRES[wire][1])(content)

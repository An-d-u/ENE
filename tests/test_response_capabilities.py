from dataclasses import replace
import hashlib
import json

import pytest
import requests

import src.ai.http_llm_common as response_capabilities
from src.ai.http_llm_common import (
    ResponseCapabilityRegistry,
    build_capability_key,
    is_explicit_structured_output_unsupported,
    resolve_response_mode,
)
from src.ai.response_protocol import (
    LIFE_RECORD_SCHEMA_ID,
    LIFE_RECORD_SCHEMA_VERSION,
    LLMRequestKind,
    ProviderProfile,
    ProviderRefusalError,
    RESPONSE_ENVELOPE_SCHEMA_ID,
    RESPONSE_ENVELOPE_SCHEMA_VERSION,
    ResponseMode,
)


SCHEMA = ResponseMode.JSON_SCHEMA
JSON_OBJECT = ResponseMode.JSON_OBJECT
TOOL = ResponseMode.STRICT_TOOL
LEGACY = ResponseMode.LEGACY_TAGS


def profile(provider, wire_format, endpoint="", model="synthetic-model"):
    return ProviderProfile(provider=provider, wire_format=wire_format, endpoint=endpoint, model=model)


OPENAI = profile("openai", "openai_responses", "https://api.openai.com/v1/responses")
OPENROUTER = profile("openrouter", "openai_chat", "https://openrouter.ai/api/v1/chat/completions")
DEEPSEEK = profile("deepseek", "openai_chat", "https://api.deepseek.com/chat/completions")
DEEPSEEK_BETA = replace(DEEPSEEK, endpoint="https://api.deepseek.com/beta/chat/completions")
OLLAMA = profile("ollama", "ollama", "http://127.0.0.1:11434/api/chat")
CUSTOM = replace(OPENAI, provider="custom_api")
CUSTOM_URL = "https://synthetic.invalid/v1/generate"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"


class SyntheticErrorResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text
        self.json_accessed = False

    def json(self):
        self.json_accessed = True
        return {"error": {"message": self.text}}


def http_error(status, body):
    return requests.HTTPError(f"synthetic_http_{status}", response=SyntheticErrorResponse(status, body))


def unsupported(body, *, status=400, current=None, mode=None):
    return is_explicit_structured_output_unsupported(
        http_error(status, body), profile=current, response_mode=mode
    )


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        (profile("openai", "openai_responses"), SCHEMA),
        (profile("openrouter", "openai_chat"), SCHEMA),
        (profile("deepseek", "openai_chat"), JSON_OBJECT),
        (profile("anthropic", "anthropic"), SCHEMA),
        (OLLAMA, SCHEMA),
        (replace(OLLAMA, endpoint="http://localhost:11434/api/chat"), SCHEMA),
        (replace(OLLAMA, endpoint="https://ollama.com/api/chat"), SCHEMA),
        (CUSTOM, SCHEMA),
        (profile("custom_api", "openai_chat", OPENAI_CHAT_URL), SCHEMA),
        (replace(OPENROUTER, provider="custom_api"), SCHEMA),
        (replace(DEEPSEEK, provider="custom_api"), JSON_OBJECT),
        (replace(DEEPSEEK_BETA, provider="custom_api"), TOOL),
        (profile("custom_api", "anthropic", "https://api.anthropic.com/v1/messages"), SCHEMA),
        (profile("custom_api", "ollama", "http://[::1]:11434/api/chat"), SCHEMA),
        (profile("custom_api", "synthetic-unimplemented", CUSTOM_URL), LEGACY),
        (replace(OPENAI, endpoint=OPENROUTER.endpoint), LEGACY),
        (replace(OPENROUTER, endpoint=OPENAI_CHAT_URL), LEGACY),
        (profile("anthropic", "anthropic", OPENAI.endpoint), LEGACY),
        (replace(OPENAI, endpoint="https://synthetic.invalid/v1/responses"), LEGACY),
    ],
    ids=[
        "openai-default",
        "openrouter-default",
        "deepseek-default",
        "anthropic-default",
        "ollama-ipv4",
        "ollama-localhost",
        "ollama-remote",
        "custom-openai-responses",
        "custom-openai-chat",
        "custom-openrouter",
        "custom-deepseek",
        "custom-deepseek-beta",
        "custom-anthropic",
        "custom-ollama-ipv6",
        "unknown-wire",
        "openai-on-router",
        "router-on-openai",
        "anthropic-on-openai",
        "named-unofficial",
    ],
)
def test_resolver_selects_mode_from_provider_wire_and_endpoint_without_network(
    current, expected, monkeypatch
):
    def unexpected_probe(*args, **kwargs):
        pytest.fail("응답 방식 선택 중 네트워크 요청이 발생했습니다.")

    monkeypatch.setattr(requests.sessions.Session, "request", unexpected_probe)
    assert resolve_response_mode(current) is expected
    assert resolve_response_mode(current, configured_mode="legacy") is LEGACY


@pytest.mark.parametrize(
    "wire", ["openai_chat", "openai_responses", "anthropic", "mistral", "google_cloud", "cohere", "ollama"]
)
def test_custom_gateway_tries_each_supported_wire_format(wire):
    assert resolve_response_mode(profile("custom_api", wire, CUSTOM_URL)) is SCHEMA


def test_invalid_configured_mode_is_rejected():
    with pytest.raises(ValueError, match="structured response mode"):
        resolve_response_mode(OPENAI, configured_mode="native")


def test_capability_key_uses_process_local_fingerprint_without_raw_endpoint(monkeypatch):
    endpoint = f"{CUSTOM_URL}?token=synthetic-secret"
    current = replace(CUSTOM, endpoint=endpoint)
    registry = ResponseCapabilityRegistry()
    secret_name = "_CAPABILITY_ENDPOINT_FINGERPRINT_KEY"
    monkeypatch.setattr(response_capabilities, secret_name, b"a" * 32)
    key = build_capability_key(current)
    registry.mark_legacy(key)

    assert key.endpoint_fingerprint
    assert build_capability_key(current).endpoint_fingerprint == key.endpoint_fingerprint
    assert key.endpoint_fingerprint != hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
    assert endpoint not in key.endpoint_fingerprint
    for value in (key, current, registry):
        assert endpoint not in repr(value)

    monkeypatch.setattr(response_capabilities, secret_name, b"b" * 32)
    assert build_capability_key(current).endpoint_fingerprint != key.endpoint_fingerprint


def test_capability_key_defaults_to_final_reply_and_life_record_is_isolated():
    final = build_capability_key(OPENAI)
    life = build_capability_key(
        OPENAI,
        request_kind=LLMRequestKind.LIFE_RECORD,
        schema_id=LIFE_RECORD_SCHEMA_ID,
        schema_version=LIFE_RECORD_SCHEMA_VERSION,
    )
    registry = ResponseCapabilityRegistry()
    registry.mark_legacy(final)

    assert (final.request_kind, final.schema_id, final.schema_version) == (
        LLMRequestKind.FINAL_REPLY,
        RESPONSE_ENVELOPE_SCHEMA_ID,
        RESPONSE_ENVELOPE_SCHEMA_VERSION,
    )
    assert (life.request_kind, life.schema_id, life.schema_version) == (
        LLMRequestKind.LIFE_RECORD,
        LIFE_RECORD_SCHEMA_ID,
        LIFE_RECORD_SCHEMA_VERSION,
    )
    assert life != final
    assert registry.resolve(OPENAI) is LEGACY
    assert registry.resolve(OPENAI, capability_key=life) is SCHEMA


@pytest.mark.parametrize(
    ("base", "other", "expected"),
    [
        (CUSTOM, OPENAI, SCHEMA),
        (CUSTOM, replace(CUSTOM, model="synthetic-other"), SCHEMA),
        (CUSTOM, replace(CUSTOM, wire_format="openai_chat"), SCHEMA),
        (CUSTOM, replace(CUSTOM, endpoint=CUSTOM.endpoint + " "), SCHEMA),
        (DEEPSEEK, replace(DEEPSEEK, endpoint="https://api.deepseek.com/v1/chat/completions"), JSON_OBJECT),
        (OPENROUTER, replace(OPENROUTER, provider="custom_api"), SCHEMA),
        (OPENROUTER, replace(OPENROUTER, endpoint="https://OPENROUTER.ai/api/v1/chat/completions"), SCHEMA),
        (OPENROUTER, replace(OPENROUTER, model="synthetic-other"), SCHEMA),
    ],
    ids=[
        "provider",
        "model",
        "wire-format",
        "raw-trailing-space",
        "deepseek-path",
        "router-provider",
        "router-host-case",
        "router-model",
    ],
)
def test_legacy_cache_isolates_each_profile_dimension_and_clear_restores_default(base, other, expected):
    base_key, other_key = build_capability_key(base), build_capability_key(other)
    assert base_key != other_key
    assert (base_key.endpoint_fingerprint == other_key.endpoint_fingerprint) is (
        base.endpoint == other.endpoint
    )
    assert base_key.wire_format == base.wire_format and other_key.wire_format == other.wire_format

    registry = ResponseCapabilityRegistry()
    registry.mark_legacy(base_key)
    assert registry.resolve(base) is LEGACY
    assert registry.resolve(other) is expected
    assert repr(registry) == "ResponseCapabilityRegistry(legacy_overrides=1)"
    registry.clear()
    assert repr(registry) == "ResponseCapabilityRegistry(legacy_overrides=0)"
    registry.mark_legacy(other_key)
    assert registry.resolve(base) is (JSON_OBJECT if base == DEEPSEEK else SCHEMA)
    assert repr(registry) == "ResponseCapabilityRegistry(legacy_overrides=1)"


@pytest.mark.parametrize("current", [CUSTOM, OPENROUTER], ids=["custom", "router"])
def test_legacy_cache_isolates_its_schema_version(current):
    registry = ResponseCapabilityRegistry()
    key = build_capability_key(current)
    registry.mark_legacy(key)
    assert build_capability_key(current, schema_version="2") != key
    assert registry.resolve(current, schema_version="2") is SCHEMA


@pytest.mark.parametrize(
    "override",
    [{"schema_id": "synthetic-other"}, {"request_kind": LLMRequestKind.LIFE_RECORD}],
    ids=["schema-id", "request-kind"],
)
def test_legacy_cache_isolates_schema_id_and_request_kind_independently(override):
    registry = ResponseCapabilityRegistry()
    registry.mark_legacy(build_capability_key(OPENAI))
    assert registry.resolve(OPENAI, capability_key=build_capability_key(OPENAI, **override)) is SCHEMA


@pytest.mark.parametrize(
    ("status_code", "body"),
    [
        (400, "unknown parameter: response_format.json_schema"),
        (404, "unsupported parameter: text.format"),
        (422, "unknown field 'output_config.format'"),
        (400, "response_format is unsupported"),
        (400, "parameter 'response_format' is not supported"),
        (400, 'field "output_config.format" is unsupported'),
        (400, "unknown field: response_format."),
        (400, "unsupported parameter: text.format."),
        (400, '"response_format" is not supported'),
        (400, "The model does not support response_format"),
        (400, "Model synthetic-v1 does not support response_format"),
        (400, "The model does not support the response_format parameter"),
        (400, "Model 'synthetic-v1' does not support response_format"),
        (400, 'Model "synthetic-v1" does not support response_format'),
        (400, "Model `synthetic-v1` does not support response_format"),
        (400, "unknown field: response_format.type"),
        (400, "unknown field: text.format.type"),
        (400, "unknown field: output_config.format.schema"),
        (400, "unknown parameter: response_json_schema"),
        (400, "invalid schema; unknown parameter: response_format"),
        (400, "unknown field: response_format.json_schema.strict"),
        (400, "unknown field: response_format.json_schema.schema"),
        (400, "unknown field: response_format.json_schema.name"),
        (400, "unknown field: text.format.strict"),
        (400, "unknown field: text.format.schema"),
        (400, "unknown field: text.format.name"),
        (400, "unknown field: output_config.format.type"),
    ],
)
def test_direct_structured_parameter_errors_are_explicitly_unsupported(status_code, body):
    assert unsupported(body, status=status_code)


@pytest.mark.parametrize(
    "body",
    [
        "Invalid parameter: response_format is not supported with this model.",
        "Invalid parameter: response_format of type json_schema is not supported with this model.",
        "Invalid parameter: 'response_format' of type 'json_schema' is not supported with this model.",
        'Invalid parameter: "response_format" of type "json_schema" is not supported with this model.',
        "This model does not support response_format parameter.",
        "Invalid parameter: response_format. This parameter is not supported with this model.",
    ],
)
def test_openai_reports_unsupported_response_format(body):
    assert unsupported(body, current=OPENAI, mode=SCHEMA)


@pytest.mark.parametrize(
    ("type_name", "expected"),
    [
        ("json_schema", True),
        ("'json_schema'", True),
        ('"json_schema"', True),
        ("`json_schema`", True),
        ("xml", False),
        ("'arbitrary_type'", False),
        ('"json"', False),
    ],
)
def test_response_format_type_modifier_is_bounded(type_name, expected):
    body = f"Invalid parameter: response_format of type {type_name} is not supported."
    assert unsupported(body, current=OPENAI, mode=SCHEMA) is expected


def test_deepseek_json_object_type_modifier_is_explicit():
    body = "Invalid parameter: 'response_format' of type 'json_object' is not supported."
    assert unsupported(body, current=profile("deepseek", "openai_chat"), mode=JSON_OBJECT)


NO_ROUTE = "No endpoints found that support the requested parameters."


@pytest.mark.parametrize(
    ("current", "status", "body", "mode", "expected"),
    [
        (OPENROUTER, 404, json.dumps({"error": {"message": NO_ROUTE}}), SCHEMA, True),
        (replace(OPENROUTER, provider="openai"), 404, NO_ROUTE, SCHEMA, False),
        (OPENROUTER, 429, NO_ROUTE, SCHEMA, False),
        (OPENROUTER, 503, NO_ROUTE, SCHEMA, False),
        (OPENROUTER, 404, "No endpoints found.", SCHEMA, False),
        (
            OPENROUTER,
            404,
            "No endpoints found that support the requested parameters: schema validation failed.",
            SCHEMA,
            False,
        ),
        (
            replace(OPENROUTER, endpoint="https://synthetic.invalid/v1/chat/completions"),
            404,
            NO_ROUTE,
            SCHEMA,
            False,
        ),
        (OPENROUTER, 404, NO_ROUTE, JSON_OBJECT, False),
    ],
    ids=[
        "official",
        "provider",
        "rate-limit",
        "server-error",
        "generic-message",
        "schema-error",
        "gateway",
        "wrong-mode",
    ],
)
def test_openrouter_requires_exact_official_status_message_and_mode(current, status, body, mode, expected):
    assert unsupported(body, status=status, current=current, mode=mode) is expected


@pytest.mark.parametrize(
    "body",
    [
        r'{"message":"\"response_format\" is not supported"}',
        r'{"error":{"message":"\"response_format\" is not supported"}}',
        r'{"error":"\"response_format\" is not supported"}',
        r'{"message":"Model \"synthetic-v1\" does not support response_format"}',
        r'{"message":"Model \"model@prod\" does not support response_format"}',
        r'{"message":"Model model@prod does not support response_format"}',
        r'{"message":"Model model+prod does not support response_format"}',
    ],
)
def test_json_message_escaped_quotes_are_matched_locally(body):
    assert unsupported(body)


@pytest.mark.parametrize(
    "body",
    [
        r'{"detail":"unknown parameter: response_format"}',
        r'{"error":{"detail":"unknown field: response_format"}}',
    ],
)
def test_json_exact_error_detail_fields_are_matched(body):
    assert unsupported(body)


@pytest.mark.parametrize(
    "body",
    [
        "(response_format) is unsupported",
        "response_format: unsupported",
        "The response_format parameter is not supported.",
        r'{"message":"(response_format) is unsupported"}',
        r'{"message":"response_format: unsupported"}',
        r'{"message":"The response_format parameter is not supported."}',
        "Error: response_format is unsupported",
        "API error: response_format is unsupported",
        "Request error: response_format is unsupported",
        "Bad request: response_format is unsupported",
        "Bad request: parameter response_format is not supported",
        "\ufeffresponse_format is unsupported",
    ],
)
def test_anchored_parameter_assertion_allows_bounded_punctuation(body):
    assert unsupported(body)


@pytest.mark.parametrize(
    "body",
    [
        r'{"message":"Model \"synthetic-v1\" does not support format"}',
        "unknown field: format",
        "unknown field: format.",
        "Model synthetic-v1 does not support format for schema-constrained output",
        r'{"error":{"message":"unknown field: format for schema output"}}',
        r'{"error":{"message":"unknown field: format"}}',
        "invalid schematic: unknown field: format",
        r'{"schema_error":"x","message":"unknown field: format"}',
        "invalid fooschema: unknown field: format",
        "schema_error metadata: unknown field: format",
        "validation_state schema: unknown field: format",
        "schema invalid_state: unknown field: format",
        "schema validated successfully: unknown field: format",
        "unsupported_schema property: unknown field: format",
        "unsupported-schema-property: unknown field: format",
    ],
)
def test_ollama_format_errors_require_matching_native_context(body):
    assert unsupported(body, current=OLLAMA, mode=SCHEMA)


@pytest.mark.parametrize(
    "body",
    [
        "unknown parameter: tool_choice",
        "unsupported parameter: tools",
        "unknown field: strict",
        "unknown parameter: tool_choice for schema-constrained output",
    ],
)
def test_strict_tool_errors_require_matching_mode_context(body):
    assert unsupported(body, current=DEEPSEEK_BETA, mode=TOOL)


@pytest.mark.parametrize(
    "current, mode", [(None, None), (OPENAI, SCHEMA)], ids=["no-context", "unrelated-context"]
)
@pytest.mark.parametrize(
    "body",
    [
        "unknown field: format",
        "unsupported parameter: tools",
        "unknown field: strict",
        "unknown parameter: tool_choice",
    ],
)
def test_contextual_parameters_never_downgrade_without_matching_attempt(body, current, mode):
    assert unsupported(body, current=current, mode=mode) is False


@pytest.mark.parametrize(
    "body",
    [
        "invalid schema for response_format.json_schema",
        "unsupported schema keyword in response_format.json_schema",
        "response_format contains unsupported schema property",
        "malformed JSON returned for response_format",
        "provider refusal while using response_format",
        "unknown parameter: temperature",
        "unsupported model field",
        "unsupported image format",
        "unsupported strict safety policy",
        "unknown parameter: response_formatting",
        "unknown parameter: response_format_extra",
        "unsupported parameter: response_schema_extra",
        "unknown parameter: response_format.other",
        "unsupported field: output_config.temperature",
        "unknown field: text.format.other",
        "unknown parameter: response_format[other]",
        "unknown field: response_format/other",
        "unsupported parameter: response_format-other",
        "unknown field: response_json_schema.other",
        "unknown field: response_format.json_schema.type",
        "unknown field: reply",
        "Model probably does not support response_format",
        "API documentation does not support response_format examples",
        'If "response_format" is unsupported, use legacy tags',
        "Check whether response_format is unsupported",
        "It is possible that the model does not support response_format",
        r'{"message":"If \"response_format\" is unsupported, use legacy tags"}',
        "If (response_format) is unsupported, use legacy tags",
        "Check whether response_format: unsupported",
        "response_format may be unsupported",
        "response_format probably is unsupported",
        r"\"response_format\" is not supported",
        r'{"message":"validation failed","diagnostic":"{\"message\":\"response_format is unsupported\"}"}',
        "If unknown parameter: response_format, use legacy tags",
        "Check whether unknown field: response_format is returned",
        "It may report unsupported parameter: response_format",
        "This may be an unknown parameter: response_format",
        "This might report unknown field: response_format",
        "There could be unsupported parameter: response_format",
        "This is not an unknown parameter: response_format",
        "No unknown parameter: response_format was returned",
        "Not an unsupported field: response_format",
        "Possibly unknown parameter: response_format",
        "Probably unsupported field: response_format",
        "Perhaps unknown parameter: response_format",
        "Maybe unsupported parameter: response_format",
        "For example, unknown field: response_format",
        "Example: unknown parameter: response_format",
        "The API documentation says unknown parameter: response_format",
        "Documentation example: unknown parameter: response_format",
        "docs example: unsupported field: response_format",
        r'{"message":"If unknown parameter: response_format, use tags"}',
        r'{"diagnostic":"unknown parameter: response_format"}',
        "\ufeff" r'{"diagnostic":"unknown parameter: response_format"}',
        r'{"diagnostic":"unknown parameter: response_format"',
        r'[{"message":"unknown parameter: response_format"}]',
        "Error: If unknown parameter: response_format, use tags",
        r'{"detail":"If unknown parameter: response_format, use tags"}',
        r'{"error":{"detail":"Documentation example: unknown field: response_format"}}',
        r'{"detail":{"message":"unknown parameter: response_format"}}',
        r'{"error":{"detail":{"message":"unknown parameter: response_format"}}}',
        r'{"message":"unknown parameter: response_format"',
    ],
)
def test_non_capability_400_errors_never_downgrade(body):
    assert unsupported(body) is False


@pytest.mark.parametrize(
    "body",
    [
        "invalid schema: unknown field: format",
        "malformed schema: unknown field: format",
        "schema validation failed: unknown field: format",
        "schema is invalid: unknown field: format",
        "schema failed validation: unknown field: format",
        "invalid response schema: unknown field: format",
        "invalid_schema: unknown field: format",
        "response_schema is invalid: unknown field: format",
        "validation failed for schema: unknown field: format",
        "failed to validate schema: unknown field: format",
        "failed to validate response_schema: unknown field: format",
        "schema failed to validate: unknown field: format",
        "schema mismatch: unknown field: format",
        "schema error: unknown field: format",
        "error in schema: unknown field: format",
        "schema rejected: unknown field: format",
        "Could not parse schema: unknown field: format",
        "Cannot parse schema: unknown field: format",
        "Failed to parse schema: unknown field: format",
        "error validating schema: unknown field: format",
        "unsupported schema keyword: unknown field: format",
        "unsupported schema feature: unknown field: format",
        "Unable to parse schema: unknown field: format",
        "Failed parsing the schema: unknown field: format",
        "The schema could not be parsed: unknown field: format",
        "schema is not valid: unknown field: format",
        "the schema has an error: unknown field: format",
        "unsupported schema property: unknown field: format",
        "unsupported keyword in schema: unknown field: format",
        "schema feature is unsupported: unknown field: format",
        "schema violates a constraint: unknown field: format",
        "constraint was violated by schema: unknown field: format",
    ],
)
def test_invalid_schema_is_not_an_unsupported_ollama_format(body):
    assert unsupported(body, current=OLLAMA, mode=SCHEMA) is False


@pytest.mark.parametrize(
    "failure",
    [
        http_error(429, "unknown parameter: response_format"),
        requests.Timeout("synthetic_timeout"),
        http_error(503, "unknown field: output_config.format"),
        ProviderRefusalError(),
        ValueError("malformed_output"),
        ValueError("invalid_schema"),
        ValueError("unknown parameter: response_format"),
        requests.HTTPError("unknown parameter: response_format"),
        requests.HTTPError(
            "unknown parameter: response_format", response=SyntheticErrorResponse(400, "unrelated body")
        ),
        http_error(401, "unknown parameter: response_format"),
        http_error(403, "unsupported parameter: output_config.format"),
    ],
    ids=[
        "rate-limit",
        "timeout",
        "server-error",
        "refusal",
        "malformed",
        "schema",
        "non-http-parameter",
        "missing-http-response",
        "exception-text-only",
        "unauthorized",
        "forbidden",
    ],
)
def test_only_the_http_status_and_body_can_prove_explicit_unsupported(failure):
    assert is_explicit_structured_output_unsupported(failure) is False


def test_classifier_reads_only_response_text_and_does_not_log_or_cache_private_body(caplog):
    diagnostic = "synthetic private diagnostic"
    raw = f"unknown parameter: response_format.json_schema; {diagnostic}"
    failure = http_error(400, raw)
    registry = ResponseCapabilityRegistry()

    assert is_explicit_structured_output_unsupported(failure) is True
    assert failure.response.json_accessed is False
    key = build_capability_key(OPENAI)
    registry.mark_legacy(key)
    assert registry.resolve(OPENAI) is LEGACY
    assert diagnostic not in caplog.text
    assert diagnostic not in repr(key) and diagnostic not in repr(registry)

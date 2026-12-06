import asyncio

import pytest
import requests

from src.ai import http_llm_common
from src.ai.http_llm_common import (
    _raise_for_status_with_detail,
    is_explicit_structured_output_unsupported,
)
from src.ai.response_protocol import (
    LIFE_RECORD_SCHEMA_ID,
    LIFE_RECORD_SCHEMA_VERSION,
    LLMRequestKind,
)
from tests.http_provider_fixtures import HTTP_WIRES, final_request, make_http_client
from tests.privacy_assertions import assert_private, assert_private_error, assert_private_life_error


RAW_BODY_SENTINEL = "unknown parameter: response_format SYNTHETIC-RAW-BODY-SENTINEL"
ENDPOINT_SENTINEL = "synthetic-endpoint-secret"
API_KEY_SENTINEL = "synthetic-api-key-secret"
PROMPT_SENTINEL = "SYNTHETIC-ORIGINAL-PROMPT-SENTINEL"
ORIGINAL_ERROR_SENTINEL = "SYNTHETIC-ORIGINAL-HTTP-ERROR-SENTINEL"
NESTED_CAUSE_SENTINEL = "SYNTHETIC-NESTED-CAUSE-SENTINEL"

BODY_SECRETS = (ORIGINAL_ERROR_SENTINEL, RAW_BODY_SENTINEL, ENDPOINT_SENTINEL, API_KEY_SENTINEL, PROMPT_SENTINEL)
SECRETS = (*BODY_SECRETS, NESTED_CAUSE_SENTINEL)


class _LeakyResponse:
    status_code = 422
    text = RAW_BODY_SENTINEL

    def raise_for_status(self):
        try:
            raise ValueError(NESTED_CAUSE_SENTINEL)
        except ValueError as cause:
            raise requests.HTTPError(" ".join(BODY_SECRETS), response=self) from cause


class _ExplodingProvider:
    def __str__(self):
        raise RuntimeError(API_KEY_SENTINEL)


class _ExplodingStatus:
    def __int__(self):
        raise RuntimeError(RAW_BODY_SENTINEL)


class _LeakyJSONResponse:
    status_code = 200
    text = RAW_BODY_SENTINEL

    def raise_for_status(self):
        return None

    def json(self):
        raise ValueError(RAW_BODY_SENTINEL)


@pytest.fixture(params=HTTP_WIRES)
def transport(request):
    wire = request.param
    origin = "http://127.0.0.1:11434" if wire == "ollama" else "https://example.invalid"
    endpoint = f"{origin}/{ENDPOINT_SENTINEL}"
    if wire != "google_cloud":
        endpoint += f"?key={API_KEY_SENTINEL}"
    # Google은 실제 요청을 만들 때 URL에 키를 추가한다.
    provider = wire if wire in {"anthropic", "ollama"} else "custom_api"
    overrides = {"provider_name": provider} if wire in {"openai_chat", "openai_responses", "mistral"} else {}
    client = make_http_client(wire, endpoint=endpoint, api_key=API_KEY_SENTINEL, **overrides)
    return wire, provider, client


@pytest.fixture(params=("final", "one_shot"))
def invoke(transport, request):
    wire, _, client = transport
    if request.param == "final":
        return lambda: final_request(client, wire, PROMPT_SENTINEL)
    return lambda: client._request_one_shot_raw(PROMPT_SENTINEL, request_kind=LLMRequestKind.SUMMARY)


def test_structured_one_shot_request_repr_hides_all_sensitive_fields():
    request = http_llm_common.StructuredOneShotRequest(
        kind=LLMRequestKind.LIFE_RECORD,
        prompt=PROMPT_SENTINEL,
        system_instruction=f"{API_KEY_SENTINEL} {NESTED_CAUSE_SENTINEL}",
        schema={"description": RAW_BODY_SENTINEL},
        schema_id=LIFE_RECORD_SCHEMA_ID,
        schema_version=LIFE_RECORD_SCHEMA_VERSION,
    )

    assert_private(repr(request), (PROMPT_SENTINEL, API_KEY_SENTINEL, NESTED_CAUSE_SENTINEL, RAW_BODY_SENTINEL))
    assert request.schema == {"description": RAW_BODY_SENTINEL}


@pytest.mark.parametrize("wire", ["openai_chat", "openai_responses", "anthropic"])
@pytest.mark.parametrize("response", [_LeakyResponse(), _LeakyJSONResponse()], ids=["status", "json"])
def test_native_life_record_errors_drop_sensitive_cause_and_context(monkeypatch, capsys, wire, response):
    client = make_http_client(wire, structured=True, api_key=API_KEY_SENTINEL, settings=None)
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: response)
    with pytest.raises(RuntimeError) as exc_info:
        asyncio.run(client.generate_life_record_once(PROMPT_SENTINEL))

    assert_private_life_error(exc_info.value, capsys, SECRETS)


def test_http_provider_errors_hide_sensitive_content_and_keep_classifier_body(monkeypatch, capsys, transport, invoke):
    response = _LeakyResponse()
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: response)
    with pytest.raises(requests.HTTPError) as exc_info:
        invoke()

    failure = exc_info.value
    _, provider, _ = transport
    assert_private_error(failure, capsys, SECRETS)
    assert str(failure) == f"provider={provider} status=422 category=http_error"
    assert failure.response is response
    assert failure.response.text == RAW_BODY_SENTINEL
    assert is_explicit_structured_output_unsupported(failure) is True


@pytest.mark.parametrize("error_type", [requests.ConnectionError, requests.Timeout, requests.RequestException])
def test_http_provider_network_errors_hide_request_and_cause(monkeypatch, capsys, transport, invoke, error_type):
    attempted_urls = []

    def raise_network_error(url, **kwargs):
        attempted_urls.append(url)
        try:
            raise ValueError(NESTED_CAUSE_SENTINEL)
        except ValueError as cause:
            raise error_type(" ".join((ORIGINAL_ERROR_SENTINEL, RAW_BODY_SENTINEL, url, PROMPT_SENTINEL))) from cause

    monkeypatch.setattr(requests, "post", raise_network_error)
    with pytest.raises(error_type) as exc_info:
        invoke()

    wire, provider, _ = transport
    assert_private_error(exc_info.value, capsys, SECRETS)
    if wire == "google_cloud":
        assert f"?key={API_KEY_SENTINEL}" in attempted_urls[0]
    assert str(exc_info.value) == f"provider={provider} status=unknown category=network_error"


@pytest.mark.parametrize(
    ("provider_name", "status_code", "expected_provider", "expected_status"),
    [
        (_ExplodingProvider(), 422, "unknown", "422"),
        ("custom_api", _ExplodingStatus(), "custom_api", "unknown"),
        ("custom_api", float("inf"), "custom_api", "unknown"),
    ],
)
def test_http_status_error_uses_safe_fallback_for_malformed_metadata(
    capsys, provider_name, status_code, expected_provider, expected_status,
):
    response = _LeakyResponse()
    response.status_code = status_code

    with pytest.raises(requests.HTTPError) as exc_info:
        _raise_for_status_with_detail(response, provider_name)

    failure = exc_info.value
    assert_private_error(failure, capsys, SECRETS)
    assert str(failure) == (
        f"provider={expected_provider} status={expected_status} category=http_error"
    )
    assert failure.response is response

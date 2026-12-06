from __future__ import annotations

from copy import deepcopy
import json

import requests

from tests.structured_response_fixtures import structured_settings as structured_settings, valid_envelope_json


class DummyHTTPResponse:
    def __init__(self, body=None, *, status_code: int = 200, text: str = ""):
        self._body = body if body is not None else {}
        self.status_code = status_code
        self.text = text or json.dumps(self._body, ensure_ascii=False)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(
                f"synthetic HTTP {self.status_code}",
                response=self,
            )


def capture_http_posts(monkeypatch, *responses):
    """전송 당시의 요청을 보관하고 준비한 HTTP 본문, 응답 객체 또는 예외를 순서대로 돌려준다."""
    requests_sent = []
    outcomes = iter(responses)

    def post(url, *, headers=None, json=None, timeout=None):
        requests_sent.append(deepcopy({"url": url, "headers": headers, "json": json, "timeout": timeout}))
        outcome = next(outcomes)
        if isinstance(outcome, BaseException):
            raise outcome
        return DummyHTTPResponse(outcome) if isinstance(outcome, dict) else outcome

    monkeypatch.setattr(requests, "post", post)
    return requests_sent


def native_final_reply(reply: str = "검증된 합성 표시 답변") -> str:
    return valid_envelope_json(reply=reply)


def legacy_final_reply(reply: str = "검증된 합성 표시 답변") -> str:
    return (
        "[analysis]\nuser_intent=synthetic\n[/analysis]\n"
        f"{reply} [normal]"
    )


def install_client_request_sequence(monkeypatch, client, method_name, outcomes):
    records = []
    queue = list(outcomes)

    def fake_request(*_args, request_descriptor=None, **_kwargs):
        records.append(request_descriptor)
        outcome = queue.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(client, method_name, fake_request)
    return records


def explicit_unsupported_error() -> requests.HTTPError:
    response = DummyHTTPResponse(
        status_code=400,
        text=json.dumps(
            {"error": {"message": "Unknown parameter: response_format"}}
        ),
    )
    return requests.HTTPError("synthetic unsupported", response=response)

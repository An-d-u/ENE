import asyncio
from datetime import timedelta

import pytest

from src.ai.response_protocol import (
    MAX_SAFE_TOKEN_COUNT, OneShotGenerationResult, OneShotTokenUsage, ResponseStatus,
)
from src.core.bridge_workers import LifeRecordGenerationRequest, LifeRecordWorker
from tests.life_record_runtime_fixtures import END, START, valid_output


PROMPT = "SYNTHETIC-LIFE-PROMPT"
GAP = valid_output(start=START + timedelta(hours=1))


def _one_shot(text, *, status=ResponseStatus.COMPLETE, usage=(1, 2, 3), finish_reason="stop"):
    return OneShotGenerationResult(
        text=text, status=status, finish_reason=finish_reason, token_usage=OneShotTokenUsage(*usage),
    )


class _Client:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []
        self.history = ["synthetic-existing-history"]

    async def generate_life_record_once(self, prompt):
        self.prompts.append(prompt)
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _request(**changes):
    return LifeRecordGenerationRequest(**{
        "operation_id": 17, "prompt": PROMPT, "inactive_started_at": START,
        "returned_at": END, "timezone": "Asia/Seoul", "language": "ko", **changes,
    })


def _run(worker):
    successes, failures = [], []
    worker.result_ready.connect(lambda op, result: successes.append((op, result)))
    worker.error_occurred.connect(lambda op, result: failures.append((op, result)))
    worker.run()
    return successes, failures


def _terminal(client, *, error=False, request=None):
    successes, failures = _run(LifeRecordWorker(client, request or _request()))
    expected, unexpected = (failures, successes) if error else (successes, failures)
    assert unexpected == []
    (operation_id, result), = expected
    assert operation_id == result.operation_id == 17
    return result


@pytest.mark.parametrize(("texts", "expected_error", "total_usage"), [
    ([valid_output()], None, (2, 3, 5)),
    ([GAP, valid_output()], None, (9, 14, 23)),
    (["not-json", GAP], "out_of_range", (9, 14, 23)),
], ids=["first-valid", "valid-on-retry", "second-invalid"])
def test_complete_outputs_have_at_most_one_validation_retry(texts, expected_error, total_usage):
    usages = [(2, 3, 5), (7, 11, 18)]
    client = _Client(*(_one_shot(text, usage=usage) for text, usage in zip(texts, usages)))

    result = _terminal(client, error=expected_error is not None)

    assert result.status is ResponseStatus.COMPLETE
    assert result.error_code == expected_error
    assert result.attempt_count == len(client.prompts) == len(texts)
    assert result.token_usage == OneShotTokenUsage(*total_usage)
    if expected_error:
        assert result.output is None
    else:
        assert result.output.entries[0].started_at == START
    assert client.prompts[0] == PROMPT
    if len(texts) == 2:
        assert client.prompts[1].startswith(PROMPT + "\n\n")
        code = "invalid_json" if texts[0] == "not-json" else "out_of_range"
        assert code in client.prompts[1]
        assert texts[0] not in client.prompts[1]


@pytest.mark.parametrize(("status", "finish_reason", "expected_code"), [
    (ResponseStatus.REFUSAL, "content_filter", "provider_refusal"),
    (ResponseStatus.INCOMPLETE, "other", "provider_incomplete"),
    (ResponseStatus.INCOMPLETE, "max_tokens", "provider_incomplete"),
    (ResponseStatus.EMPTY, "stop", "provider_empty"),
])
def test_non_complete_status_is_never_retried(status, finish_reason, expected_code):
    client = _Client(_one_shot(GAP, status=status, finish_reason=finish_reason, usage=(2, 3, 5)))

    result = _terminal(client, error=True)

    assert result.status is status
    assert result.error_code == expected_code
    assert result.attempt_count == len(client.prompts) == 1


def _chained_error():
    try:
        raise RuntimeError("SYNTHETIC-NESTED-PRIVATE")
    except RuntimeError as cause:
        error = RuntimeError("SYNTHETIC-PROVIDER-PRIVATE")
        error.__cause__ = cause
        return error


@pytest.mark.parametrize("error", [
    _chained_error(), asyncio.CancelledError("SYNTHETIC-CANCELLED-PRIVATE"),
    BaseException("SYNTHETIC-BASE-PRIVATE"),
], ids=["chained", "cancelled", "base-exception"])
def test_provider_exceptions_report_only_safe_failure_once(error, capsys):
    client = _Client(error)
    result = _terminal(client, error=True)

    assert result.status is None
    assert result.error_code == "generation_failed"
    assert result.attempt_count == len(client.prompts) == 1
    assert result.token_usage == OneShotTokenUsage(None, None, None)
    captured = capsys.readouterr()
    for rendered in (repr(result), captured.out, captured.err):
        assert "SYNTHETIC" not in rendered


@pytest.mark.parametrize(("first", "second", "total"), [
    ((2, None, 5), (7, 11, 18), (9, None, 23)),
    ((MAX_SAFE_TOKEN_COUNT, 1, 1), (1, 1, 1), (None, 2, 2)),
], ids=["missing-output", "input-overflow"])
def test_usage_across_retries_keeps_missing_or_overflowing_field_unknown(first, second, total):
    client = _Client(_one_shot(GAP, usage=first), _one_shot(valid_output(), usage=second))
    assert _terminal(client).token_usage == OneShotTokenUsage(*total)


class _InterruptibleWorker(LifeRecordWorker):
    interrupted = False

    def isInterruptionRequested(self):
        return self.interrupted


@pytest.mark.parametrize("response", [_one_shot(GAP), asyncio.CancelledError("SYNTHETIC-CANCELLED-PRIVATE")],
                         ids=["validation-after-await", "provider-cancellation"])
def test_interruption_at_provider_return_prevents_retry_and_signals(response):
    class InterruptingClient(_Client):
        async def generate_life_record_once(self, prompt):
            try:
                return await super().generate_life_record_once(prompt)
            finally:
                worker.interrupted = True

    client = InterruptingClient(response)
    worker = _InterruptibleWorker(client, _request())
    assert _run(worker) == ([], [])
    assert len(client.prompts) == 1


@pytest.mark.parametrize("response", [_one_shot(valid_output()), RuntimeError("SYNTHETIC-PROVIDER-PRIVATE")],
                         ids=["success", "failure"])
def test_interruption_during_completion_log_prevents_signal(response, monkeypatch):
    worker = _InterruptibleWorker(_Client(response), _request())
    original_print = print

    def interrupting_print(*args, **kwargs):
        original_print(*args, **kwargs)
        if args and str(args[0]).startswith("[Life Record Worker]"):
            worker.interrupted = True

    monkeypatch.setattr("builtins.print", interrupting_print)
    assert _run(worker) == ([], [])
    assert worker.interrupted


def test_life_record_worker_does_not_mutate_provider_history():
    client = _Client(_one_shot(valid_output()))
    before = list(client.history)
    _terminal(client)
    assert client.history == before


def test_life_record_worker_request_and_results_hide_sensitive_content(capsys):
    prompt = "SYNTHETIC-PRIVATE-PROMPT"
    activity = "SYNTHETIC-PRIVATE-ACTIVITY"
    request = _request(prompt=prompt)
    result = _terminal(_Client(_one_shot(valid_output(activity=activity))), request=request)
    captured = capsys.readouterr()

    assert prompt not in repr(request)
    for rendered in (repr(result), captured.out, captured.err):
        assert prompt not in rendered
        assert activity not in rendered


@pytest.mark.parametrize("changes", [
    {"operation_id": True}, {"operation_id": -1}, {"prompt": ""},
    {"inactive_started_at": START.replace(microsecond=1)}, {"returned_at": END.replace(microsecond=1)},
    {"timezone": "Invalid/Zone"}, {"language": "fr"},
])
def test_life_record_generation_request_rejects_invalid_contract(changes):
    with pytest.raises(ValueError):
        _request(**changes)

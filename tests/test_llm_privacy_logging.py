import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import src.ai.llm_client as llm_client_module
from src.ai.calendar_manager import CalendarManager
from src.ai.memory_context_builder import build_memory_context
from src.ai.response_protocol import (
    OneShotGenerationResult,
    OneShotTokenUsage,
    ResponseDeliveryMetadata,
    ResponseStatus,
)
from src.core.bridge_mixins.chat_flow import ChatFlowBridgeMixin
from src.core.bridge_mixins.goals import GoalBridgeMixin
from src.core.bridge_mixins.obsidian import ObsidianBridgeMixin
from src.core.bridge_mixins.tts import TTSBridgeMixin
from src.core.bridge_workers import (
    AIWorker,
    ObsidianCheckedFilesWorker,
    ObsidianTreeWorker,
    StreamingTTSWorker,
    TTSWorker,
)
from tests.privacy_assertions import assert_private, assert_private_life_error, console_output
from tests.test_bridge_promise_reminders import build_promise_bridge_dummy


SAFE_METADATA = ResponseDeliveryMetadata(
    response_mode="json_schema",
    schema_version="1",
    promises_authoritative=True,
    repair_performed=False,
)


class _SdkError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _life_client(harness, *outcomes):
    client = harness.client([])
    sdk = client.client
    sdk.repair_responses.extend(outcomes)
    sdk.aio = SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(wraps=sdk.models.generate_content)))
    sdk.models = SimpleNamespace(generate_content=Mock(side_effect=AssertionError("동기 Gemini 전송을 호출했습니다.")))
    return client


def test_life_record_one_shot_result_repr_omits_raw_text():
    raw_text = "SYNTHETIC-LIFE-RECORD-RAW-SENTINEL"
    finish_reason = "SYNTHETIC-LIFE-RECORD-FINISH-SENTINEL"
    result = OneShotGenerationResult(
        text=raw_text,
        status=ResponseStatus.COMPLETE,
        finish_reason=finish_reason,
        token_usage=OneShotTokenUsage(
            input_tokens=None,
            output_tokens=4,
            total_tokens=None,
        ),
    )

    assert_private(repr(result), (raw_text, finish_reason, "text=", "finish_reason="))
    assert result.text == raw_text


@pytest.mark.parametrize("fallback", [False, True], ids=["native", "fallback-then-cached-error"])
def test_gemini_life_record_success_and_cached_error_hide_transport_data(gemini_harness, monkeypatch, capsys, fallback):
    prompt, system, raw = (f"SYNTHETIC-LIFE-PRIVATE-{field}-SENTINEL" for field in ("PROMPT", "SYSTEM", "RAW"))
    secrets = (prompt, system, raw)
    monkeypatch.setattr(llm_client_module, "build_life_record_system_instruction", lambda _settings: system)
    outcomes = [_SdkError(400, f"Unknown parameter: response_json_schema is unsupported {raw}")] if fallback else []
    client = _life_client(gemini_harness, *outcomes, gemini_harness.response(raw))
    result = asyncio.run(client.generate_life_record_once(prompt))

    assert result.text == raw
    assert_private(repr(result) + console_output(capsys), secrets)
    assert ["response_json_schema" in call["config"] for call in client.client.repair_calls] == (
        [True, False] if fallback else [True]
    )
    client.client.models.generate_content.assert_not_called()
    if fallback:
        # 같은 모델에서 캐시된 대체 형식으로 다시 요청해도 원래 오류를 노출하지 않는다.
        cached = _life_client(gemini_harness, _SdkError(500, raw + prompt))
        with pytest.raises(RuntimeError) as exc:
            asyncio.run(cached.generate_life_record_once(prompt))
        assert_private_life_error(exc.value, capsys, secrets)
        call, = cached.client.repair_calls
        assert "response_json_schema" not in call["config"]
        cached.client.models.generate_content.assert_not_called()


@pytest.mark.parametrize("stage", ["setup", "provider", "fallback", "parse", "classifier"])
def test_gemini_life_record_errors_drop_private_exception_chain(gemini_harness, monkeypatch, capsys, stage):
    family = "LIFE-PRIVATE" if stage in {"setup", "provider"} else "CONTEXT"
    prompt, system, raw = (f"SYNTHETIC-{family}-{field}-SENTINEL" for field in ("PROMPT", "SYSTEM", "RAW"))
    if stage == "classifier":
        raw, prompt = "SYNTHETIC-CLASSIFIER-RAW-SENTINEL", "SYNTHETIC-CLASSIFIER-PROMPT"
    read_text = Mock(side_effect=RuntimeError(raw + system))
    read_code = Mock(side_effect=RuntimeError(raw))

    class UnreadableResponse:
        usage_metadata = None
        candidates = []

        @property
        def text(self):
            return read_text()

    class ClassifierError(RuntimeError):
        @property
        def code(self):
            return read_code()

    setup = Mock(return_value=system, side_effect=RuntimeError(system) if stage == "setup" else None)
    monkeypatch.setattr(llm_client_module, "build_life_record_system_instruction", setup)
    provider_error = _SdkError(500, raw + prompt)
    outcomes = {
        "setup": [], "provider": [provider_error],
        "fallback": [_SdkError(400, "Unknown parameter: response_json_schema is unsupported"), provider_error],
        "parse": [UnreadableResponse()], "classifier": [ClassifierError("synthetic failure")],
    }[stage]
    client = _life_client(gemini_harness, *outcomes)
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(client.generate_life_record_once(prompt))
    assert_private_life_error(exc.value, capsys, (prompt, system, raw))
    setup.assert_called_once()
    if stage == "parse":
        read_text.assert_called()
    if stage == "classifier":
        read_code.assert_called()
    assert client.client.aio.models.generate_content.await_count == len(outcomes)
    client.client.models.generate_content.assert_not_called()


def _logging_client(payload, *, metadata=SAFE_METADATA, usage=None):
    return SimpleNamespace(
        send_message=lambda _message, *, mood_event_context=None: payload,
        get_last_response_delivery_metadata=lambda: metadata,
        get_last_token_usage=lambda: usage if usage is not None else {"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
    )


def _error_signals(worker):
    emitted = []
    worker.error_occurred.connect(lambda *args: emitted.append(args))
    worker.run()
    return emitted


def test_final_reply_logs_are_content_free_and_include_current_metadata(capsys):
    fields = ("user", "reply", "tts", "thought", "analysis", "event", "promise", "goal", "proactive")
    secrets = {key: f"SYNTHETIC-{key.upper()}-CONTENT-SENTINEL" for key in fields}
    payload = (
        secrets["reply"],
        "normal",
        secrets["tts"],
        [{"date": "2099-12-31", "title": secrets["event"], "description": ""}],
        {"user_intent": secrets["analysis"]},
        [{"title": secrets["promise"]}],
        secrets["thought"],
        {"action": "create", "title": secrets["goal"]},
        [{"title": secrets["proactive"]}],
        "nod",
    )

    worker = AIWorker(_logging_client(payload), secrets["user"], use_memory=False)
    worker.run()

    assert_private(console_output(capsys), (*secrets.values(), "2099-12-31"), contains=(
        "response_mode=json_schema", "schema_version=1", "repair_performed=false",
        "reply_chars=32", "event_count=1", "goal_item_count=1",
    ))


def test_provider_error_log_and_signal_omit_raw_exception_content(capsys):
    error = "SYNTHETIC-PROVIDER-ERROR-BODY-SENTINEL"
    prompt = "SYNTHETIC-PROVIDER-INPUT-SENTINEL"
    client = SimpleNamespace(send_message=Mock(side_effect=RuntimeError(error)))
    assert _error_signals(AIWorker(client, prompt, use_memory=False)) == [("provider_error",)]
    assert_private(console_output(capsys), (error, prompt, "Traceback"),
                   contains=("category=provider_error", "exception_class=RuntimeError"))


@pytest.mark.parametrize(
    ("llm_client", "expected_message"),
    [
        (
            object(),
            "현재 LLM 클라이언트는 /note 계획 생성을 지원하지 않습니다.",
        ),
        (
            SimpleNamespace(generate_note_command_plan=lambda *_args, **_kwargs: None),
            "현재 LLM 클라이언트는 /note 결과 보고 생성을 지원하지 않습니다.",
        ),
    ],
)
def test_note_capability_validation_keeps_fixed_user_message_and_safe_category(
    capsys,
    llm_client,
    expected_message,
):
    worker = AIWorker(
        llm_client,
        "SYNTHETIC-NOTE-MESSAGE-SENTINEL",
        note_request="SYNTHETIC-NOTE-REQUEST-SENTINEL",
        note_service=object(),
        obsidian_manager=object(),
    )
    assert _error_signals(worker) == [(expected_message,)]
    assert_private(console_output(capsys), (
        expected_message, "SYNTHETIC-NOTE-MESSAGE-SENTINEL", "SYNTHETIC-NOTE-REQUEST-SENTINEL",
    ), contains=("category=validation_error",))


@pytest.mark.parametrize("checked", [False, True], ids=["tree", "checked-files"])
def test_obsidian_worker_error_signals_are_fixed_and_content_free(capsys, checked):
    path = "private/SYNTHETIC-OBSIDIAN-PATH-SENTINEL.md"
    stage = "CHECKED" if checked else "TREE"
    error = f"SYNTHETIC-OBSIDIAN-{stage}-ERROR-SENTINEL"
    fail = Mock(side_effect=RuntimeError(error))
    if checked:
        worker = ObsidianCheckedFilesWorker(SimpleNamespace(get_checked_file_contents=fail), [path])
        expected = ("obsidian_checked_files_error", "")
    else:
        worker = ObsidianTreeWorker(SimpleNamespace(get_tree_json=fail))
        expected = ("obsidian_tree_error",)
    signals = _error_signals(worker)
    fail.assert_called_once()
    assert signals == [expected]
    assert_private(str(signals) + console_output(capsys), (error, path))


@pytest.mark.parametrize(("streaming", "text", "error", "category"), [
    (False, "SYNTHETIC-TTS-WORKER-TEXT-SENTINEL", "SYNTHETIC-TTS-PROVIDER-ERROR-SENTINEL", "tts_error"),
    (True, "SYNTHETIC-STREAMING-TTS-TEXT-SENTINEL", "SYNTHETIC-STREAMING-TTS-ERROR-SENTINEL", "tts_stream_error"),
], ids=["speech", "stream"])
def test_tts_worker_error_signals_and_logs_are_private(capsys, streaming, text, error, category):
    if streaming:
        async def stream(_text):
            if False:
                yield b""
            raise RuntimeError(error)

        worker = StreamingTTSWorker(SimpleNamespace(stream_speech=stream), text)
    else:
        worker = TTSWorker(SimpleNamespace(generate_speech=AsyncMock(side_effect=RuntimeError(error))), text)
    assert _error_signals(worker) == [(category,)]
    assert_private(console_output(capsys), (text, error, "Traceback"),
                   contains=(f"category={category}", "exception_class=RuntimeError"))


def test_calendar_manager_logs_omit_schedule_content(capsys, tmp_path):
    event_date = "2099-10-23"
    event_title = "SYNTHETIC-CALENDAR-TITLE-SENTINEL"
    event_description = "SYNTHETIC-CALENDAR-DESCRIPTION-SENTINEL"
    manager = CalendarManager(tmp_path / "calendar.json")

    event = manager.add_event(event_date, event_title, event_description)

    assert (event.title, event.description) == (event_title, event_description)
    assert_private(console_output(capsys), (event_date, event_title, event_description), contains=("category=event_added",))


def _memory_context(manager, query, *, max_chunks):
    settings = dict(ui_language="ko", memory_activation_enabled=False, max_raw_chunks_in_context=max_chunks,
                    max_topic_memory_context=0)
    return asyncio.run(build_memory_context(SimpleNamespace(settings=settings, memory_manager=manager), query))


def test_memory_context_logs_omit_memory_and_provider_exception_content(capsys):
    memory_secret = "SYNTHETIC-MEMORY-CONTENT-SENTINEL"
    raw_error = "SYNTHETIC-MEMORY-PROVIDER-ERROR-SENTINEL"
    query = "SYNTHETIC-MEMORY-QUERY-SENTINEL"
    memory = SimpleNamespace(summary=memory_secret, timestamp="2099-08-14T12:00:00")
    manager = SimpleNamespace(get_recent=lambda count=2: [memory], get_important=lambda: [memory],
                              find_similar=AsyncMock(side_effect=RuntimeError(raw_error)))
    assert memory_secret in _memory_context(manager, query, max_chunks=0)
    assert_private(console_output(capsys), (memory_secret, raw_error, query, "2099-08-14", "Traceback"),
                   contains=("category=memory_search_failed", "exception_class=RuntimeError"))


def test_goal_logs_omit_goal_fields_and_exception_content(capsys):
    goal_type = "short_term"
    title = "SYNTHETIC-GOAL-TITLE-SENTINEL"
    reason = "SYNTHETIC-GOAL-REASON-SENTINEL"
    raw_error = "SYNTHETIC-GOAL-ERROR-SENTINEL"

    notice = Mock()
    manager = SimpleNamespace(add_manual_goal=Mock(side_effect=RuntimeError(raw_error)))
    bridge = SimpleNamespace(goal_manager=manager, goal_notice=notice)
    GoalBridgeMixin.add_manual_goal(bridge, goal_type, title, reason)
    manager.add_manual_goal.assert_called_once_with(goal_type, title, reason)
    assert_private(console_output(capsys), (title, reason, raw_error),
                   contains=("category=goal_add_failed", "exception_class=RuntimeError"))
    notice.emit.assert_called_once_with("목표 추가 중 오류가 발생했어요.", "error")


@pytest.mark.parametrize(("browser", "secret"), [
    (False, "SYNTHETIC-EXCEPTION-STRING-HOOK-SENTINEL"), (True, "SYNTHETIC-BROWSER-TTS-EXCEPTION-HOOK-SENTINEL"),
], ids=["ai-worker", "browser-tts"])
def test_provider_exception_string_hook_is_never_invoked(capsys, browser, secret):
    class LeakyError(RuntimeError):
        def __str__(self):
            print(secret)
            return secret

    fail = Mock(side_effect=LeakyError(secret))
    if browser:
        callback = Mock()
        bridge = SimpleNamespace(tts_client=SimpleNamespace(build_request=fail), _on_tts_error=callback, reply_delivery=SimpleNamespace(completion=None))
        TTSBridgeMixin._play_browser_tts(bridge, "safe tts input", None)
        callback.assert_called_once_with("tts_error")
    else:
        worker = AIWorker(SimpleNamespace(send_message=fail), "safe input", use_memory=False)
        assert _error_signals(worker) == [("provider_error",)]
    fail.assert_called_once()
    assert secret not in console_output(capsys)


def test_response_metadata_logs_only_allowlisted_fixed_values(capsys):
    mode_secret = "SYNTHETIC-METADATA-MODE-SENTINEL"
    schema_secret = "SYNTHETIC-METADATA-SCHEMA-SENTINEL"
    repair_secret = "SYNTHETIC-METADATA-REPAIR-SENTINEL"

    class LeakyRepairFlag:
        def __str__(self):
            print(repair_secret)
            return repair_secret

    metadata = ResponseDeliveryMetadata(
        response_mode=mode_secret,
        schema_version=schema_secret,
        promises_authoritative=False,
        repair_performed=LeakyRepairFlag(),
    )

    payload = ("safe reply", "normal", "", [], {}, [], "", {}, [], "")
    worker = AIWorker(_logging_client(payload, metadata=metadata), "safe input", use_memory=False)
    worker.run()

    assert_private(console_output(capsys), (mode_secret, schema_secret, repair_secret),
                   contains=("response_mode=unknown", "schema_version=none", "repair_performed=false"))


def test_response_log_counts_do_not_invoke_custom_string_or_length_hooks(capsys):
    secret = "SYNTHETIC-RESPONSE-LOG-HOOK-SENTINEL"

    class LeakyText(str):
        def __str__(self):
            print(secret)
            return secret

    class LeakyList(list):
        def __len__(self):
            print(secret)
            return super().__len__()

    payload = (
        LeakyText("safe reply"),
        "normal",
        LeakyText("safe tts"),
        LeakyList([{"date": "2099-01-01"}]),
        {},
        LeakyList([{"title": "safe promise"}]),
        LeakyText("safe thought"),
        {"action": "none"},
        LeakyList([{"title": "safe proactive"}]),
        "",
    )
    worker = AIWorker(_logging_client(payload), LeakyText("safe input"), use_memory=False)

    worker.run()

    assert_private(console_output(capsys), (secret,), contains=(
        "message_chars=0", "reply_chars=0", "tts_chars=0", "thought_chars=0",
        "event_count=0", "promise_count=0", "proactive_count=0",
    ))


def test_memory_selection_logs_do_not_format_provider_scores(capsys):
    memory_secret = "SYNTHETIC-MEMORY-SCORE-FORMAT-SENTINEL"
    memory = SimpleNamespace(summary="safe memory", timestamp="2099-08-14T12:00:00")
    chunk = SimpleNamespace(start_turn_index=1, end_turn_index=2, text="safe chunk")

    class LeakyScore:
        def __format__(self, _format_spec):
            print(memory_secret)
            return memory_secret

    scores = {key: LeakyScore() for key in ("primary_similarity", "support_similarity", "keyword_score")}
    manager = SimpleNamespace(
        get_recent=lambda count=2: [], get_important=lambda: [],
        find_similar=AsyncMock(return_value=[(memory, LeakyScore())]),
        find_relevant_raw_chunks=AsyncMock(return_value=[(chunk, LeakyScore(), scores)]),
    )
    context = _memory_context(manager, "safe query", max_chunks=1)
    assert "safe memory" in context and "safe chunk" in context
    assert_private(console_output(capsys), (memory_secret,),
                   contains=("[LLM] similar_memory_selected", "[LLM] raw_chunk_selected index=1"))


def test_token_usage_payload_rejects_bool_negative_and_unsafe_integer_counts():
    payload = ("safe reply", "normal", "", [], {}, [], "", {}, [], "")

    invalid = {"input_tokens": True, "output_tokens": -1, "total_tokens": 9_007_199_254_740_992}
    client = _logging_client(payload, usage=invalid)
    emitted = []
    worker = AIWorker(client, "safe input", use_memory=False)
    worker.response_ready.connect(lambda *args: emitted.append(args))
    worker.run()

    assert json.loads(emitted[0][5]) == dict.fromkeys(invalid)
    bridge = SimpleNamespace(llm_client=client)
    assert json.loads(TTSBridgeMixin._resolve_token_usage_payload(bridge, json.dumps(invalid))) == dict.fromkeys(invalid)


@pytest.mark.parametrize(("error", "decoded", "current"), [
    ("SYNTHETIC-CHECKED-FILES-CONSUMER-ERROR-SENTINEL", (), "private/safe.md"),
    ("obsidian_checked_files_error", ("synthetic/old.md",), "synthetic/current.md"),
], ids=["missing-signature", "stale-signature"])
def test_checked_files_refresh_only_for_stale_signature(capsys, error, decoded, current):
    refresh = Mock()
    bridge = SimpleNamespace(
        _decode_checked_files_signature=lambda _payload: decoded,
        _get_checked_files_signature=lambda: (current,),
        _schedule_checked_files_context_refresh=refresh,
    )
    ObsidianBridgeMixin._on_checked_files_context_error(bridge, error, json.dumps(decoded) if decoded else "")
    if decoded:
        refresh.assert_called_once_with(force=True)
    else:
        refresh.assert_not_called()
    assert_private(console_output(capsys), (current, *decoded, "SYNTHETIC-CHECKED-FILES-CONSUMER-ERROR-SENTINEL"))


def test_promises_authoritative_logical_check_does_not_invoke_custom_bool(capsys):
    secret = "SYNTHETIC-PROMISE-METADATA-BOOL-SENTINEL"

    class LeakyBool:
        def __bool__(self):
            print(secret)
            return True

    metadata = replace(SAFE_METADATA, promises_authoritative=LeakyBool())
    bridge = build_promise_bridge_dummy(response_metadata=metadata)
    fallback_calls = []
    bridge._maybe_store_user_promise_candidates = (
        lambda _items=None: fallback_calls.append("user") or []
    )
    bridge._maybe_store_assistant_promise_candidates = (
        lambda _text: fallback_calls.append("assistant") or []
    )

    ChatFlowBridgeMixin._handle_response_ready(
        bridge,
        text="safe reply",
        emotion="normal",
        tts_text="",
        events=[],
        analysis_payload="",
        token_usage_payload="",
        scheduled_promises=[],
        thought="",
        goal_update_payload="",
        proactive_conversations=[],
        gesture="",
        response_metadata=metadata,
    )

    combined = console_output(capsys)
    assert secret not in combined
    assert fallback_calls == ["user", "assistant"]


class _ObsidianLeakyError(RuntimeError):
    def __init__(self, secret):
        super().__init__(secret)
        self.render_calls = []

    def __str__(self):
        self.render_calls.append("str")
        print(self.args[0])
        return self.args[0]

    def __repr__(self):
        self.render_calls.append("repr")
        print(self.args[0])
        return self.args[0]

    def assert_hidden(self, capsys, *, secrets=(), contains=()):
        assert_private(console_output(capsys), (self.args[0], *secrets), contains=contains)
        assert self.render_calls == []


@pytest.mark.parametrize(("stage", "secret", "category"), [
    ("validation", "SYNTHETIC-OBSIDIAN-CACHE-ERROR-SENTINEL", "obsidian_cache_validation_error"),
    ("settings", "SYNTHETIC-OBSIDIAN-SETTINGS-ERROR-SENTINEL", "obsidian_checked_files_cleanup_error"),
    ("signal", "SYNTHETIC-OBSIDIAN-SIGNAL-SENTINEL", "obsidian_tree_signal_error"),
])
def test_obsidian_cache_errors_never_render_exception(capsys, stage, secret, category):
    error = _ObsidianLeakyError(secret)
    build_tree = Mock(return_value={"ok": True, "checked_files": [], "nodes": []})
    set_checked = Mock()
    emit = Mock()
    fail = {"validation": build_tree, "settings": set_checked, "signal": emit}[stage]
    fail.side_effect = error
    invalidate = Mock()
    bridge = SimpleNamespace(
        obsidian_manager=SimpleNamespace(build_tree=build_tree), obs_settings=SimpleNamespace(set_checked_files=set_checked),
        obs_tree_updated=SimpleNamespace(emit=emit), _cached_obs_tree_json="{}",
        _invalidate_checked_files_context_cache=invalidate, _schedule_checked_files_context_refresh=Mock(),
    )

    assert ObsidianBridgeMixin._validate_cached_checked_files_context(bridge, ("synthetic/old.md",)) is False
    error.assert_hidden(capsys, contains=(f"category={category}",))
    fail.assert_called_once()
    invalidate.assert_called_once_with()


def _run_obs_command(command, payload, manager):
    bridge = SimpleNamespace(
        mood_manager=None, obsidian_manager=manager, message_received=Mock(),
        _cancel_pending_proactive_conversations_for_user_message=Mock(), _mark_user_activity=Mock(),
        _activate_obsidian_integration=Mock(), _parse_obs_subcommand=lambda _body: (command, payload),
        _build_obsidian_context_block=lambda **_kwargs: "safe context", _now_timestamp=lambda: "2099-01-01 00:00",
        _prompt_language=lambda: "ko", _last_request_payload=None, _is_rerolling=False,
        _invalidate_checked_files_context_cache=Mock(),
    )
    assert ObsidianBridgeMixin._handle_obs_command(bridge, f"/obs {command} {payload['path']}") is True
    return bridge


@pytest.mark.parametrize(("command", "expected"), [
    ("read", "파일을 읽는 중 오류가 발생했어요."), ("summarize", "요약할 파일을 읽는 중 오류가 발생했어요."),
])
def test_obsidian_read_errors_use_fixed_safe_user_messages(capsys, command, expected):
    error = _ObsidianLeakyError(f"SYNTHETIC-OBSIDIAN-{command.upper()}-ERROR-SENTINEL")
    manager = SimpleNamespace(read_file=Mock(side_effect=error))
    bridge = _run_obs_command(command, {"path": "synthetic/note.md"}, manager)
    error.assert_hidden(capsys)
    bridge.message_received.emit.assert_called_once_with(expected, "confused", "")


def test_obsidian_checked_files_json_error_is_fixed_and_content_free(capsys):
    error = _ObsidianLeakyError("SYNTHETIC-OBSIDIAN-CHECKED-JSON-ERROR-SENTINEL")
    bridge = SimpleNamespace(obs_settings=SimpleNamespace(get_checked_files=Mock(side_effect=error)))
    result = ObsidianBridgeMixin.get_obs_checked_files_json(bridge)
    error.assert_hidden(capsys)
    assert json.loads(result) == {"checked_files": [], "error": "체크 파일 목록을 불러오지 못했어요."}


@pytest.mark.parametrize(("stage", "category"), [
    ("CHECKED-STATE", "obsidian_checked_state_error"), ("PANEL", "obsidian_panel_error"),
])
def test_obsidian_settings_and_panel_errors_never_render_exceptions(capsys, stage, category):
    error = _ObsidianLeakyError(f"SYNTHETIC-OBSIDIAN-{stage}-ERROR-SENTINEL")
    fail = Mock(side_effect=error)
    if stage == "PANEL":
        bridge = SimpleNamespace(obs_panel_window=SimpleNamespace(isVisible=fail))
        ObsidianBridgeMixin.toggle_obs_panel(bridge)
    else:
        bridge = SimpleNamespace(obs_settings=SimpleNamespace(set_file_checked=fail))
        ObsidianBridgeMixin.set_obs_file_checked(bridge, "synthetic/private.md", True)
    fail.assert_called_once()
    error.assert_hidden(capsys, secrets=("synthetic/private.md",), contains=(f"category={category}",))


@pytest.mark.parametrize(("command", "label"), [("append", "추가"), ("replace", "교체")])
@pytest.mark.parametrize(("ok", "safe"), [(True, False), (False, False), (True, True)],
                         ids=["hide-absolute-path", "hide-failed-path", "keep-relative-path"])
def test_obsidian_operation_exposes_only_safe_result(capsys, command, label, ok, safe):
    relative_path = "synthetic/folder/note.md" if safe else "synthetic/note.md"
    result_path = relative_path if safe else f"C:/private/{command}-path-sentinel.md"
    secret = f"SYNTHETIC-OBSIDIAN-{command.upper()}-MESSAGE-SENTINEL"
    if safe:
        secret = "SYNTHETIC-OBSIDIAN-SUCCESS-MESSAGE-SENTINEL"
    write = Mock(return_value=SimpleNamespace(ok=ok, message=secret, path=result_path))
    method = "append_file" if command == "append" else "replace_in_file"
    payload = dict(path=relative_path, content="synthetic content", before="synthetic before", after="synthetic after")
    bridge = _run_obs_command(command, payload, SimpleNamespace(**{method: write}))

    message = f"{label} 완료" if ok else f"{label} 실패"
    if safe:
        message += f": {relative_path}"
    signal = bridge.message_received.emit
    signal.assert_called_once_with(message, "smile" if ok else "confused", "")
    assert_private(console_output(capsys) + str(signal.call_args), (secret,) if safe else (secret, result_path))
    assert bridge._invalidate_checked_files_context_cache.call_count == int(ok)
    write.assert_called_once()


@pytest.mark.parametrize(("stage", "secret"), [
    ("error", "SYNTHETIC-OBSIDIAN-TREE-CONSUMER-ERROR-SENTINEL"),
    ("ready", "SYNTHETIC-OBSIDIAN-TREE-PAYLOAD-SENTINEL"),
    ("cached", "SYNTHETIC-OBSIDIAN-CACHED-TREE-ERROR-SENTINEL"),
])
def test_obsidian_tree_failures_sanitize_signal_and_cache(capsys, stage, secret):
    failed = json.dumps({"ok": False, "error": secret, "nodes": []})
    retry = Mock()
    emit = Mock()
    bridge = SimpleNamespace(
        _cached_obs_tree_json=failed if stage == "cached" else "{}", obs_tree_updated=SimpleNamespace(emit=emit),
        _schedule_obs_tree_retry_if_needed=retry, obs_settings=SimpleNamespace(get_checked_files=lambda: ["synthetic/note.md"]),
    )
    if stage == "error":
        ObsidianBridgeMixin._on_obs_tree_error(bridge, secret)
    elif stage == "ready":
        ObsidianBridgeMixin._on_obs_tree_ready(bridge, failed)
    else:
        ObsidianBridgeMixin._emit_obs_tree_with_updated_checked_files(bridge)

    expected = {"ok": False, "error": "Obsidian 트리를 불러오지 못했어요.", "nodes": []}
    if stage == "cached":
        expected["checked_files"] = ["synthetic/note.md"]
    emit.assert_called_once()
    assert json.loads(emit.call_args.args[0]) == expected
    assert json.loads(bridge._cached_obs_tree_json) == expected
    assert_private(console_output(capsys) + str(emit.call_args) + bridge._cached_obs_tree_json, (secret,))
    assert retry.call_count == int(stage != "cached")

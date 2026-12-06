"""배포 HTML과 CSS, 앱의 Qt 브리지를 통해 채팅 화면을 조작한다."""

from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import quote

import pytest
from PyQt6.QtCore import QDeadlineTimer, QMimeDatabase, QProcess, QProcessEnvironment, QUrl

from src.core.i18n import I18n
from src.core.model_emotions import DEFAULT_MODEL_JSON_PATH


@pytest.fixture(scope="session")
def web_entry(tmp_path_factory):
    source = Path(__file__).resolve().parents[1] / "assets" / "web"
    # 모듈별로 등록된 픽스처가 같은 세션의 완성된 웹 자산만 재사용한다.
    web = tmp_path_factory.getbasetemp() / "chat-page" / "assets" / "web"
    if (web / "index.html").is_file():
        return web / "index.html"
    # 사용자 설치가 필요한 Cubism Core와 GPU만 대체한다. HTML, 스타일과 앱 코드는 그대로 읽는다.
    core = "live2dcubismcore.min.js"
    shutil.copytree(source, web, ignore=shutil.ignore_patterns(core))
    (web / "lib" / core).write_text("window.Live2DCubismCore = {};", encoding="utf-8")
    with (web / "lib" / "pixi-live2d-display.min.js").open("a", encoding="utf-8") as vendor:
        vendor.write("""
;PIXI.Application = class { constructor() { this.stage = window.avatarStage = new PIXI.Container(); } destroy() {} };
window.modelLoads = [];
PIXI.live2d.Live2DModel.from = url => {
    window.requestedModel = new URL(url, document.baseURI).href;
    return new Promise((resolve, reject) => modelLoads.push({url, resolve, reject}));
};
""")
    return web / "index.html"


@pytest.fixture(scope="module")
def run_page(web_entry, tmp_path_factory, request):
    # Qt 엔진만 공유한다. 드라이버는 요청마다 비공개 프로필, 페이지와 브리지를 새로 만든다.
    directory = str(tmp_path_factory.mktemp("chat-browser"))
    env = QProcessEnvironment.systemEnvironment()
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        env.insert(key, directory)
    env.insert("QT_QPA_PLATFORM", "offscreen")
    env.insert("QTWEBENGINE_DISABLE_SANDBOX", "1")
    flags = ("--disable-gpu", *getattr(request, "param", ()))
    env.insert("QTWEBENGINE_CHROMIUM_FLAGS", " ".join(flags))
    env.insert("PYTHONUTF8", "1")
    child = QProcess()
    child.setProcessEnvironment(env)
    child.setProgram(sys.executable)
    child.setArguments([str(Path(__file__).with_name("chat_web_driver.py"))])

    def kill():
        child.kill()
        child.waitForFinished(5000)

    def run(script, *, viewport=(840, 600), **data):
        if child.state() == QProcess.ProcessState.NotRunning:
            child.start()
            assert child.waitForStarted(10000), child.errorString()
        case = dict(entry=str(web_entry), viewport=viewport, script=script, **data)
        child.write((json.dumps(case) + "\n").encode("utf-8"))
        deadline = QDeadlineTimer(45000)
        while not child.canReadLine():
            if deadline.hasExpired() or not child.waitForReadyRead(deadline.remainingTime()):
                reason = child.errorString()
                kill()
                stderr = bytes(child.readAllStandardError()).decode("utf-8", errors="replace")
                pytest.fail(f"Qt 브라우저 응답 실패 ({reason})\n{stderr}")
        report = json.loads(bytes(child.readLine()))
        assert not report["errors"], report["errors"]
        assert "error" not in report, (report.get("error"), report.get("stack"))
        return report

    try:
        yield run
    finally:
        if child.state() != QProcess.ProcessState.NotRunning:
            child.closeWriteChannel()
            if not child.waitForFinished(5000):
                kill()
                pytest.fail("Qt 브라우저 종료 시간 초과")
            assert child.exitCode() == 0, bytes(child.readAllStandardError()).decode("utf-8", errors="replace")


def test_deployed_chat_receives_private_reply_and_submits_one_draft(run_page, web_entry):
    report = run_page("""
        await wait(() => $('#chat-messages').innerText.includes('입력 준비 표본'), '초기 대화 수신');
        let getterCalled = false;
        const diagnostic = {nested:[{label:'관찰기 점검 표본'}], get unused() { getterCalled = true; }};
        diagnostic.self = diagnostic;
        const consoleReturn = console.info(diagnostic);
        setTypingEffectConfig({enabled: false});
        const input = $('#chat-input'), send = $('#send-button'), loading = $('#loading-indicator');
        applyENEUiStrings({loadingSearching: '합성 검색 대기'});
        await emit('message_received', '비공개 표본 오각형', 'normal', '비공개 표본 내부 메모');
        await wait(() => $('#chat-messages').innerText.includes('비공개 표본 오각형'), '신호로 수신한 답변');
        const thought = $('.message-thought-btn');
        const before = $('#chat-messages').innerText.includes('비공개 표본 내부 메모');
        thought.click();
        const after = $('#chat-messages').innerText.includes('비공개 표본 내부 메모');
        await emit('request_pending_changed', true);
        await emit('request_pending_stage_changed', 'searching');
        await wait(() => visible(loading) && loading.innerText.includes('합성 검색 대기'), '검색 중 안내');
        input.value = '전송할 표본 육각형';
        input.dispatchEvent(new Event('input', {bubbles: true}));
        const history = $('#chat-messages');
        const reply = history.querySelector('.assistant .message-bubble');
        const locked = send.disabled && history.contains(loading) &&
            !!(reply.compareDocumentPosition(loading) & Node.DOCUMENT_POSITION_FOLLOWING);
        send.click();
        await emit('request_pending_changed', false);
        await wait(() => !send.disabled && !visible(loading), '입력 재개');
        send.click();
        await wait(() => input.value === '', '브리지 접수 후 초안 비우기');
        return {model: window.requestedModel, before, after, locked, ended:!history.contains(loading),
                getterCalled, returned:consoleReturn === undefined};
    """, messages=[{"id": "seed", "role": "user", "text": "입력 준비 표본"}],
       private_samples={"reply": "비공개 표본 오각형", "thought": "비공개 표본 내부 메모", "diagnostic": "관찰기 점검 표본"})
    value = report["value"]
    assert Path(QUrl(value["model"]).toLocalFile()) == web_entry.parents[2] / DEFAULT_MODEL_JSON_PATH
    assert not value["before"] and value["after"] and value["locked"] and value["ended"]
    assert not value["getterCalled"] and value["returned"]
    assert report["consoleFields"] == ["diagnostic"]
    assert report["calls"] == [["send", "전송할 표본 육각형"]]
    for private in ("비공개 표본 오각형", "비공개 표본 내부 메모"):
        assert all(private not in message for message in report["logs"])


@pytest.mark.parametrize("viewport", [(960, 720), (390, 520)], ids=["desktop", "compact"])
def test_long_history_keeps_input_and_attachment_removal_reachable(run_page, viewport):
    messages = [{"id": f"shape-{index}", "role": "assistant" if index % 2 else "user",
                 "text": f"종이 도형 {index}"} for index in range(20)]
    messages[-2]["displayed_at"] = "2099-04-06T06:14:00"
    messages[-1]["displayed_at"] = "2099-04-06T19:37:00"
    report = run_page("""
        await wait(() => $('#chat-messages').innerText.includes('종이 도형 19'), '긴 대화 표시');
        const history = $('#chat-messages'), panel = $('#chat-container');
        const handle = $('[role="separator"]'), rect = node => node.getBoundingClientRect();
        const input = $('#chat-input'), attach = $('#attach-button'), send = $('#send-button');
        setRecentEditButtonEnabled(false);
        setRerollButtonEnabled(false);
        const actionsHidden = !$('.message-edit-btn, .message-reroll-btn');
        setRecentEditButtonEnabled(true);
        setRerollButtonEnabled(true);
        const recent = [$('.message-edit-btn'), $('.message-reroll-btn')];
        const messageActions = recent.map(button => {
            button.scrollIntoView({block:'center'});
            const time = button.closest('.message').querySelector('.message-time');
            const bubble = button.closest('.message').querySelector('.message-bubble');
            return [time.innerText, hit(button) && !button.disabled && !!button.ariaLabel &&
                rect(time).top < rect(bubble).bottom && rect(time).bottom > rect(bubble).top];
        });
        const transfer = new DataTransfer();
        transfer.items.add(new File(['sample'], 'shapes.txt', {type: 'text/plain'}));
        $('input[type=file]').files = transfer.files;
        $('input[type=file]').dispatchEvent(new Event('change'));
        await wait(() => $('#image-preview-container button'), '첨부 미리보기');
        const remove = $('#image-preview-container button');
        const composer = [attach, input, send, remove].map(hit);
        const panelRect = rect(panel);
        const bounds = [panelRect.top, panelRect.bottom, rect(handle).bottom, rect(history).top,
                        rect(history).bottom, rect(remove).top, rect(input).top];
        const newest = history.querySelectorAll('.message-bubble');
        const assistantLeft = rect(newest[newest.length - 1]).left;
        const userLeft = rect(newest[newest.length - 2]).left;
        history.scrollTop = 0;
        const start = history.scrollTop;
        history.scrollTop = history.scrollHeight;
        const end = history.scrollTop;
        remove.click();
        const avatarReachable = document.elementFromPoint(innerWidth / 2, innerHeight / 2) === $('#live2d-canvas');
        return {bounds, composer, scroll:end - start, assistantLeft, userLeft, avatarReachable, messageActions,
                removed: !visible($('#image-preview-container')), namedHandle: !!handle.ariaLabel, actionsHidden};
    """, viewport=viewport, messages=messages)
    value = report["value"]
    top, bottom, handle_end, history_top, history_end, remove_top, input_top = value["bounds"]
    assert value["avatarReachable"] and bottom <= viewport[1] + 1
    assert top < handle_end <= history_top < history_end <= remove_top < input_top < bottom
    assert value["scroll"] > 0
    assert value["assistantLeft"] < value["userLeft"]
    assert value["composer"] == [True] * 4
    assert value["actionsHidden"] and value["messageActions"] == [["AM 06:14", True], ["PM 07:37", True]]
    assert value["removed"] and value["namedHandle"]


@pytest.mark.parametrize("extensions", [("png", "txt", "md", "pdf", "docx"), ("py", "json", "csv", "log", "TS")])
def test_keyboard_attachment_picker_offers_and_previews_files(run_page, tmp_path, extensions):
    from docx import Document
    from PIL import Image

    paths = [tmp_path / f"tile.{ext}" for ext in extensions]
    for path in paths:
        if path.suffix in {".png", ".pdf"}:
            Image.new("RGB", (3, 2), "navy").save(path)
        elif path.suffix == ".docx":
            Document().save(path)
        else:
            path.write_text("42", encoding="utf-8")
    report = run_page("""
        const button = $('#attach-button'), preview = $('#image-preview-container'), rejected = [];
        window.alert = message => rejected.push(message);
        const picker = $('input[type=file]'), transfer = new DataTransfer();
        transfer.items.add(new File(['42'], 'tile.bin', {type: 'application/octet-stream'}));
        picker.files = transfer.files;
        picker.dispatchEvent(new Event('change'));
        const hint = rejected.pop();
        button.focus();
        const accessible = hit(button) && document.activeElement === button &&
            !!(button.ariaLabel || button.innerText || button.title || '').trim();
        await pyBridge.pressKey('Space');
        await wait(() => rejected.length || (visible(preview) && fixture.every(name => preview.innerText.includes(name))),
            '선택한 파일 미리보기');
        const image = preview.querySelector('img');
        if (image) await image.decode();
        return {accessible, rejected, hint, preview: preview.innerText,
                image: image && [image.naturalWidth, image.naturalHeight]};
    """, files=[str(path) for path in paths], fixture=[path.name for path in paths])
    filters, = report["picker_filters"]
    mime_db = QMimeDatabase()
    code_extensions = "py json csv log js ts tsx jsx yaml yml toml xml sql html css sh bat ini c cpp h rs go java".split()
    for extension in {*extensions, *code_extensions}:
        path = tmp_path / f"tile.{extension}"
        mime = mime_db.mimeTypeForFile(str(path), QMimeDatabase.MatchMode.MatchExtension).name()
        assert any(path.suffix.lower() == token or fnmatchcase(mime, token) for token in filters), (path.name, filters)
    for path in paths:
        assert path.name in report["value"]["preview"]
    assert report["value"]["accessible"] and not report["value"]["rejected"]
    assert set(code_extensions) <= set(re.findall(r"[a-z]+", report["value"]["hint"].lower()))
    assert report["value"]["image"] == ([3, 2] if "png" in extensions else None)


def test_quick_menu_opens_scheduled_items_and_separates_live_notices(run_page):
    report = run_page("""
        const toggle = $('#floating-actions-toggle'), menu = $('#floating-actions-menu');
        const panel = $('#promise-reminders-panel'), token = $('#token-usage-bubble');
        const notice = $('#promise-notice-bubble');
        const initial = [visible(menu), visible(panel), visible(token), visible(notice)];
        toggle.click();
        await wait(() => visible(menu), '메뉴 펼치기');
        const expanded = [toggle.ariaExpanded, visible(menu)];
        const scheduled = $('#promise-reminders-floating-btn');
        scheduled.click();
        await emit('promise_items_updated', JSON.stringify([
            {title: '정육면체 전시', status:'queued'}, {title:'끝난 원기둥 전시', status:'completed'}]));
        await wait(() => panel.innerText.includes('정육면체 전시'), '예정 목록 갱신');
        const opened = [visible(panel), panel.innerText.includes('끝난 원기둥 전시'), visible(menu), toggle.ariaExpanded];
        $('#promise-reminders-close-btn').click();
        toggle.click();
        $('#obs-note-floating-btn').click();
        setTokenUsageBubbleEnabled(true);
        await emit('token_usage_ready', JSON.stringify({input_tokens: 319, output_tokens: 107}));
        await emit('promise_notice', '도형 전시 알림');
        await wait(() => visible(token) && visible(notice), '두 알림 표시');
        const bounds = notice.getBoundingClientRect();
        const shown = {initial, expanded, opened, closed: !visible(panel), token: token.innerText,
                notice: notice.innerText, live: notice.closest('[aria-live]')?.ariaLive,
                separate: token.getBoundingClientRect().bottom <= bounds.top,
                passThrough: document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)
                    === $('#live2d-canvas') && bounds.bottom < $('#chat-container').getBoundingClientRect().top};
        setTokenUsageBubbleEnabled(false);
        const dismissed = !visible(token);
        await emit('token_usage_ready', JSON.stringify({input_tokens: 521, output_tokens: 84}));
        return {...shown, staysOff: dismissed && !visible(token)};
    """)
    value = report["value"]
    assert value["initial"] == [False] * 4
    assert value["expanded"] == ["true", True]
    assert value["opened"] == [True, False, False, "false"]
    assert value["closed"] and value["separate"] and value["passThrough"]
    assert value["live"] == "polite"
    assert "319" in value["token"] and "107" in value["token"]
    assert value["staysOff"]
    assert value["notice"] == "도형 전시 알림"
    assert report["calls"] == [["note-panel"]]


def test_summary_edits_survive_approval_and_subject_change_needs_separate_consent(run_page):
    report = run_page("""
        $('#floating-actions-toggle').click();
        $('#manual-summarize-floating-btn').click();
        $('#summary-confirm-yes').click();
        const fact = '[goal] 정사면체 조립';
        const data = {review_id:'shape-review', summary:'표본 초안',
            user_facts:[fact, '제외할 표본', '[goal] 격자 접기'], ene_facts:['이전 설명'],
            memory_meta:{memory_type:'sample-type', importance_reason:'sample-reason', sample_key:'retained',
                profile_updates:[{category:'goal', content:'정사면체 조립', state:'planned', replaces:'prior'},
                    {category:'goal', content:'격자 접기', state:'cancelled'}]},
            profile_proposals:[{proposal_id:'new-shape', subject_conflict:true, selected:true,
                update:{category:'goal', content:'정사면체 조립', subject:'종이 모형', state:'planned'}}],
            topic_hints:[{keyword:'첫 도형', confidence:0}, {keyword:'다음 도형', confidence:0.67},
                         {keyword:'삭제할 도형', confidence:0.5}]};
        const overlay = $('#summary-review-overlay'), summary = $('#summary-review-textarea');
        const save = $('#summary-review-save'), regen = $('#summary-review-regenerate');
        const show = async () => {
            await emit('summary_review_ready', JSON.stringify(data));
            await wait(() => visible(overlay) && !save.disabled, '요약 확인 표시');
        };
        await show();
        const title = document.getElementById(overlay.getAttribute('aria-labelledby'));
        const accessible = overlay.getAttribute('aria-modal') === 'true' && !!title.innerText && hit(summary);
        const editableDuringReview = !$('#send-button').disabled;
        regen.click();
        const regenerating = save.disabled && visible(overlay);
        await show();
        const topics = $('#summary-review-topic-hints');
        topics.querySelectorAll('button').forEach(button => button.click());
        const emptied = !topics.querySelector('input, textarea') && !!topics.innerText.trim();
        $('#summary-review-cancel').click();
        const cancelled = !visible(overlay);
        await show();
        const original = summary.value;
        summary.value = '수정한 표본';
        const facts = $('#summary-review-user-facts');
        const consent = facts.querySelector('.summary-review-subject-confirm');
        const previousConsent = consent.checked;
        consent.click();
        const subject = facts.querySelector('.summary-review-subject');
        subject.value = '수정한 모형';
        subject.dispatchEvent(new Event('input', {bubbles:true}));
        const consentAfterEdit = consent.checked;
        const factText = facts.querySelector('textarea');
        factText.value = '[goal] 정사면체 접기';
        factText.dispatchEvent(new Event('input', {bubbles:true}));
        facts.querySelector('select').value = 'active';
        facts.querySelectorAll('input[name="summary-user-fact"]')[1].click();
        const state = [...facts.querySelectorAll('select')].at(-1);
        const oldState = state.value;
        state.value = 'active';
        $('#summary-review-add-ene-fact').click();
        [...document.querySelectorAll('#summary-review-ene-facts textarea')].at(-1).value = '새 합성 설명';
        topics.querySelector('[data-topic-field="text"]').value = '종이와 모서리';
        topics.querySelector('[data-topic-field="aliases"]').value = '가, 나';
        topics.querySelector('[data-topic-field="retrieval_terms"]').value = '다, 라';
        topics.querySelectorAll('[data-topic-field="confidence"]')[1].value = '';
        topics.querySelectorAll('button')[2].click();
        save.scrollIntoView({block:'center'});
        const saveReachable = hit(save);
        save.click();
        const saving = visible(overlay) && save.disabled && summary.disabled;
        await emit('summary_review_saved');
        await wait(() => !visible(overlay), '브리지 승인 후 닫기');
        data.review_id = 'shape-reconfirmed';
        await show();
        const revised = facts.querySelector('.summary-review-subject');
        revised.value = '수정한 모형';
        revised.dispatchEvent(new Event('input', {bubbles:true}));
        facts.querySelector('.summary-review-subject-confirm').click();
        save.click();
        await wait(async () => await pyBridge.recordedCount() === 5, '새 대상에 대한 명시적 승인 전달');
        return {original, accessible, editableDuringReview, regenerating, emptied, cancelled, previousConsent, consentAfterEdit, oldState,
                saving, saveReachable};
    """, viewport=(390, 520))
    assert report["value"] == {
        "original": "표본 초안", "accessible": True, "editableDuringReview": True, "regenerating": True,
        "emptied": True, "cancelled": True, "previousConsent": False, "consentAfterEdit": False,
        "oldState": "cancelled", "saving": True, "saveReachable": True,
    }
    assert [call[0] for call in report["calls"]] == ["summarize", "regenerate", "cancel", "approve", "approve"]
    payload, confirmed = [call[1] for call in report["calls"][-2:]]
    assert (payload["review_id"], payload["summary"]) == ("shape-review", "수정한 표본")
    assert payload["user_facts"] == ["[goal] 정사면체 접기", "[goal] 격자 접기"]
    assert payload["ene_facts"] == ["이전 설명", "새 합성 설명"]
    change, excluded, _ = payload["profile_selections"]
    assert change["proposal_id"] == "new-shape" and change["selected"] and not change["confirm_subject"]
    assert change["edits"] == {"category": "goal", "content": "정사면체 접기", "state": "active", "subject": "수정한 모형"}
    assert not excluded["selected"]
    reconfirmed = confirmed["profile_selections"][0]
    assert confirmed["review_id"] == "shape-reconfirmed"
    assert (reconfirmed["proposal_id"], reconfirmed["edits"]["subject"], reconfirmed["confirm_subject"]) == (
        "new-shape", "수정한 모형", True)
    meta = payload["memory_meta"]
    assert [meta["sample_key"], meta["memory_type"], meta["importance_reason"]] == ["retained", "sample-type", "sample-reason"]
    update, state_only = meta["profile_updates"]
    assert (update["replaces"], update["state"], update["manual_edit"]) == ("prior", "active", True)
    assert (state_only["content"], state_only["state"], state_only["manual_edit"]) == ("격자 접기", "active", True)
    first, second = payload["topic_hints"]
    assert (first["text"], first["aliases"], first["retrieval_terms"]) == ("종이와 모서리", ["가", "나"], ["다", "라"])
    assert [first["confidence"], second["confidence"]] == [0, 0.67]


def test_mood_meter_reads_native_snapshot_and_renames_it_when_locale_changes(run_page):
    payloads = []
    for language in ("ko", "en", "ja"):
        t = I18n(language, system_locale=language).t
        actions = {}
        for name in ("promises", "proactive", "goals", "live2dParameters"):
            key = f"chat.actions.{name}"
            actions[name] = {"label": t(key + ".label" if name == "live2dParameters" else key), "title": t(key + ".title")}
        payloads.append({"resolvedLanguage": language, "input": {"placeholder": t("chat.input.placeholder")},
                         "send": t("chat.send"), "actions": actions, "mood": {"axis": {
                             axis: t(f"chat.mood.axis.{axis}") for axis in ("valence", "bond", "energy", "stress")
                         }}})
    report = run_page("""
        $('#floating-actions-toggle').click();
        $('#mood-toggle-floating-btn').click();
        const primary = $('#mood-detail-primary'), secondary = $('#mood-detail-secondary');
        const meter = $('#mood-detail-trust');
        await wait(() => visible(primary) && visible(meter), '기분 콜백을 화면에 표시');
        const labels = [], menus = [], fields = [], axes = [], buttons = [
            '#promise-reminders-floating-btn','#proactive-conversations-floating-btn',
            '#goal-toggle-floating-btn','#live2d-parameters-floating-btn'].map($);
        $('#floating-actions-toggle').click();
        await wait(() => visible(buttons[0]), '빠른 메뉴 항목 표시');
        const reset = $('#mood-state-reset-btn');
        for (const config of fixture) {
            applyENEUiStrings(config);
            labels.push([document.documentElement.lang, primary.innerText, meter.title,
                meter.getAttribute('aria-valuetext'), reset.innerText, reset.ariaLabel]);
            fields.push([$('#chat-input').placeholder, $('#send-button').innerText]);
            axes.push(['valence','bond','energy','stress'].map(axis => $('#mood-meter-name-' + axis).innerText));
            menus.push([buttons.map(b => b.innerText), buttons[2].ariaLabel]);
        }
        const centered = buttons.every(button => {
            const range = document.createRange();
            range.selectNodeContents(button);
            const r = range.getBoundingClientRect(), b = button.getBoundingClientRect();
            return Math.abs((r.left - b.left) - (b.right - r.right)) < 2;
        });
        const label = document.getElementById(meter.getAttribute('aria-labelledby'));
        return {labels, menus, fields, axes, centered, secondary: visible(secondary), name:label.innerText, role:meter.getAttribute('role'),
                level:meter.getAttribute('aria-valuenow'), filled:meter.getBoundingClientRect().width /
                    meter.parentElement.getBoundingClientRect().width};
    """, fixture=payloads, mood={"primary_emotion": "sadness", "relationship": {"trust": 0.37}})
    value = report["value"]
    assert value["labels"] == [
        ["ko", "슬픔", "신뢰", "높음", "상태 초기화", "상태 초기화"],
        ["en", "Sadness", "Trust", "High", "Reset state", "Reset state"],
        ["ja", "悲しみ", "信頼", "高い", "状態をリセット", "状態をリセット"],
    ]
    for index, payload in enumerate(payloads):
        assert value["fields"][index] == [payload["input"]["placeholder"], payload["send"]]
        assert value["axes"][index] == list(payload["mood"]["axis"].values())
        assert value["menus"][index] == [
            [action["label"] for action in payload["actions"].values()], payload["actions"]["goals"]["title"]
        ]
    assert value["centered"]
    assert not value["secondary"] and value["name"]
    assert (value["role"], value["level"]) == ("meter", "2")
    assert value["filled"] == pytest.approx(0.685, abs=0.02)


def test_missing_mood_data_and_cancelled_reset_leave_no_asserted_trust(run_page):
    report = run_page("""
        $('#floating-actions-toggle').click();
        $('#mood-toggle-floating-btn').click();
        const primary = $('#mood-detail-primary'), meter = $('#mood-detail-trust');
        const initial = [visible(primary), visible(meter)];
        const update = async data => {
            await pyBridge.setMoodFixture(JSON.stringify(data));
            await emit('mood_changed', 'calm', 0, 0, 0, 0, 'steady');
        };
        await update({relationship:{trust:0.8}});
        await wait(() => visible(meter), '신뢰 눈금 표시');
        await update({relationship:{trust:'invalid'}});
        await wait(() => !visible(meter), '잘못된 눈금 감추기');
        const reset = $('#mood-state-reset-btn');
        reset.click();
        return {initial, now:meter.getAttribute('aria-valuenow'), text:meter.getAttribute('aria-valuetext'),
                resetEnabled:!reset.disabled};
    """)
    assert report["value"] == {"initial": [False, False], "now": None, "text": None, "resetEnabled": True}
    assert len(report["confirmations"]) == 1 and report["confirmations"][0]
    assert report["calls"] == []


def test_chat_resize_restores_height_and_persists_only_completed_drag(run_page):
    report = run_page("""
        const panel = $('#chat-container'), handle = $('[role="separator"]');
        const height = () => panel.getBoundingClientRect().height;
        setChatPanelHeight(200);
        const restored = height();
        const drag = (type, y) => handle.dispatchEvent(new PointerEvent(type, {
            pointerId:1, pointerType:'mouse', button:0, bubbles:true, cancelable:true, clientY:y,
        }));
        drag('pointerdown', 250);
        drag('pointermove', 200);
        const grown = height();
        drag('pointerup', 200);
        drag('pointerdown', 200);
        drag('pointermove', 180);
        drag('pointercancel', 180);
        return {restored, grown, viewport:window.innerHeight};
    """)
    value = report["value"]
    assert value["restored"] == pytest.approx(200, abs=1)
    assert value["restored"] < value["grown"] < value["viewport"]
    assert report["calls"] == [["height", pytest.approx(value["grown"], abs=1)]]


def test_split_message_types_in_order_and_edits_as_one_message(run_page):
    report = run_page(r"""
        await wait(() => $('#chat-messages').innerText.includes('시작 표본'), '초기 대화 수신');
        setTypingEffectConfig({enabled:true, speed:'fast'});
        setMessageSplitConfig({enabled:true});
        const history = $('#chat-messages'), states = [];
        const read = () => Array.from(history.querySelectorAll('.user .message-bubble'), e => e.innerText);
        const observer = new MutationObserver(() => states.push(read()));
        observer.observe(history, {subtree:true, characterData:true, childList:true});
        const delivered = (event_seq, op, text) => emit('chat_display_event', JSON.stringify({
            server_epoch:'sample', conversation_id:'shapes', event_seq, conversation_revision:event_seq, op,
            message:{id:'draft', role:'user', displayed_at:'2099-01-01T10:00:00Z', text}
        }));
        const first = '첫째 표본 조각', second = '둘째 조각';
        await delivered(2, 'append', first + '\n' + second);
        await wait(() => read().at(-1) === second, '나뉜 말풍선 표시');
        observer.disconnect();
        const [firstRect, nextRect] = [...history.querySelectorAll('.user .message-bubble')].map(node => node.getBoundingClientRect());
        const stacked = firstRect.bottom <= nextRect.top && Math.abs(firstRect.right - nextRect.right) < 1;
        const edit = $('.user .message-edit-btn');
        edit.click();
        const editor = $('.inline-edit-input'), save = $('.inline-edit-save');
        const draft = editor.value;
        await emit('request_pending_changed', true);
        await wait(() => save.disabled, '편집 저장 잠금');
        await emit('request_pending_changed', false);
        await wait(() => !save.disabled, '편집 저장 복구');
        $('.inline-edit-cancel').click();
        setTypingEffectConfig({enabled:false});
        setMessageSplitConfig({enabled:false});
        await delivered(3, 'replace', '셋째 조각\n넷째 조각');
        await wait(() => read()[0] === '셋째 조각\n넷째 조각', '단일 말풍선으로 교체');
        return {draft, final:read(), stacked, partial:states.some(s => s.length === 1 && s[0].length > 0 && s[0] !== first),
                earlySecond:states.some(s => s.length > 1 && s[0] !== first)};
    """, messages=[{"id": "seed", "role": "assistant", "text": "시작 표본"}])
    assert report["value"] == {
        "draft": "첫째 표본 조각\n둘째 조각", "final": ["셋째 조각\n넷째 조각"], "stacked": True, "partial": True, "earlySecond": False,
    }


def test_image_opens_from_media_and_requires_confirmation_before_deletion(run_page):
    image = "data:image/svg+xml," + quote(
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="72"><rect width="120" height="72"/></svg>'
    )
    report = run_page("""
        await wait(() => $('#chat-messages').innerText.includes('종이 모형'), '첨부 메시지 표시');
        const caption = $('.message-attachment-caption'), media = $('.message-attachment-media');
        const lightbox = $('#image-lightbox-overlay'), confirm = $('#attachment-delete-confirm-overlay');
        caption.click();
        const captionOpened = visible(lightbox);
        media.click();
        const enlarged = [visible(lightbox), $('#image-lightbox-image').alt];
        document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape'}));
        const closed = !visible(lightbox);
        const remove = $('.message-attachment-delete-btn');
        remove.scrollIntoView({block:'center'});
        const input = $('#chat-input').getBoundingClientRect();
        await pyBridge.movePointer(input.x + input.width / 2, input.y + input.height / 2);
        await wait(() => !visible(remove), '이미지 밖에서 삭제 버튼 감추기');
        const bounds = remove.getBoundingClientRect(), edge = media.getBoundingClientRect().left;
        await pyBridge.movePointer((edge + bounds.left) / 2, bounds.y + bounds.height / 2);
        await wait(() => hit(remove), '사진 위에 마우스를 올리면 삭제 버튼 표시');
        remove.click();
        const warning = $('#attachment-delete-confirm-body').innerText;
        const before = visible(confirm) && !visible(lightbox);
        $('#attachment-delete-confirm-no').click();
        const kept = !!$('.message-attachment-media img') && !visible(confirm);
        remove.click();
        $('#attachment-delete-confirm-yes').click();
        await wait(() => !$('.message-attachment-media img'), '삭제된 첨부 숨기기');
        await wait(async () => await pyBridge.recordedCount() === 1, '첨부 삭제 전달');
        return {captionOpened, enlarged, closed, before, kept, warning,
                replacement: $('#chat-messages').innerText};
    """, messages=[{"id": "sheet", "role": "user", "text": "종이 모형",
                    "attachments": [{"id": "tile", "name": "tile.svg", "type": "image/svg+xml",
                                     "category": "image", "dataUrl": image}]}])
    value = report["value"]
    assert not value["captionOpened"] and value["enlarged"] == [True, "tile.svg"]
    assert value["closed"] and value["before"] and value["kept"]
    assert "\n" in value["warning"] and "컨텍스트" in value["warning"] and "삭제" in value["replacement"]
    assert report["calls"] == [["delete", "sheet", "tile"]]


def test_parameter_panel_keyboard_drag_and_switch_between_avatar_modes(run_page):
    report = run_page("""
        $('#floating-actions-toggle').click();
        const button = $('#live2d-parameters-floating-btn');
        button.click();
        const panel = $('#live2d-parameters-panel'), tablist = panel.querySelector('[role="tablist"]');
        const tabs = [...tablist.querySelectorAll('[role="tab"]')], list = panel.querySelector('[role="tabpanel"]');
        const search = panel.querySelector('input[type=search]');
        const header = $('#live2d-parameters-panel-header'), close = $('#live2d-parameters-close-btn');
        applyENEUiStrings({live2dParameters:{save:'표본 설정 저장'}});
        const save = [...panel.querySelectorAll('button')].find(control => control.innerText === '표본 설정 저장');
        const awaitingModel = visible(save) && save.disabled && search.disabled;
        close.focus();
        await pyBridge.pressKey('Tab');
        await wait(() => document.activeElement !== close, '키보드로 닫기에서 다음 조작 요소로 이동');
        const keyboardInTabs = tabs.includes(document.activeElement);
        const selectedName = () => document.getElementById(list.getAttribute('aria-labelledby')).textContent;
        const before = selectedName();
        const favorite = tabs.find(tab => tab.ariaSelected === 'false');
        favorite.click();
        const selected = tabs.filter(tab => tab.ariaSelected === 'true');
        const accessible = [!!button.ariaLabel, !!search.ariaLabel, keyboardInTabs,
            selected.length === 1 && selected[0] === favorite, favorite.getAttribute('aria-controls') === list.id];
        const old = panel.getBoundingClientRect();
        const pointer = (node, type, x, y) => node.dispatchEvent(new PointerEvent(type, {
            pointerId:1, button:0, bubbles:true, cancelable:true, clientX:x, clientY:y
        }));
        pointer(header, 'pointerdown', old.left + 10, old.top + 10);
        pointer(window, 'pointermove', -80, -90);
        pointer(window, 'pointerup', -80, -90);
        const moved = panel.getBoundingClientRect();
        const dragged = moved.left < old.left && moved.top < old.top && moved.left >= 0 && moved.top >= 0 && hit(close);
        const after = selectedName();
        close.click();
        const closed = !visible(panel);
        const openMenu = () => {
            const toggle = $('#floating-actions-toggle');
            if (toggle.getAttribute('aria-expanded') !== 'true') toggle.click();
        };
        openMenu();
        await wait(() => visible(button), '모델 전환 전 조정 버튼');
        const pending = applyENEModelSettings({modelPath:'./sample.model3.json'});
        const first = modelLoads[0], second = modelLoads.at(-1);
        const normal = PIXI.Texture.WHITE, bright = PIXI.Texture.EMPTY;
        PIXI.Texture.from = key => key === 'sample-normal' ? normal : bright;
        await applyENEModelSettings({avatarMode:'image', imageAvatar:{images:{normal:'sample-normal', bright:'sample-bright'}}});
        openMenu();
        const sprite = avatarStage.children[0], baseY = sprite.y;
        const imageMode = !visible(button) && sprite.texture === normal && modelLoads.length === 2;
        let discarded = false;
        first.resolve({destroy() { discarded = true; }});
        second.reject(new Error('합성 모델 읽기 실패'));
        await pending;
        const kept = discarded && avatarStage.children.length === 1 && avatarStage.children[0] === sprite;
        await emit('expression_changed', 'bright');
        await wait(() => sprite.texture === bright, '선택한 표정 이미지 표시');
        await emit('gesture_requested', 'nod');
        await wait(() => isSyntheticGestureActive(), '음성 제스처 예약');
        await emit('mouth_pose_update', JSON.stringify({source:'viseme', open:0.8}));
        await wait(() => sprite.y < baseY, '음성에 따라 아바타 이동');
        await emit('lip_sync_update', 0);
        await wait(() => sprite.y === baseY, '다시 정지 위치로 복귀');
        const resumed = applyENEModelSettings({avatarMode:'live2d', modelKey:'sample', parameterOverrides:{values:{ParamSample:0.4}}});
        const last = modelLoads.at(-1), parameters = new Map(), model = new PIXI.Sprite(normal);
        model.internalModel = {coreModel:{getParameterIndex:() => 0,
            setParameterValueById:(id, value) => parameters.set(id, value)}};
        last.resolve(model);
        await resumed;
        openMenu();
        const reloaded = [modelLoads.length, last.url === second.url, avatarStage.children[0] === model,
            visible(button), parameters.get('ParamSample')];
        return {before, after, accessible, dragged, awaitingModel, closed, imageMode, kept, reloaded,
                filtered:Array.from(document.querySelectorAll('body *')).filter(el => getComputedStyle(el).backdropFilter !== 'none').length};
    """)
    value = report["value"]
    assert value["before"] and value["after"] and value["before"] != value["after"]
    assert value["accessible"] == [True] * 5
    assert value["dragged"] and value["closed"] and value["awaitingModel"]
    assert value["imageMode"] and value["kept"]
    assert value["reloaded"] == [3, True, True, True, 0.4]
    assert value["filtered"] == 0

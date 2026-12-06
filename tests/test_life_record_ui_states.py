"""배포 화면에서 생활 기록을 읽고 조작해 브리지 요청과 사용자에게 보이는 결과를 확인한다."""

import pytest

from src.core.overlay_window import OverlayWindow
from tests.test_chat_web_page import run_page, web_entry  # noqa: F401


pytestmark = pytest.mark.parametrize(
    "run_page", [("--force-prefers-reduced-motion",)], indirect=True, scope="module", ids=["reduced-motion"],
)


@pytest.fixture
def panel_page(run_page):
    def run(script, **options):
        return run_page("""
            const node = suffix => document.getElementById('life-records-' + suffix);
            const panel = node('panel'), date = node('date-input'), status = node('status'), list = node('list');
            const trigger = node('floating-btn'), menu = $('#floating-actions-menu'), toggle = $('#floating-actions-toggle');
            const api = window.eneLifeRecordPanel;
            api.setNowProvider(() => new Date('2099-08-07T10:00:00Z'));
            const open = () => { toggle.click(); trigger.click(); };
            const record = (id, fields = {}) => ({
                id, inactive_started_at:'2099-08-06T14:30:00Z', returned_at:'2099-08-06T15:30:00Z',
                entries:[], ending_state:{place:'모형 전시장', summary:'종이 접기'}, ...fields,
            });
            const request = async () => {
                const calls = await pyBridge.recordedCalls();
                const [, requested_date, request_id] = calls.filter(([name]) => name === 'life-list').at(-1);
                return {requested_date, request_id};
            };
            const deliver = raw => emit('life_record_items_updated', raw);
            const ready = async (fields = {}) => deliver(JSON.stringify({
                ...await request(), status:'ready', language:'ko', view_timezone:'Asia/Seoul',
                records:[record('first'), record('latest')], latest_id:'latest', life_records_writable:true, ...fields,
            }));
            const notice = code => emit('life_record_notice', code);
            const cards = () => [...list.querySelectorAll('article')].map(card => card.dataset.recordId);
            const regenerate = () => list.querySelector('.life-record-regenerate');
        """ + script, **options)
    return run


def test_menu_navigation_tracks_today_across_timezone_midnight_and_falls_back_to_utc(panel_page):
    report = panel_page("""
        let now = new Date('2099-08-06T15:30:00Z');
        api.setNowProvider(() => now);
        api.setUiContext({todayIso:'2001-01-02', viewTimezone:'Asia/Seoul'});
        const menuState = () => [visible(menu), menu.hidden, menu.inert, menu.ariaHidden, toggle.ariaExpanded];
        const closed = menuState();
        trigger.focus();
        const cannotFocus = document.activeElement !== trigger;
        toggle.click();
        await wait(() => visible(menu), '빠른 메뉴 펼치기');
        const opened = menuState();
        trigger.click();
        const region = document.getElementById(trigger.getAttribute('aria-controls'));
        const label = document.getElementById(region.getAttribute('aria-labelledby'));
        const semantics = [region === panel && visible(region), region.role, !!label.innerText.trim(), date.type,
            status.role, status.ariaLive, status.ariaAtomic, document.activeElement === date, trigger.ariaExpanded];
        node('previous-btn').click();
        node('next-btn').click();
        date.value = '2099-08-03';
        date.dispatchEvent(new Event('change', {bubbles:true}));
        node('today-btn').click();
        now = new Date('2099-08-07T14:30:00Z');
        node('today-btn').click();
        now = new Date('2099-08-07T15:30:00Z');
        node('today-btn').click();
        const localDay = date.value;
        api.setUiContext({viewTimezone:'Invalid/Zone'});
        node('today-btn').click();
        await pyBridge.pressKey('Escape');
        await wait(() => !visible(panel), '패널에서 Escape 처리');
        return {closed, opened, after:menuState(), cannotFocus, semantics, localDay, date:date.value,
                dismissed:[visible(panel), trigger.ariaExpanded, document.activeElement === toggle]};
    """)
    view = report["value"]
    assert view["closed"] == view["after"] == [False, True, True, "true", "false"]
    assert view["opened"] == [True, False, False, "false", "true"]
    assert view["cannotFocus"] and view["dismissed"] == [False, "false", True]
    assert view["semantics"] == [True, "region", True, "date", "status", "polite", "true", True, "true"]
    names, dates, ids = zip(*report["calls"], strict=True)
    assert set(names) == {"life-list"} and len(set(ids)) == len(ids) == 8
    assert list(dates) == ["2099-08-07", "2099-08-06", "2099-08-07", "2099-08-03",
                           "2099-08-07", "2099-08-07", "2099-08-08", "2099-08-07"]
    assert (view["localDay"], view["date"]) == ("2099-08-08", "2099-08-07")


def test_stale_or_malformed_replies_then_retry_empty_day_and_settings(panel_page):
    report = panel_page("""
        open();
        const stale = await request();
        node('previous-btn').click();
        for (const fields of [stale, {request_id:stale.request_id}, {requested_date:stale.requested_date},
                {...stale, records:'invalid'}, {...stale, records:[record('bad', {entries:[null]})]}]) {
            await ready(fields);
            if (cards().length || status.dataset.state !== 'loading') throw Error('이전 날짜의 응답을 표시함');
        }
        const malformed = ['{', 'null', 'invalid', [null], [record('first'), record('bad', {entries:[null]})],
            [record('bad', {ending_state:[]})], [record('bad', {entries:[{started_at:7, ended_at:'', place:null, activity:[]}]})]];
        const states = [];
        for (const data of malformed) {
            if (data === '{' || data === 'null') await deliver(data);
            else await ready({records:data});
            states.push([status.dataset.state, cards().length, api.getState().records.length,
                visible(list.querySelector('.life-record-retry'))]);
        }
        await ready({language:'ja', records:[]});
        const empty = [status.dataset.state, status.innerText, list.childElementCount];
        await notice('read_error');
        const retry = list.querySelector('button');
        const failed = [status.dataset.state, status.innerText, retry.innerText];
        retry.click();
        const loading = [status.dataset.state, list.childElementCount];
        await notice('world_empty');
        const settings = list.querySelector('button');
        settings.click();
        return {states, empty, failed, loading, settings:settings.innerText};
    """)
    assert report["value"] == {
        "states": [["error", 0, 0, True]] * 7,
        "empty": ["empty", "この日の生活記録はありません。", 0],
        "failed": ["error", "生活記録を読み込めませんでした。", "再試行"],
        "loading": ["loading", 0], "settings": "生活環境の設定を開く",
    }
    first, previous, retry, settings = report["calls"]
    assert first[:2] == ["life-list", "2099-08-07"]
    assert previous[:2] == retry[:2] == ["life-list", "2099-08-06"] and previous[2] != retry[2]
    assert settings == ["settings", "life_world"]


def test_bridge_renders_ordered_records_midnight_ranges_and_literal_private_text(panel_page):
    report = panel_page("""
        open();
        const place = '<img alt="표본 삼각형">', activity = '**접기** <script type="text/plain">표본 원</script>';
        const sample = record('latest', {entries:[{started_at:'2099-08-06T14:30:00Z', ended_at:'2099-08-06T15:30:00Z',
            place, activity}], ending_state:{place:'홀', summary:'<b>표본 모서리</b>'}});
        const first = record('z-first', {inactive_started_at:'2099-08-05T10:00:00Z', returned_at:'2099-08-05T11:00:00Z'});
        await ready({language:'en', records:[first, sample]});
        const entry = list.querySelector('.life-record-entry'), ending = regenerate().closest('article');
        return {cards:cards(), latest:regenerate().dataset.recordId, state:status.dataset.state,
            time:entry.querySelector('.life-record-entry-time').innerText,
            place:entry.querySelector('.life-record-entry-place').innerText,
            strong:entry.querySelector('strong').innerText, activity:entry.querySelector('.life-record-entry-activity').innerText,
            ending:ending.querySelector('.life-record-ending-summary').innerText, injected:!!list.querySelector('img,script,b')};
    """, private_samples={"place": "표본 삼각형", "activity": "표본 원", "ending": "표본 모서리"})
    view = report["value"]
    assert (view["cards"], view["latest"], view["state"]) == (["z-first", "latest"], "latest", "ready")
    assert view["time"].count("2099") == 2 and "Aug 6" in view["time"] and "Aug 7" in view["time"]
    assert view["place"] == '<img alt="표본 삼각형">' and view["strong"] == "접기"
    assert view["activity"] == '접기 <script type="text/plain">표본 원</script>' and view["ending"] == "<b>표본 모서리</b>"
    assert not view["injected"] and report["consoleFields"] == []


def test_record_language_stays_in_panel_and_native_locale_updates_both_document_and_panel(panel_page):
    overlay = OverlayWindow.__new__(OverlayWindow)
    payload = overlay._resolve_ui_strings_payload({"ui_language": "en"})
    assert payload["resolvedLanguage"] == "en"
    payload["lifeRecords"].update(title="표본 제목", today="표본 기준일", date="표본 날짜 선택")
    view = panel_page("""
        applyENEUiStrings({resolvedLanguage:'ko'});
        open();
        await ready({language:'ja'});
        const button = regenerate();
        button.click();
        const dialog = $('[role="alertdialog"]');
        const label = () => document.getElementById(dialog.getAttribute('aria-labelledby')).innerText;
        const description = () => document.getElementById(dialog.getAttribute('aria-describedby')).innerText;
        const japanese = [document.documentElement.lang, button.innerText, button.ariaLabel, label(), description(),
            ...[...dialog.querySelectorAll('button')].map(item => item.innerText)];
        applyENEUiStrings(fixture);
        return {japanese, native:[document.documentElement.lang, trigger.innerText, node('panel-title').innerText,
            node('today-btn').innerText, date.ariaLabel, label()]};
    """, fixture=payload)["value"]
    assert view["japanese"] == ["ko", "再作成", "最新の生活記録を再作成", "最新の生活記録を再作成",
                                "APIを呼び出してこの記録を作り直し、元の記録と置き換えます。", "キャンセル", "再作成"]
    assert view["native"] == ["en", "Life", "표본 제목", "표본 기준일", "표본 날짜 선택", payload["lifeRecords"]["regenerateTitle"]]


def test_latest_regeneration_requires_write_permission_and_dialog_confirmation(panel_page):
    report = panel_page("""
        open();
        const states = [];
        for (const [writable, reason] of [[false, 'session_lease_unavailable'], [undefined, undefined], ['true', 'unknown-sample']]) {
            await ready({life_records_writable:writable, read_only_reason:reason});
            const button = regenerate();
            button.click();
            states.push([list.querySelectorAll('button').length, button.disabled, visible(panel.querySelector('[role="alertdialog"]')), status.dataset.state,
                !!status.innerText.trim(), api.getState().readOnlyReason]);
        }
        await ready({latest_id:'another-date'});
        const offDate = [cards(), list.querySelectorAll('button').length];
        await ready();
        const offered = [...list.querySelectorAll('button')].map(button => [button.closest('article').dataset.recordId, button.disabled]);
        const button = regenerate();
        button.click();
        const dialog = $('[role="alertdialog"]'), [cancel, confirm] = dialog.querySelectorAll('button');
        const opened = visible(dialog) && dialog.ariaModal === 'true' && document.activeElement === cancel;
        cancel.dispatchEvent(new KeyboardEvent('keydown', {key:'Tab', shiftKey:true, bubbles:true, cancelable:true}));
        const reverse = document.activeElement === confirm;
        await pyBridge.pressKey('Tab');
        await wait(() => document.activeElement === cancel, '마지막 버튼에서 Tab을 누르면 취소로 이동');
        const forward = document.activeElement === cancel;
        await pyBridge.pressKey('Escape');
        await wait(() => !visible(dialog), '재생성 대화 상자에서 Escape 처리');
        const escaped = !visible(dialog) && visible(panel) && document.activeElement === button;
        button.click();
        cancel.click();
        const cancelled = !visible(dialog) && document.activeElement === button && !$('#chat-input').disabled;
        const callsAtCancel = await pyBridge.recordedCount();
        button.click();
        confirm.click();
        confirm.click();
        const submitted = !visible(dialog) && $('#chat-input').disabled && status.dataset.state === 'regenerating' && !!status.innerText;
        await notice('busy');
        return {states, offDate, offered, opened, reverse, forward, escaped, cancelled, callsAtCancel, submitted,
                rejected:[status.dataset.state, cards(), $('#chat-input').disabled, regenerate().disabled]};
    """)
    assert report["value"] == {
        "states": [[1, True, False, "read_only", True, reason] for reason in ("session_lease_unavailable", "", "")],
        "offDate": [["first", "latest"], 0], "offered": [["latest", False]],
        "opened": True, "reverse": True, "forward": True, "escaped": True, "cancelled": True, "callsAtCancel": 1,
        "submitted": True, "rejected": ["busy", ["first", "latest"], False, False],
    }
    assert report["calls"][1:] == [["life-regenerate", "latest"]]


def test_backend_completion_restores_visible_focus_after_regeneration_rerenders_cards(panel_page):
    report = panel_page("""
        open();
        await ready();
        const attempts = [];
        for (const closeEarly of [false, true]) {
            const old = regenerate();
            old.click();
            $('.life-record-regeneration-confirm').click();
            await emit('request_pending_changed', true);
            await notice('generation_failed');
            const failed = [status.dataset.state, cards(), old.isConnected, regenerate().disabled];
            if (closeEarly) node('close-btn').click();
            await emit('request_pending_changed', false);
            attempts.push({failed, panel:visible(panel), focus:document.activeElement.id, unlocked:!$('#chat-input').disabled});
        }
        return attempts;
    """)
    for attempt, closed in zip(report["value"], (False, True), strict=True):
        assert attempt["failed"] == ["generation_failed", ["first", "latest"], False, True]
        assert attempt["panel"] is not closed and attempt["unlocked"]
        assert attempt["focus"] == ("floating-actions-toggle" if closed else "life-records-date-input")
    assert report["calls"][1:] == [["life-regenerate", "latest"]] * 2


def test_backend_lock_preserves_draft_files_and_selection_while_navigation_and_stage_updates_continue(panel_page):
    report = panel_page("""
        await wait(() => $('.message-bubble'), '브리지의 대화 준비');
        setTypingEffectConfig({enabled:false});
        setRecentEditButtonEnabled(true);
        setRerollButtonEnabled(true);
        $('.message-edit-btn').click();
        open();
        await ready();
        const input = $('#chat-input'), picker = $('#image-input'), loading = $('#loading-indicator');
        const selectors = ['#chat-input', '#send-button', '#attach-button', '#image-input', '.message-edit-btn',
            '.message-reroll-btn', '.inline-edit-save', '.inline-edit-input', '.inline-edit-cancel', '.life-record-regenerate'];
        const disabled = () => selectors.map(selector => $(selector).disabled);
        input.value = '합성 격자 초안';
        input.setSelectionRange(3, 5);
        const transfer = new DataTransfer();
        transfer.items.add(new File(['격자'], 'grid.txt'));
        picker.files = transfer.files;
        const files = picker.files;
        $('#send-button').disabled = $('.message-reroll-btn').disabled = regenerate().disabled = true;
        const before = disabled(), pending = active => emit('request_pending_changed', active);
        const stage = value => emit('request_pending_stage_changed', value);
        await stage('life_record');
        await pending(true);
        await pending(true);
        const during = disabled();
        await pending(false);
        await pending(false);
        const after = disabled();
        applyENEUiStrings({resolvedLanguage:'ko', loading:'표본 대기', loadingSearching:'표본 검색'});
        await pending(true);
        await wait(() => visible(loading), '대기 표시가 화면에 나타남');
        const stages = [];
        for (const value of ['searching', ' LIFE_RECORD ', 'life_record_regeneration', 'unknown']) {
            await stage(value);
            stages.push(loading.querySelector('.typing-text').innerText);
        }
        await emit('message_received', '완성된 도형 표본', 'normal', '');
        await wait(() => $('#chat-messages').innerText.includes('완성된 도형 표본'), '답변 표시');
        await new Promise(resolve => setTimeout(resolve, 0));
        const afterReply = disabled(), stillLoading = visible(loading);
        const navigable = ['close-btn', 'date-input', 'previous-btn', 'next-btn'].every(name => !node(name).disabled);
        node('previous-btn').click();
        node('next-btn').click();
        date.value = '2099-08-02';
        date.dispatchEvent(new Event('change'));
        node('close-btn').click();
        await pending(false);
        return {before, during, after, stages, afterReply, stillLoading, navigable, ended:!visible(loading) && !visible(panel) && !input.disabled,
            draft:[input.value, input.selectionStart, input.selectionEnd], files:[files === picker.files, picker.files[0].name]};
    """, messages=[{"id": "input", "role": "user", "text": "합성 격자"}, {"id": "reply", "role": "assistant", "text": "합성 선분"}])
    view = report["value"]
    assert view["before"] == view["after"] == [False, True, False, False, False, True, False, False, False, True]
    assert view["afterReply"] == view["during"] == [True] * 10
    assert view["stillLoading"] and view["ended"] and view["navigable"]
    assert view["stages"] == ["표본 검색", "복귀 기록 정리 중…", "생활 기록 다시 만드는 중…", "표본 대기"]
    assert view["draft"] == ["합성 격자 초안", 3, 5] and view["files"] == [True, "grid.txt"]
    assert [call[1] for call in report["calls"]] == ["2099-08-07", "2099-08-06", "2099-08-07", "2099-08-02"]


def test_menu_panel_and_dialog_fit_viewport_with_keyboard_pointer_and_reduced_motion(panel_page):
    sizes = [(960, 720), (350, 600)]
    views = panel_page("""
        const box = node => node.getBoundingClientRect();
        const touchTarget = node => box(node).width >= 44 && box(node).height >= 44;
        const focusRing = node => node.matches(':focus-visible') && parseFloat(getComputedStyle(node).outlineWidth) >= 2;
        const fits = node => box(node).left >= 0 && box(node).top >= 0 && box(node).right <= innerWidth && box(node).bottom <= innerHeight;
        const views = [];
        for (const [width, height] of fixture) {
            await pyBridge.resizeViewport(width, height);
            await wait(() => innerWidth === width && innerHeight === height, 'Qt 화면 크기 변경');
            await pyBridge.movePointer(0, 0);
            toggle.click();
            trigger.scrollIntoView({block:'nearest'});
            await wait(() => hit(trigger) && touchTarget(trigger), '메뉴를 펼친 뒤 생활 기록 버튼에 포인터 도달');
            const originalBackground = getComputedStyle(trigger).backgroundColor;
            const center = box(trigger);
            await pyBridge.movePointer(center.x + center.width / 2, center.y + center.height / 2);
            await wait(() => trigger.matches(':hover') && getComputedStyle(trigger).backgroundColor !== originalBackground, '호버 강조 표시');
            toggle.focus();
            await pyBridge.pressKey('Tab');
            await wait(() => document.activeElement !== toggle && document.activeElement.matches(':focus-visible'), '메뉴 키보드 탐색');
            trigger.focus();
            const menuButton = touchTarget(trigger) && focusRing(trigger);
            trigger.click();
            const word = 'A'.repeat(300);
            await ready({records:Array.from({length:12}, (_, i) => record(String(i), {ending_state:{place:'홀', summary:word}})), latest_id:'11'});
            const previous = node('previous-btn'), today = node('today-btn'), summary = $('.life-record-ending-summary');
            previous.focus();
            const panelFocus = focusRing(previous);
            const targets = [previous, node('next-btn'), node('close-btn'), today].every(touchTarget);
            const wrapped = box(summary).height > 2 * parseFloat(getComputedStyle(summary).lineHeight)
                && list.scrollWidth <= list.clientWidth + 1;
            list.scrollTop = list.scrollHeight;
            const userScroll = ['auto', 'scroll'].includes(getComputedStyle(list).overflowY) && list.scrollTop > 0;
            const layout = {fits:fits(panel) && box(panel).top > 0, width:box(panel).width,
                controlsFit:[previous, date, node('next-btn'), today].every(el => box(el).left >= box(panel).left && box(el).right <= box(panel).right),
                newRow:box(today).top >= box(previous).bottom, scrolled:userScroll, wrapped};
            regenerate().click();
            const overlay = $('[role="alertdialog"]'), dialog = overlay.querySelector('.life-record-regeneration-dialog');
            const [cancel, confirm] = dialog.querySelectorAll('button');
            const modal = visible(overlay) && fits(dialog) && focusRing(cancel) && [cancel, confirm].every(button => touchTarget(button) && hit(button));
            // 호스트 테마가 모션을 추가해도 브라우저의 모션 감소 선택이 버튼과 대화 상자에 적용되어야 한다.
            const theme = document.createElement('style');
            theme.textContent = ':where(.life-record-regeneration-dialog, .life-record-regeneration-confirm) {transition-duration: 1s}';
            document.head.prepend(theme);
            const motion = [trigger, dialog, confirm].map(el => getComputedStyle(el).transitionDuration.split(',')
                .every(seconds => parseFloat(seconds) < 0.001));
            views.push({menuButton, panelFocus, targets, layout, modal, motion, reduced:matchMedia('(prefers-reduced-motion: reduce)').matches});
            cancel.click();
            node('close-btn').click();
            theme.remove();
        }
        return views;
    """, viewport=sizes[0], fixture=sizes)["value"]
    for view, viewport in zip(views, sizes, strict=True):
        assert view["menuButton"] and view["panelFocus"] and view["targets"] and view["modal"]
        assert view["reduced"] and view["motion"] == [True, True, True]
        layout = view["layout"]
        assert layout["fits"] and layout["scrolled"] and layout["wrapped"] and layout["controlsFit"]
        assert layout["width"] == pytest.approx(min(420, viewport[0] - 24), abs=2)
        assert layout["newRow"] is (viewport[0] < 420)

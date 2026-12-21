"""마지막 질문 장면을 공유 권한과 답변 교체 시점에 맞춰 재사용한다."""
from hashlib import sha256
import json
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import pyqtSignal

from src.ai.response_protocol import ResponseDeliveryMetadata
from src.core.bridge_mixins import chat_flow
from src.core.companion.input_uploads import UploadStore
from src.core.screen_frame import ScreenFrame, SCREEN_UNAVAILABLE_HINT
from tests.companion_helpers import sample_id
from tests.test_companion_admission import admission, mobile_message  # noqa: F401
from tests.test_companion_camera_transport import picture
from tests.test_companion_chat_actions import action
from tests.test_companion_edit_reroll import command, state
from tests.test_mobile_camera_routing import enable_camera, message, setup_cameras
from tests.test_screen_input_handoff import pc
from tests.test_screen_share import capture  # noqa: F401


@pytest.fixture
def scenes(admission, monkeypatch):
    bridge, _, context, _ = admission

    class SceneWorker(chat_flow.AIWorker):
        screen_unavailable = pyqtSignal(str, str)

        def __init__(self, client, prompt, **options):
            super().__init__(client, prompt, **options)
            self.prompt = prompt
            self.frame = options.get("screen_frame")

        def finish_scene(self, summary):
            self.frame.visual_summary = summary
            self.response_metadata = ResponseDeliveryMetadata(visual_summary=self.frame.summary_note())
            self.frame.close()
            self.reply("합성 판독 완료")

    monkeypatch.setattr(chat_flow, "AIWorker", SceneWorker)
    setup_cameras(bridge)
    bridge.settings["visual_context_turns"] = 5
    bridge.llm_client.rollback_last_assistant_turn = Mock(return_value=True)
    bridge._capture_question_frame = Mock(side_effect=[
        ScreenFrame(b"first", lambda: True), ScreenFrame(b"second", lambda: True)
    ])
    return bridge, context


def desktop_action(bridge, kind, mode):
    if kind == "edit":
        raw = command(bridge, "user", text="합성 표본을 다시 분류합니다.", scene_mode=mode)
        return json.loads(bridge.edit_companion_message(raw))
    return json.loads(bridge.reroll_companion_message(command(bridge, "assistant", scene_mode=mode)))


@pytest.mark.parametrize("kind", ["edit", "reroll"])
@pytest.mark.parametrize("mode", ["reuse", "fresh"])
def test_pc_choice_updates_scene_and_followup_without_adding_a_turn(scenes, kind, mode):
    bridge, context = scenes
    assert pc(bridge, 70)["state"] == "accepted"
    original_time = bridge.worker.frame.captured_at
    bridge.worker.finish_scene("둥근 표본")
    original = state(bridge).messages
    assert bridge.can_retry_screen()
    assert desktop_action(bridge, kind, mode)["state"] == "accepted"
    expected = b"first" if mode == "reuse" else b"second"
    assert bridge.worker.frame.read() == expected
    if mode == "reuse":
        assert bridge.worker.frame.captured_at == original_time
    assert SCREEN_UNAVAILABLE_HINT not in bridge.worker.prompt and "둥근 표본" not in bridge.worker.prompt
    bridge.worker.finish_scene("각진 표본")
    assert [m.id for m in state(bridge).messages] == [m.id for m in original]
    assert "각진 표본" in bridge.chat_state.pc_messages[original[-1].id]["visual_summary"]
    assert desktop_action(bridge, "reroll", "reuse")["state"] == "accepted"
    assert bridge.worker.frame.read() == expected
    assert bridge._capture_question_frame.call_count == (2 if mode == "fresh" else 1)
    bridge.worker.finish_scene("최종 표본")
    assert bridge.submit_mobile_text(context, mobile_message(bridge)).state == "accepted"
    assert "최종 표본" in bridge.worker.prompt and "둥근 표본" not in bridge.worker.prompt
    assert bridge.worker.frame is None
    assert bridge.chat_state.retry_scene is None


def test_failed_recapture_preserves_original_text_scene_and_summary(scenes):
    bridge, _ = scenes
    pc(bridge, 70)
    bridge.worker.finish_scene("첫 표본")
    before = state(bridge).messages
    assert desktop_action(bridge, "edit", "fresh")["state"] == "accepted"
    assert bridge.worker.frame.read() == b"second"
    bridge.worker.error_occurred.emit("합성 오류")
    bridge.worker.running = False
    bridge.worker.finished.emit()
    assert [m.text for m in state(bridge).messages] == [m.text for m in before]
    assert "첫 표본" in bridge.chat_state.pc_messages[before[-1].id]["visual_summary"]
    assert desktop_action(bridge, "reroll", "reuse")["state"] == "accepted"
    assert bridge.worker.frame.read() == b"first"


def test_missing_fresh_frame_rejects_before_edit_or_rollback(scenes):
    bridge, _ = scenes
    pc(bridge, 70)
    bridge.worker.finish_scene("처음 위치")
    before = state(bridge).messages
    bridge._capture_question_frame = lambda: None
    assert desktop_action(bridge, "edit", "fresh")["state"] == "rejected"
    assert state(bridge).messages == before
    bridge.llm_client.rollback_last_assistant_turn.assert_not_called()
    assert bridge.can_retry_screen()


@pytest.mark.parametrize("revoke", ["stop", "reset", "shutdown"])
def test_pc_revocation_releases_cached_bytes_and_rejects_stale_choice(scenes, revoke):
    bridge, _ = scenes
    pc(bridge, 70)
    bridge.worker.finish_scene("회색 칸")
    cached = bridge.chat_state.retry_scene
    raw = command(bridge, "assistant", scene_mode="fresh")
    if revoke == "stop":
        bridge._screen_share = None
        bridge.stop_screen_share()
    elif revoke == "reset":
        bridge._reset_companion_conversation()
    else:
        bridge._companion_begin_shutdown()
    assert cached.read() is None
    assert not bridge.can_retry_screen()
    assert json.loads(bridge.reroll_companion_message(raw))["state"] == "rejected"
    bridge._capture_question_frame.assert_called_once()


def upload(store, number, data):
    scope = store.context
    digest = sha256(data).hexdigest()
    key = store.reserve(scope, sample_id(number), "camera", len(data), digest, generation=1)
    store.begin(scope, key, len(data))
    store.append(scope, key, data)
    store.finish(scope, key)
    return dict(upload_id=key, byte_length=len(data), sha256=digest, mime="image/jpeg")


def phone_question(bridge, context):
    enable_camera(bridge, context)
    store = UploadStore(bridge._mobile_camera.scope)
    store.configure_camera(store.context, 1, question=True, observe=False)
    store.camera_availability(store.context, 1, available=True, observe_allowed=False)
    question = message(bridge, context, "camera_question", request_id=sample_id(50), generation=1,
                       text="합성 회로도", frame=upload(store, 51, picture()))
    assert bridge.submit_mobile_camera_question(context, question, store).state == "accepted"
    bridge.worker.finish_scene("하늘색 선")
    return store


@pytest.mark.parametrize("kind", ["edit", "reroll"])
def test_camera_retry_binds_upload_and_reuse_to_phone_question(scenes, kind):
    bridge, context = scenes
    store = phone_question(bridge, context)
    assert not bridge.can_retry_screen()
    assert desktop_action(bridge, kind, "fresh")["state"] == "rejected"
    assert bridge._ensure_companion_chat_actions().snapshot()["retry_camera_generation"] == 1
    fresh = picture(size=(18, 14))
    request = action(bridge, context, kind, scene_mode="fresh", generation=1, frame=upload(store, 53, fresh))
    assert bridge.submit_extension(context, request, input_store=store).fields["state"] == "accepted"
    assert store.reserved_bytes == 0 and bridge.worker.frame.read() == fresh
    assert bridge.submit_extension(context, request, input_store=store).fields["state"] == "accepted"
    bridge.worker.finish_scene("주황색 선")
    same = action(bridge, context, kind, number=912, scene_mode="reuse", generation=1)
    assert bridge.submit_extension(context, same).fields["state"] == "accepted"
    assert bridge.worker.frame.read() == fresh
    bridge.worker.finish_scene("새 선")
    cached = bridge.chat_state.retry_scene
    enable_camera(bridge, context, generation=2, lens="front")
    assert cached.read() is None
    assert "retry_camera_generation" not in bridge._ensure_companion_chat_actions().snapshot()
    stale = action(bridge, context, kind, number=913, scene_mode="reuse", generation=1)
    assert bridge.submit_extension(context, stale).fields["state"] == "rejected"
    bridge._capture_question_frame.assert_not_called()


def test_phone_cannot_use_pc_scene_or_mix_modes(scenes):
    bridge, context = scenes
    enable_camera(bridge, context)
    pc(bridge, 70)
    bridge.worker.finish_scene("초록 띠")
    assert "retry_camera_generation" not in bridge._ensure_companion_chat_actions().snapshot()
    attempted = action(bridge, context, scene_mode="reuse", generation=1)
    assert bridge.submit_extension(context, attempted).fields["state"] == "rejected"
    assert desktop_action(bridge, "reroll", "unknown")["state"] == "rejected"
    bridge._capture_question_frame.assert_called_once()


def test_stopping_question_mode_revokes_copies_even_while_observation_continues(scenes, capture):
    bridge, _ = scenes
    del bridge._capture_question_frame
    share, hardware, _ = capture
    bridge._screen_share = share
    share.changed.connect(bridge._emit_screen_share_state)
    assert share.choose(None)
    share.set_modes(True, True)
    assert pc(bridge, 70)["state"] == "accepted"
    bridge.worker.finish_scene("정방형 표본")
    assert bridge.metaObject().indexOfSlot(b"can_retry_screen()") >= 0
    cached = bridge.chat_state.retry_scene
    assert desktop_action(bridge, "reroll", "reuse")["state"] == "accepted"
    assert hardware.reads == 1
    active = bridge.worker.frame
    assert active.read() == cached.read()
    share.set_modes(False, True)
    share.set_modes(True, True)
    assert cached.read() is None and active.read() is None
    bridge.worker.reply("지연된 합성 답변")
    assert bridge.chat_state.retry_scene is None
    assert not bridge.can_retry_screen()
    assert desktop_action(bridge, "edit", "fresh")["state"] == "rejected"
    assert hardware.reads == 1


def test_disconnected_phone_cannot_restore_a_pending_scene_on_late_reply(scenes):
    bridge, context = scenes
    store = phone_question(bridge, context)
    fresh = upload(store, 61, picture(size=(19, 11)))
    request = action(bridge, context, scene_mode="fresh", generation=1, frame=fresh)
    assert bridge.submit_extension(context, request, input_store=store).fields["state"] == "accepted"
    pending = bridge.worker.frame
    bridge._companion_connection_closed()
    assert pending.read() is None
    bridge.worker.reply("지연된 가상 응답")
    assert bridge.chat_state.retry_scene is None
    assert "retry_camera_generation" not in bridge._ensure_companion_chat_actions().snapshot()
    bridge._capture_question_frame.assert_not_called()

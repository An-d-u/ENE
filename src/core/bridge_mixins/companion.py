"""내부 AI 문맥과 분리된 현재 대화의 공개 경계를 관리한다."""

from dataclasses import replace
from hashlib import sha256
import json
from uuid import uuid4

from PyQt6.QtCore import QThread, pyqtSlot

from ...ai.chat_commands import (
    parse_diary_command,
    parse_note_command,
    parse_obs_command,
)
from ..companion.adapter import AdapterError, ConversationHead
from ..companion.protocol import (
    MAX_PUBLIC_TEXT_BYTES,
    MAX_TEXT_BYTES,
    ProtocolError,
    text_value,
    uuid_value,
)
from ..companion.requests import AdmissionResult, RequestRef
from ..companion.session import SyncCapture


class CompanionBridgeMixin:
    """Qt 스레드에서 요청 소유권과 공개 메시지 식별자를 유지한다."""

    def head(self):
        transcript = self.chat_state.public_transcript
        return ConversationHead(transcript.server_epoch, transcript.conversation_id)

    def bind_companion_adapter(self, adapter):
        self._companion_adapter = adapter
        self._ensure_companion_chat_actions()
        self._ensure_companion_thoughts()
        self._ensure_companion_chat_display()
        self._ensure_companion_chat_progress()
        self._ensure_companion_images()
        if not hasattr(self, "_companion_audio"):
            from ..companion.audio_bridge import CompanionAudioBridge

            self._companion_audio = CompanionAudioBridge(self)
        if hasattr(self, "character_catalog_requested"):
            self._ensure_companion_character()

    def _ensure_companion_images(self):
        if not hasattr(self, "_companion_images"):
            from ..companion.chat_images_bridge import CompanionChatImagesBridge

            self._companion_images = CompanionChatImagesBridge(self)
        return self._companion_images

    def _ensure_companion_chat_progress(self):
        if not hasattr(self, "_companion_chat_progress"):
            from ..companion.chat_progress_bridge import CompanionChatProgressBridge

            self._companion_chat_progress = CompanionChatProgressBridge(self)
        return self._companion_chat_progress

    def _ensure_companion_chat_display(self):
        if not hasattr(self, "_companion_chat_display"):
            from ..companion.chat_display_bridge import CompanionChatDisplayBridge

            self._companion_chat_display = CompanionChatDisplayBridge(self)
        return self._companion_chat_display

    def _ensure_companion_thoughts(self):
        if not hasattr(self, "_companion_thoughts"):
            from ..companion.thoughts_bridge import CompanionThoughtsBridge

            self._companion_thoughts = CompanionThoughtsBridge(self)
        return self._companion_thoughts

    def _ensure_companion_character(self):
        if not hasattr(self, "_companion_character"):
            from ..companion.character_bridge import CompanionCharacterBridge

            self._companion_character = CompanionCharacterBridge(self)
        return self._companion_character

    def _ensure_companion_chat_actions(self):
        if not hasattr(self, "_companion_chat_actions"):
            from ..companion.chat_actions_bridge import CompanionChatActionsBridge

            self._companion_chat_actions = CompanionChatActionsBridge(self)
        return self._companion_chat_actions

    def _companion_prepare_character(self, path, emotions, settings, parameters, *, reuse=False):
        return self._ensure_companion_character().select(path, emotions, settings, parameters, reuse=reuse)

    def _ensure_companion_head_pat(self):
        if not hasattr(self, "_companion_head_pat"):
            from ..companion.head_pat_bridge import CompanionHeadPatBridge

            self._companion_head_pat = CompanionHeadPatBridge(self)
        return self._companion_head_pat

    @pyqtSlot(str, result=str)
    def submit_head_pat_input(self, value):
        return self._ensure_companion_head_pat().pc(value)

    def _companion_settings_baseline(self):
        return self._ensure_companion_character().settings_baseline()

    def _companion_save_local_settings(self, values, baseline=None):
        return self._ensure_companion_character().save_local_settings(values, baseline)

    def _companion_confirmed_settings(self, values):
        from copy import deepcopy

        result = {**values, **self._companion_settings_baseline()["settings"]}
        if "live2d_parameter_overrides" in values:
            result["live2d_parameter_overrides"] = deepcopy(self.settings.get("live2d_parameter_overrides", {}))
        return result

    @pyqtSlot(str)
    def report_companion_character_catalog(self, value):
        character = getattr(self, "_companion_character", None)
        if character is None or not isinstance(value, str) or len(value) > 65536:
            return
        try:
            if len(value.encode("utf-8")) <= 65536:
                character.catalog(json.loads(value))
        except (ValueError, UnicodeError, RecursionError):
            pass

    @pyqtSlot()
    def request_companion_character_catalog(self):
        character = getattr(self, "_companion_character", None)
        if character is not None:
            character.request_catalog()

    def submit_extension(self, context, message, *, input_store=None):
        from ..companion.extension_protocol import CAPABILITIES, ExtensionContext, validate_extension

        self._companion_adapter.validate_admission(context)
        head = self.head()
        validate_extension(
            message,
            ExtensionContext(
                context.registration_generation,
                head.server_epoch,
                context.connection_generation,
                head.conversation_id,
            ),
            CAPABILITIES,
            direction="from_phone",
        )
        if message.type in {"chat_images_limits_request", "chat_images_request"}:
            from ..companion.protocol import decode_message, encode_message

            images = self._ensure_companion_images()
            value = images.limits(message.fields["query_id"]) if message.type == "chat_images_limits_request" else images.metadata(context.registration_generation, message.fields)
            return decode_message(encode_message({**value, "type": "chat_images_limits" if message.type == "chat_images_limits_request" else "chat_images_state",
                "protocol_version": 1, "registration_generation": context.registration_generation,
                "server_epoch": head.server_epoch, "connection_generation": context.connection_generation}))
        if message.type == "chat_progress_request":
            from ..companion.protocol import decode_message, encode_message

            return decode_message(encode_message({
                **self._ensure_companion_chat_progress().snapshot(),
                "type": "chat_progress_state", "protocol_version": 1,
                "registration_generation": context.registration_generation,
                "server_epoch": head.server_epoch, "connection_generation": context.connection_generation,
            }))
        if message.type == "chat_display_request":
            from ..companion.protocol import decode_message, encode_message

            return decode_message(encode_message({
                **self._ensure_companion_chat_display().snapshot(),
                "type": "chat_display_state", "protocol_version": 1,
                "registration_generation": context.registration_generation,
                "server_epoch": head.server_epoch, "connection_generation": context.connection_generation,
            }))
        if message.type == "thought_request":
            from ..companion.protocol import decode_message, encode_message

            return decode_message(encode_message({
                **self._ensure_companion_thoughts().response(message.fields),
                "type": "thought_response", "protocol_version": 1,
                "registration_generation": context.registration_generation,
                "server_epoch": head.server_epoch, "connection_generation": context.connection_generation,
            }))
        if message.type == "chat_action":
            fields = message.fields
            ref = RequestRef(context.registration_generation, fields["server_epoch"],
                             fields["conversation_id"], fields["request_id"], "mobile")
            return self._submit_companion_retry(fields, fields["kind"], request_ref=ref,
                                                admission_context=context, input_store=input_store).to_wire()
        if message.type == "chat_actions_request":
            from ..companion.protocol import decode_message, encode_message

            return decode_message(encode_message({
                **self._ensure_companion_chat_actions().snapshot(message.fields["query_id"]),
                "type": "chat_actions_state", "protocol_version": 1,
                "registration_generation": context.registration_generation,
                "server_epoch": head.server_epoch, "connection_generation": context.connection_generation,
            }))
        if message.type == "character_snapshot_request":
            character = getattr(self, "_companion_character", None)
            if character is not None:
                character.changed("requested")
            return None
        if message.type in {"character_settings_patch", "head_pat"}:
            from ..companion.protocol import decode_message, encode_message

            if message.type == "head_pat":
                answer = self._ensure_companion_head_pat().phone(context.connection_generation, message.to_dict())
                kind = "head_pat_state"
            else:
                answer = self._ensure_companion_character().save_remote_settings(context.connection_generation, message.to_dict())
                kind = "character_settings_result"
            return decode_message(encode_message({
                **answer, "type": kind, "protocol_version": 1,
                "registration_generation": context.registration_generation,
                "server_epoch": head.server_epoch, "connection_generation": context.connection_generation,
            }))
        return self._companion_audio.receive(context, message)

    def _companion_connection_closed(self):
        self._revoke_mobile_camera(disconnect=True)
        pat = getattr(self, "_companion_head_pat", None)
        if pat is not None:
            pat.disconnected()
        audio = getattr(self, "_companion_audio", None)
        if audio is not None:
            audio.disconnected()
        character = getattr(self, "_companion_character", None)
        if character is not None:
            character.disconnected()

    def _companion_tts_settings_changed(self):
        audio = getattr(self, "_companion_audio", None)
        if audio is not None:
            audio.settings_changed()

    def companion_audio_status(self):
        audio = getattr(self, "_companion_audio", None)
        if audio is None:
            from ..companion.audio_route import normalize_output_target
            return {"preference": normalize_output_target(getattr(self, "tts_output_target", "auto")),
                    "output": "none", "state": "idle", "reason": "phone_not_connected"}
        return audio.snapshot()

    def capture(self, registration_generation, pending=()):
        transcript = self.chat_state.public_transcript
        statuses = []
        for request_id in pending:
            ref = RequestRef(
                registration_generation,
                transcript.server_epoch,
                transcript.conversation_id,
                uuid_value(request_id),
                "mobile",
            )
            statuses.append(self._companion_request_status(ref).to_wire())
        return SyncCapture(transcript.capture(), tuple(statuses))

    def submit(self, context, message):
        return self.submit_mobile_text(context, message).to_wire()

    def submit_mobile_text(self, context, message):
        fields = message.fields
        ref = RequestRef(
            context.registration_generation,
            fields["server_epoch"],
            fields["conversation_id"],
            fields["request_id"],
            "mobile",
        )
        return self.submit_chat_request(
            fields["text"], request_ref=ref, context=context
        )

    def submit_mobile_images(self, context, message, uploads):
        from ..companion.chat_images_bridge import MobileImageAdmission
        from ..companion.extension_protocol import ExtensionContext, validate_extension

        fields = message.fields
        ref = RequestRef(context.registration_generation, fields["server_epoch"], fields["conversation_id"], fields["request_id"], "mobile")
        try:
            self._companion_adapter.validate_admission(context)
            head = self.head()
            scope = ExtensionContext(context.registration_generation, head.server_epoch, context.connection_generation, head.conversation_id)
            validate_extension(message, scope, {"chat_images_v1"}, direction="from_phone")
        except (AdapterError, ProtocolError) as error:
            return AdmissionResult(ref, "rejected", code=error.code)
        admission = MobileImageAdmission(uploads, scope, tuple(dict(item) for item in fields["images"]))
        return self.submit_chat_request(fields["text"].strip() or "첨부한 자료를 확인해 줘.", request_ref=ref,
            context=context, request_type="attachments", _mobile_images=admission)

    def submit_chat_request(
        self,
        message,
        *,
        request_ref=None,
        context=None,
        received_at=None,
        request_type="text",
        attachments=(),
        head_pat_count_before_message=None,
        _mobile_images=None,
        _voice_token=None,
        _mobile_camera_frame=None,
    ):
        """중복 확인과 기존 생활 기록 gate 진입을 같은 Qt 호출에서 수행한다."""
        if QThread.currentThread() != self.thread():
            raise RuntimeError("qt_thread_required")
        ref = request_ref or self._new_companion_request_ref()

        def reject(code):
            return AdmissionResult(ref, "rejected", code=code)

        if ref.source == "mobile":
            adapter = getattr(self, "_companion_adapter", None)
            if adapter is None or context is None:
                return reject("admission_blocked")
            try:
                adapter.validate_admission(context)
            except AdapterError as error:
                return reject(error.code)
            if ref.registration_generation != context.registration_generation:
                return reject("stale_registration")
        if not self._companion_request_is_current(ref):
            return reject("stale_session")
        try:
            uuid_value(ref.request_id)
            message = text_value(
                message,
                max_bytes=MAX_TEXT_BYTES
                if ref.source == "mobile"
                else MAX_PUBLIC_TEXT_BYTES,
                nonblank=True,
                limit_code="text_too_large",
            ).strip()
        except ProtocolError as error:
            return reject(error.code)
        if request_type not in {"text", "attachments"}:
            return reject("unsupported_command")
        from ..companion.chat_images_bridge import MobileImageAdmission
        from ..companion.input_uploads import InputError

        verified_images = isinstance(_mobile_images, MobileImageAdmission) and request_type == "attachments" and not attachments
        if ref.source == "mobile" and (
            ((request_type != "text" or attachments) and not verified_images)
            or any(
                parser(message)[0]
                for parser in (
                    parse_note_command,
                    parse_diary_command,
                    parse_obs_command,
                )
            )
        ):
            return reject("unsupported_command")
        body_hash = _mobile_images.fingerprint(message) if verified_images else sha256(
            json.dumps(
                [request_type, message, attachments],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        ledger = self.chat_state.request_ledger
        existing = ledger.lookup(ref.key)
        if existing is not None:
            return (
                reject("request_conflict")
                if existing.body_hash != body_hash
                else self._companion_request_status(ref)
            )
        self._invalidate_automatic_reply()
        if self.life_record_state.phase != "idle" or (
            self.worker and self.worker.isRunning()
        ):
            return reject("busy")
        if not self.llm_client:
            return reject("ai_unavailable")
        if verified_images and getattr(self.llm_client, "supports_image_input", None) is False:
            return reject("image_input_unsupported")
        ledger.reserve(ref.key, body_hash)
        screen_frame = None
        try:
            if verified_images:
                try:
                    attachments, image_sizes = _mobile_images.materialize()
                except InputError as error:
                    ledger.discard_reservation(ref.key)
                    return reject(error.code)
            if head_pat_count_before_message is None:
                getter = getattr(
                    getattr(self, "calendar_manager", None),
                    "get_pending_head_pat_count",
                    None,
                )
                head_pat_count_before_message = int(getter()) if callable(getter) else 0
            prepared = self._prepare_chat_request(
                received_at=received_at or self._capture_life_received_at(),
                request_type=request_type,
                message=message,
                attachments=attachments,
                head_pat_count_before_message=head_pat_count_before_message,
                request_ref=ref,
            )
            if verified_images:
                # 생활 기록 판정이 끝날 때까지 업로드에서 확인한 크기를 해당 요청에만 보관한다.
                prepared = replace(prepared, verified_image_sizes=image_sizes)
            elif ref.source == "pc" and request_type == "text" and not attachments:
                if _voice_token is None:
                    screen_frame = self._capture_question_frame()
                else:
                    screen_frame = self._screen_voice_frames[_voice_token]
                    self._screen_voice_frames[_voice_token] = None
            elif ref.source == "mobile" and request_type == "text" and _mobile_camera_frame is not None:
                screen_frame = _mobile_camera_frame()
            if screen_frame is not None:
                prepared = replace(prepared, screen_frame=screen_frame)
            if not self._dispatch_general_request(prepared):
                if screen_frame is not None:
                    screen_frame.close()
                ledger.discard_reservation(ref.key)
                return reject("busy")
        except Exception:
            if screen_frame is not None:
                screen_frame.close()
            state = self.life_record_state
            owned_operation = next(
                (
                    operation_id
                    for operation_id, owned in self.chat_state.operation_requests.items()
                    if owned.key == ref.key
                ),
                None,
            )
            running = any(
                callable(getattr(worker, "isRunning", None)) and worker.isRunning()
                for worker in (self.worker, state.worker)
            )
            if owned_operation is not None and not running:
                state.finish_operation(owned_operation)
                self._companion_finish_operation(owned_operation, code="request_failed")
                if state.phase == "idle":
                    self._reset_pending_ui_state()
            else:
                self._companion_finish_request(ref, succeeded=False)
        return self._companion_request_status(ref)

    def _companion_request_status(self, ref):
        record = self.chat_state.request_ledger.lookup(ref.key)
        if record is None:
            return AdmissionResult(ref, "unknown")
        return AdmissionResult(ref, record.state, record.message_id, record.code)

    def _emit_companion_request_status(self, ref):
        result = self._companion_request_status(ref)
        self.companion_admission_result.emit(result)
        self.chat_admission_result.emit(json.dumps(result.to_wire().to_dict()))
        self.companion_event.emit(result.to_wire())

    def _companion_begin_request(self, request, operation_id, phase):
        ref = request.request_ref
        if not self._companion_request_is_current(ref):
            return
        frame = request.screen_frame
        self.chat_state.replace_retry_scene(ref, frame.fork() if frame is not None else None)
        self.chat_state.operation_requests[operation_id] = replace(
            ref, operation_id=str(operation_id)
        )
        self._ensure_companion_chat_progress().begin(
            self.chat_state.operation_requests[operation_id],
            "preparing" if phase == "preparing" else "generating",
        )
        event = self.chat_state.public_transcript.set_processing(phase, ref.request_id)
        if event is not None:
            self.companion_event.emit(event)

    def _companion_finish_request(self, ref, *, succeeded, code=None):
        ledger = self.chat_state.request_ledger
        record = ledger.lookup(ref.key)
        if record is None or record.state not in {"reserved", "accepted"}:
            return
        ledger.finish(ref.key, succeeded=succeeded, code=code)
        self._emit_companion_request_status(ref)

    def _companion_finish_operation(self, operation_id, *, code=None):
        finish_retry = getattr(self, "_finish_companion_retry", None)
        if callable(finish_retry):
            finish_retry(operation_id)
        ref = self.chat_state.operation_requests.pop(operation_id, None)
        self._ensure_companion_chat_progress().finish(ref)
        if ref is None or not self._companion_request_is_current(ref):
            return
        succeeded = code is None and ref.key in self.chat_state.public_assistant_ids
        event = self.chat_state.public_transcript.set_processing("idle")
        if event is not None:
            self.companion_event.emit(event)
        self._companion_finish_request(ref, succeeded=succeeded, code=code)

    def _companion_begin_shutdown(self):
        self.chat_state.replace_retry_scene()
        self._revoke_mobile_camera(disconnect=True)
        self._discard_all_screen_voice()
        pat = getattr(self, "_companion_head_pat", None)
        if pat is not None:
            pat.close()
        audio = getattr(self, "_companion_audio", None)
        if audio is not None:
            audio.cancel("shutdown", release=False)
        for operation_id in tuple(self.chat_state.operation_requests):
            self._companion_finish_operation(operation_id, code="shutdown")

    def _new_companion_request_ref(self, source="pc") -> RequestRef:
        transcript = self.chat_state.public_transcript
        return RequestRef(
            registration_generation=0,
            server_epoch=transcript.server_epoch,
            conversation_id=transcript.conversation_id,
            request_id=str(uuid4()),
            source=source,
        )

    def _companion_request_is_current(self, request_ref) -> bool:
        transcript = self.chat_state.public_transcript
        return isinstance(request_ref, RequestRef) and (
            request_ref.server_epoch == transcript.server_epoch
            and request_ref.conversation_id == transcript.conversation_id
            and self.life_record_state.phase != "shutting_down"
        )

    def _bind_companion_worker(
        self, worker, operation_id, request_ref=None, *, file_result=False
    ):
        """완료 콜백이 이미 캡처한 worker에 불변 요청 사본을 귀속시킨다."""
        if request_ref is None and file_result:
            request_ref = self.chat_state.operation_requests.get(operation_id)
        request_ref = request_ref or self._new_companion_request_ref(
            "pc" if file_result else "automatic"
        )
        worker.companion_request_ref = replace(
            request_ref, operation_id=str(operation_id)
        )
        worker.companion_file_result = file_result
        self.chat_state.last_request_ref = worker.companion_request_ref
        self.chat_state.operation_requests[operation_id] = worker.companion_request_ref
        self._ensure_companion_chat_progress().begin(worker.companion_request_ref, "generating")
        event = self.chat_state.public_transcript.set_processing(
            "responding", request_ref.request_id
        )
        if event is not None:
            self.companion_event.emit(event)

    def _publish_companion_user(self, request):
        request_ref = request.request_ref
        if not self._companion_request_is_current(request_ref):
            return None
        state = self.chat_state
        if request_ref.key in state.public_user_ids:
            return state.public_user_ids[request_ref.key]
        event = state.public_transcript.append_user(
            request.message,
            request_id=request_ref.request_id,
            attachment_unsupported=bool(request.attachments),
        )
        state.public_user_ids[request_ref.key] = event.message.id
        self._emit_pc_message(event, attachments=request.attachment_copies())
        self.companion_event.emit(event)
        if state.request_ledger.lookup(request_ref.key) is not None:
            state.request_ledger.mark_accepted(request_ref.key, event.message.id)
            self._remember_observation_device(request_ref)
            self._emit_companion_request_status(request_ref)
        return event.message.id

    def _display_companion_response(
        self, text, emotion, thought, *, request_ref=None, file_result=False
    ):
        """명시적으로 공개한 답변만 기록하고 기존 PC 표시를 유지한다."""
        if request_ref is not None:
            if not self._companion_request_is_current(request_ref):
                return False
            publish_retry = getattr(self, "_publish_companion_retry_reply", None)
            if callable(publish_retry) and publish_retry(request_ref, text, emotion, thought):
                return True
            event = self.chat_state.public_transcript.publish_assistant(
                "PC 전용 파일 작업 결과입니다. PC에서 확인해 주세요."
                if file_result
                else text,
                request_id=request_ref.request_id,
            )
            if event is None:
                return False
            self.chat_state.public_assistant_ids[request_ref.key] = event.message.id
            self._emit_pc_message(event, text=text, emotion=emotion, thought=thought, local_only=file_result,
                                  visual_summary=self._visual_summary_for_request(request_ref))
            self.companion_event.emit(event)
        else:
            self.message_received.emit(text, emotion, thought)
        return True

    def _display_companion_file_result(self, text, emotion):
        request_ref = self.chat_state.operation_requests.get(self.life_record_state.operation_id)
        if self.life_record_state.phase != "normal_reply":
            request_ref = None
        self._display_companion_response(
            text,
            emotion,
            "",
            request_ref=request_ref or self._new_companion_request_ref(),
            file_result=True,
        )

    def _reset_companion_conversation(self):
        """명시적인 초기화만 공개 기록과 요청 식별자를 폐기한다."""
        self._invalidate_automatic_reply()
        self._discard_all_screen_voice()
        self._revoke_mobile_camera(disconnect=True)
        self._last_question_device = None
        self._sync_pc_observation_capture()
        audio = getattr(self, "_companion_audio", None)
        if audio is not None:
            audio.cancel("conversation_reset", release=False)
        state = self.chat_state
        state.replace_retry_scene()
        for retry in state.retry_operations.values():
            if retry.scene is not None:
                retry.scene.close()
        state.public_transcript.reset()
        self._ensure_companion_images().reset()
        self._ensure_companion_chat_progress().reset(state.public_transcript.conversation_id)
        state.request_ledger.reset()
        state.public_user_ids.clear()
        state.public_assistant_ids.clear()
        state.failed_assistant_ids.clear()
        state.operation_requests.clear()
        state.pc_messages.clear()
        state.last_request_ref = None
        state.retry_operations.clear()
        self.chat_display_event.emit(json.dumps({**self._pc_chat_head(), "op": "reset", "messages": []}))
        self.companion_event.emit({
            "type": "resync_required", "protocol_version": 1,
            "server_epoch": state.public_transcript.server_epoch,
            "conversation_id": state.public_transcript.conversation_id, "reason": "reset",
        })

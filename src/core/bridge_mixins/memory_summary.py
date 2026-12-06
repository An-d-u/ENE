"""
WebBridge의 대화 요약과 장기기억 저장 흐름을 담당한다.
"""
import json
import inspect
from datetime import datetime
import re
import uuid
from copy import deepcopy

from src.ai.profile_review import (
    ProfileProposal, StaleProfileReview, fact_fingerprint, make_proposals, review_proposal,
)
from ..settings import Settings

from PyQt6.QtCore import QThread, pyqtSignal, pyqtSlot


_SUMMARY_REVIEW_ORIGINS = frozenset({"manual", "auto", "clear", "quit"})
_SUMMARY_COMPLETION_ACTIONS = frozenset({"continue", "clear", "quit"})
_SUMMARY_REVIEW_OUTCOMES = frozenset(
    {"saved", "cancelled", "failed", "saved_unregistered"}
)


class SummaryReviewWorker(QThread):
    """수동 대화 요약 후보 생성을 UI 스레드 밖에서 실행한다."""

    prepared = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, bridge, messages):
        super().__init__()
        self.bridge = bridge
        self.messages = list(messages or [])
        self._cancellation_requested = False

    def requestInterruption(self) -> None:
        """스레드 시작 전 취소 요청도 잃지 않도록 함께 기록한다."""
        self._cancellation_requested = True
        super().requestInterruption()

    def _is_cancelled(self) -> bool:
        return self._cancellation_requested or self.isInterruptionRequested()

    def run(self):
        import asyncio

        loop = None
        try:
            if self._is_cancelled():
                return
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            builder = getattr(self.bridge, "_build_summary_review_state", None)
            if not callable(builder):
                builder = lambda messages: MemorySummaryBridgeMixin._build_summary_review_state(
                    self.bridge,
                    messages,
                )
            pending = loop.run_until_complete(builder(self.messages))
            if self._is_cancelled():
                return
            self.prepared.emit(pending)
        except BaseException:
            if self._is_cancelled():
                return
            self.failed.emit("summary_review_error")
        finally:
            asyncio.set_event_loop(None)
            if loop is not None:
                loop.close()


class MemorySummaryBridgeMixin:
    def _resolve_profile_review_payload(self, payload):
        """교체 대상과 수동 편집 여부는 서버의 원래 제안으로 다시 구성한다."""
        pending = getattr(self, "_pending_summary_review", None)
        if not isinstance(pending, dict):
            raise StaleProfileReview("검토 항목이 없습니다.")
        if payload.get("review_id") and payload["review_id"] != pending.get("review_id"):
            raise StaleProfileReview("이전 검토는 만료됐습니다.")
        if pending.get("locked_payload"):
            return deepcopy(pending["locked_payload"])
        facts = list(getattr(getattr(self, "user_profile", None), "facts", []) or [])
        proposals = pending.setdefault("profile_proposals", make_proposals(facts, pending.get("memory_meta", {}).get("profile_updates")))
        selections = payload.get("profile_selections")
        supplied = isinstance(selections, list) and payload.get("review_id") == pending.get("review_id")
        by_id = {row.get("proposal_id"): row for row in selections or [] if isinstance(row, dict)}
        selected_facts = set(payload.get("user_facts") or [])
        approved = []
        selection_state = {}
        for proposal in proposals:
            original = f"[{proposal.update.get('category')}] {proposal.update.get('content')}"
            row = by_id.get(proposal.proposal_id, {}) if supplied else {"selected": original in selected_facts}
            selection_state[proposal.proposal_id] = deepcopy(row)
            if row.get("selected") is not True:
                continue
            reviewed = review_proposal(proposal, edits=row.get("edits") if supplied else None,
                                       confirm_subject=supplied and row.get("confirm_subject") is True)
            approved.append(reviewed)
        if supplied:
            for row in selections:
                if not isinstance(row, dict) or row.get("proposal_id") or row.get("selected") is not True or row.get("manual_entry") is not True:
                    continue
                edits = row.get("edits") or {}
                if edits.get("category") not in {"basic", "preference", "goal", "habit"} or not str(edits.get("content") or "").strip():
                    continue
                manual = ProfileProposal(uuid.uuid4().hex, {"category": edits["category"], "content": "", "state": "active",
                                                          "subject": "", "replaces": "", "assertion": "current", "evidence": ""}, "", None, "")
                approved.append(review_proposal(manual, edits=edits))
        pending["approved_context"] = approved
        pending["selection_state"] = selection_state
        result = deepcopy(payload)
        meta = dict(pending.get("memory_meta") or {})
        meta.update({key: value for key, value in (payload.get("memory_meta") or {}).items()
                     if key in {"memory_type", "importance_reason", "confidence", "entity_names", "aliases", "trigger_terms"}})
        if proposals or "profile_updates" in meta:
            meta["profile_updates"] = [item.update for item in approved]
            result["user_facts"] = [f"[{item.update.get('category')}] {item.update.get('content')}" for item in approved]
        result["memory_meta"] = meta
        return result

    def _validate_profile_review(self):
        pending = self._pending_summary_review
        facts = list(getattr(getattr(self, "user_profile", None), "facts", []) or [])
        if any(item.decision(facts) == "refresh" for item in pending.get("approved_context", [])):
            raise StaleProfileReview("프로필이 바뀌었습니다. 변경된 행을 다시 확인해 주세요.")

    def _refresh_profile_review(self):
        """변경된 행만 선택을 해제하고 다른 행의 편집은 보존한다."""
        pending = self._pending_summary_review
        facts = list(getattr(getattr(self, "user_profile", None), "facts", []) or [])
        refreshed = []
        selections = pending.setdefault("selection_state", {})
        for proposal in pending.get("profile_proposals", []):
            target = next((fact for fact in facts if fact.id == proposal.target_id), None)
            fingerprint = fact_fingerprint(target) if target else ""
            if fingerprint != proposal.fingerprint:
                selections[proposal.proposal_id] = {"selected": False}
                proposal = ProfileProposal(proposal.proposal_id, proposal.update, proposal.target_id,
                                           deepcopy(target.to_dict()) if target else None, fingerprint, proposal.conflicting)
            refreshed.append(proposal)
        pending["profile_proposals"] = refreshed
        pending["review_id"] = uuid.uuid4().hex
        pending["review_notice"] = "저장 대상이 변경됐습니다. 변경된 행을 다시 확인해 주세요."
        MemorySummaryBridgeMixin._emit_summary_review(self)

    @staticmethod
    def _review_manager_fingerprint(manager):
        data = {}
        for name in ("facts", "topics", "basic_info", "preferences", "core_profile"):
            value = getattr(manager, name, None)
            if isinstance(value, list):
                value = [item.to_dict() if hasattr(item, "to_dict") else item for item in value]
            if value is not None:
                data[name] = value
        return fact_fingerprint(data)

    def _persist_review_stage(self, name, manager, apply):
        """메모리 적용과 디스크 저장 완료를 분리해 재시도 중 중복을 막는다."""
        pending = self._pending_summary_review
        checkpoint = pending.setdefault("checkpoints", {}).setdefault(name, {})
        if checkpoint.get("status") in {"persisted", "skipped"}:
            return
        if manager is None:
            checkpoint.update(status="skipped", reason="manager_absent")
            return
        current = MemorySummaryBridgeMixin._review_manager_fingerprint(manager)
        if checkpoint.get("applied") and checkpoint.get("fingerprint") != current:
            checkpoint["fingerprint"] = current
            raise StaleProfileReview("저장 재시도 전에 상태가 변경됐습니다. 현재 상태를 다시 확인해 주세요.")
        try:
            if not checkpoint.get("applied"):
                apply()
                checkpoint.update(applied=True, fingerprint=MemorySummaryBridgeMixin._review_manager_fingerprint(manager))
            save = getattr(manager, "save", None)
            if callable(save):
                parameters = inspect.signature(save).parameters
                result = save(strict=True) if "strict" in parameters else save()
                if result is False:
                    raise OSError(f"{name}_save_failed")
                checkpoint["status"] = "persisted"
            else:
                checkpoint.update(status="skipped", reason="storage_absent")
        except Exception:
            checkpoint["status"] = "failed"
            raise

    def _close_life_gate_for_summary(self, messages) -> None:
        """대화가 있는 요약·초기화 흐름은 process 단위 생활 기록 gate를 닫는다."""
        if not list(messages or []):
            return
        close_gate = getattr(self, "_close_life_gate", None)
        if callable(close_gate):
            close_gate()

    @staticmethod
    def _summary_review_metadata(value) -> tuple[str, str]:
        pending = value if isinstance(value, dict) else {}
        origin = str(pending.get("origin") or "manual")
        completion_action = str(pending.get("completion_action") or "continue")
        if origin not in _SUMMARY_REVIEW_ORIGINS:
            origin = "manual"
        if completion_action not in _SUMMARY_COMPLETION_ACTIONS:
            completion_action = "continue"
        return origin, completion_action

    def _emit_summary_review_finished(self, origin: str, outcome: str) -> None:
        if origin not in _SUMMARY_REVIEW_ORIGINS:
            origin = "manual"
        if outcome not in _SUMMARY_REVIEW_OUTCOMES:
            raise ValueError("invalid_summary_review_outcome")
        signal = getattr(self, "summary_review_finished", None)
        if signal is not None and hasattr(signal, "emit"):
            signal.emit(origin, outcome)
        MemorySummaryBridgeMixin._handle_summary_review_completion(
            self,
            origin,
            outcome,
        )

    def _handle_summary_review_completion(self, origin: str, outcome: str) -> None:
        """요약 출처별 후속 동작을 승인 결과가 확정된 뒤에만 수행한다."""
        if origin != "clear" or outcome == "failed":
            return
        if outcome not in {"saved", "cancelled", "saved_unregistered"}:
            return

        complete = getattr(self, "_complete_conversation_clear", None)
        if not callable(complete):
            complete = lambda: MemorySummaryBridgeMixin._complete_conversation_clear(self)
        complete()
        if outcome == "saved_unregistered":
            self.summary_notice.emit(
                "요약은 저장했지만 생활 기록 기준점으로 등록하지 못했어요.",
                "error",
            )

    def _persist_user_profile_facts(self, facts, memory_meta, saved_memory, original_messages, source_timestamp, *, reviewed=False):
        """자동·수동 요약의 사용자 프로필 변경에 같은 검증 규칙을 적용한다."""
        profile = getattr(self, "user_profile", None)
        if not profile:
            return
        apply_updates = getattr(profile, "apply_summary_facts", None)
        source = f"대화 요약 ({source_timestamp})"
        if callable(apply_updates):
            apply_updates(
                facts, memory_meta.get("profile_updates"),
                original_messages=original_messages, source=source,
                source_memory_id=str(getattr(saved_memory, "id", "") or ""),
                observed_at=source_timestamp,
                reviewed=reviewed,
            )
        else:
            for fact in facts:
                profile.add_fact(content=fact, category="fact", source=source)

    async def _persist_topic_state(self, hints, saved_memory, messages, source_timestamp, *, reviewed=False):
        """자동 변경은 사용자 근거를 요구하고, 수동 검토 내용도 시각을 검증한다."""
        from src.ai.profile_updates import is_current_update, parse_memory_time

        observed_time = parse_memory_time(source_timestamp)
        accepted = []
        for hint in MemorySummaryBridgeMixin._normalize_topic_hints(self, hints):
            if hint.get("assertion") in {"historical", "uncertain"}:
                continue
            if not reviewed and not is_current_update(hint, messages):
                continue
            effective_at = str(hint.get("effective_at") or source_timestamp)
            effective_time = parse_memory_time(effective_at)
            if effective_time is None or observed_time is None or effective_time > observed_time:
                continue
            accepted.append({**hint, "effective_at": effective_at})
        if accepted:
            await MemorySummaryBridgeMixin._persist_reviewed_topic_hints(
                self, accepted, saved_memory, {"original_messages": messages}, source_timestamp,
            )

    def _complete_summary_context(self, messages):
        """저장 버퍼를 비우되 최근 대화와 처리 중 들어온 새 메시지는 유지한다."""
        current = list(getattr(self, "conversation_buffer", []) or [])
        if current[:len(messages)] != list(messages):
            return
        recent = list(getattr(self, "_summarized_recent_context", []) or []) + list(messages)
        settings = getattr(self, "settings", None)
        config = getattr(settings, "config", settings) or {}
        turns = config.get("summary_recent_context_turns")
        if type(turns) is not int or turns < 1:
            turns = Settings.DEFAULT_CONFIG["summary_recent_context_turns"]
        start = max(0, len(recent) - turns * 2)
        # 경계가 답변에 걸리면 그 질문까지 함께 남긴다.
        while start > 0 and recent[start][0] != "user":
            start -= 1
        while start < len(recent) and recent[start][0] != "user":
            start += 1
        recent = recent[start:]
        self._summarized_recent_context = recent
        MemorySummaryBridgeMixin._drop_reviewed_messages_from_buffer(self, messages)
        client = getattr(self, "llm_client", None)
        clear = getattr(client, "clear_context", None)
        if callable(clear):
            clear()
        rebuild = getattr(client, "rebuild_context_from_conversation", None)
        if callable(rebuild):
            rebuild(recent + list(self.conversation_buffer))

    def _set_life_records_read_only_after_tracker_failure(self) -> None:
        """요약 기준점 등록 실패를 앱과 bridge의 공통 읽기 전용 상태에 반영한다."""
        reason = "session_tracker_degraded"
        setter = getattr(self, "_life_records_read_only_setter", None)
        if callable(setter):
            try:
                setter(reason)
                return
            except Exception as error:
                print(f"[Bridge] Life record read-only sync failed: {error}")

        state_getter = getattr(self, "_get_life_record_state", None)
        if callable(state_getter):
            try:
                state = state_getter()
                state.candidate = None
                state.life_records_writable = False
                state.read_only_reason = reason
            except Exception as error:
                print(f"[Bridge] Life record state update failed: {error}")

    def _register_approved_summary(self, saved_memory) -> bool:
        """저장된 요약 ID를 현재 세션에 등록하고 실패하면 생활 기록만 비활성화한다."""
        if not hasattr(self, "life_session_tracker"):
            # 앱 lifecycle 밖에서 mixin만 사용하는 기존 호출자는 등록 대상이 없다.
            return True

        tracker = getattr(self, "life_session_tracker", None)
        summary_id = str(getattr(saved_memory, "id", "") or "").strip()
        registered = None
        if tracker is not None and summary_id:
            try:
                registration = (getattr(self, "_pending_summary_review", None) or {}).get("checkpoints", {}).get("registration", {})
                supports_retry = "retry_failed" in inspect.signature(tracker.register_approved_summary).parameters
                kwargs = {"retry_failed": True} if supports_retry and registration.get("status") == "failed" else {}
                registered = tracker.register_approved_summary(summary_id, **kwargs)
            except Exception as error:
                print(f"[Bridge] Approved summary registration failed: {error}")

        if registered is not None:
            return True

        MemorySummaryBridgeMixin._set_life_records_read_only_after_tracker_failure(self)
        return False

    @staticmethod
    def _summary_bridge_is_shutting_down(bridge) -> bool:
        state = getattr(bridge, "life_record_state", None)
        return getattr(state, "phase", None) == "shutting_down"

    def _loaded_topic_memory_context_for_messages(self, messages) -> str:
        """이번 요약 범위에서 응답 생성 때 실제로 로드된 주제 기억만 모은다."""
        reviewed_count = len(list(messages or []))
        if reviewed_count <= 0:
            return ""

        entries = getattr(self, "_loaded_topic_memory_context_buffer", []) or []
        collected: list[str] = []
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                conversation_index = int(entry.get("conversation_index", -1))
            except Exception:
                conversation_index = -1
            if conversation_index < 0 or conversation_index >= reviewed_count:
                continue
            context = str(entry.get("context") or "").strip()
            if not context or context in seen:
                continue
            seen.add(context)
            collected.append(context)
        return "\n".join(collected)

    async def _summarize_conversation_with_loaded_topic_memory(self, messages):
        """지원되는 클라이언트에는 loaded topic memory 비교 컨텍스트를 함께 전달한다."""
        context_builder = getattr(self, "_loaded_topic_memory_context_for_messages", None)
        if not callable(context_builder):
            context_builder = lambda value: MemorySummaryBridgeMixin._loaded_topic_memory_context_for_messages(
                self,
                value,
            )
        loaded_context = context_builder(messages)
        summarize = getattr(self.llm_client, "summarize_conversation")
        if loaded_context:
            supports_loaded_context = False
            try:
                signature = inspect.signature(summarize)
                supports_loaded_context = (
                    "loaded_topic_memory_context" in signature.parameters
                    or any(
                        parameter.kind == inspect.Parameter.VAR_KEYWORD
                        for parameter in signature.parameters.values()
                    )
                )
            except (TypeError, ValueError):
                supports_loaded_context = False
            if supports_loaded_context:
                return await summarize(messages, loaded_topic_memory_context=loaded_context)
        return await summarize(messages)

    def _create_memory_conversation_id(self, messages) -> str:
        """현재 요약 대상 대화를 식별할 안정적인 ID를 만든다."""
        latest_timestamp = ""
        if messages:
            last_item = messages[-1]
            if len(last_item) >= 3 and last_item[2]:
                latest_timestamp = str(last_item[2]).strip()
        if not latest_timestamp:
            latest_timestamp = self._now_timestamp()
        compact = re.sub(r"[^0-9]", "", latest_timestamp)[:12] or datetime.now().strftime("%Y%m%d%H%M")
        return f"conv-{compact}-{uuid.uuid4().hex[:8]}"

    @pyqtSlot()
    def summarize_now(self):
        """UI에서 호출: 현재 대화를 즉시 요약해 메모리에 저장."""
        if self.worker and self.worker.isRunning():
            print("[Bridge] Manual summarize ignored: worker is still running")
            self.summary_notice.emit("응답 생성 중에는 요약할 수 없어요.", "error")
            return

        if not self.llm_client or not self.memory_manager:
            print("[Bridge] Manual summarize ignored: llm/memory not initialized")
            self.summary_notice.emit("요약 기능이 아직 준비되지 않았어요.", "error")
            return

        if not self.conversation_buffer:
            print("[Bridge] Manual summarize ignored: no conversation to summarize")
            self.summary_notice.emit("요약할 대화가 없어요.", "info")
            return

        MemorySummaryBridgeMixin._close_life_gate_for_summary(
            self,
            self.conversation_buffer,
        )
        starter = getattr(self, "_start_summary_review_worker", None)
        if not callable(starter):
            starter = lambda messages, **kwargs: MemorySummaryBridgeMixin._start_summary_review_worker(
                self,
                messages,
                **kwargs,
            )
        starter(
            self.conversation_buffer.copy(),
            success_notice="요약을 확인해 주세요.",
            origin="manual",
            completion_action="continue",
        )

    def start_quit_summary_review(self) -> None:
        """종료 전에 남은 대화를 quit 출처의 검토 흐름으로 보낸다."""
        messages = list(getattr(self, "conversation_buffer", []) or [])
        if (
            not messages
            or getattr(self, "memory_manager", None) is None
            or getattr(self, "llm_client", None) is None
        ):
            self.summary_notice.emit("종료 전 요약 기능이 준비되지 않았어요.", "error")
            MemorySummaryBridgeMixin._emit_summary_review_finished(
                self,
                "quit",
                "failed",
            )
            return

        current_worker = getattr(self, "_summary_review_worker", None)
        is_running = getattr(current_worker, "isRunning", None)
        review_busy = (
            getattr(self, "_summary_in_progress", False)
            or isinstance(getattr(self, "_pending_summary_review", None), dict)
            or (
                current_worker is not None
                and callable(is_running)
                and is_running()
            )
        )
        if review_busy:
            self.summary_notice.emit("진행 중인 요약 검토를 먼저 마쳐 주세요.", "info")
            MemorySummaryBridgeMixin._emit_summary_review_finished(
                self,
                "quit",
                "failed",
            )
            return

        MemorySummaryBridgeMixin._close_life_gate_for_summary(self, messages)
        starter = getattr(self, "_start_summary_review_worker", None)
        if not callable(starter):
            starter = lambda value, **kwargs: MemorySummaryBridgeMixin._start_summary_review_worker(
                self,
                value,
                **kwargs,
            )
        starter(
            messages,
            success_notice="종료 전에 요약을 확인해 주세요.",
            origin="quit",
            completion_action="quit",
        )

    def _start_summary_review_worker(
        self,
        messages,
        *,
        success_notice: str,
        origin: str = "manual",
        completion_action: str = "continue",
    ):
        """요약 후보 생성을 별도 스레드에서 시작한다."""
        if MemorySummaryBridgeMixin._summary_bridge_is_shutting_down(self):
            return None
        if getattr(self, "_summary_in_progress", False):
            self.summary_notice.emit("자동 요약이 끝난 뒤 다시 시도해 주세요.", "info")
            return
        current_worker = getattr(self, "_summary_review_worker", None)
        if current_worker is not None and current_worker.isRunning():
            print("[Bridge] Summary review ignored: worker is still running")
            self.summary_notice.emit("이미 요약을 만드는 중이에요.", "info")
            return current_worker

        MemorySummaryBridgeMixin._close_life_gate_for_summary(self, messages)
        origin, completion_action = MemorySummaryBridgeMixin._summary_review_metadata(
            {
                "origin": origin,
                "completion_action": completion_action,
            }
        )
        self._summary_review_request = {
            "origin": origin,
            "completion_action": completion_action,
            "messages": list(messages or []),
        }
        worker = SummaryReviewWorker(self, messages)
        self._summary_review_worker = worker
        self._summary_review_success_notice = success_notice
        prepared_handler = getattr(self, "_on_summary_review_prepared", None)
        if not callable(prepared_handler):
            prepared_handler = lambda pending, **kwargs: MemorySummaryBridgeMixin._on_summary_review_prepared(
                self,
                pending,
                **kwargs,
            )
        failed_handler = getattr(self, "_on_summary_review_failed", None)
        if not callable(failed_handler):
            failed_handler = lambda error, **kwargs: MemorySummaryBridgeMixin._on_summary_review_failed(
                self,
                error,
                **kwargs,
            )
        finished_handler = getattr(self, "_on_summary_review_worker_finished", None)
        if not callable(finished_handler):
            finished_handler = lambda value: MemorySummaryBridgeMixin._on_summary_review_worker_finished(self, value)

        worker.prepared.connect(
            lambda pending: prepared_handler(pending, worker=worker)
        )
        worker.failed.connect(
            lambda error: failed_handler(error, worker=worker)
        )
        worker.finished.connect(lambda: finished_handler(worker))
        worker.start()
        return worker

    def _on_summary_review_prepared(self, pending, *, worker=None):
        if (
            worker is not None
            and getattr(self, "_summary_review_worker", None) is not worker
        ):
            return
        if MemorySummaryBridgeMixin._summary_bridge_is_shutting_down(self):
            return
        request = getattr(self, "_summary_review_request", None)
        origin, completion_action = MemorySummaryBridgeMixin._summary_review_metadata(request)
        if not isinstance(pending, dict):
            self._summary_review_request = None
            self.summary_notice.emit("요약할 대화 상태가 변경되었어요.", "error")
            MemorySummaryBridgeMixin._emit_summary_review_finished(
                self,
                origin,
                "failed",
            )
            return

        messages = pending.get("messages", []) if isinstance(pending, dict) else []
        current = getattr(self, "conversation_buffer", None)
        if messages and current is not None and list(current)[:len(messages)] != messages:
            self._summary_review_request = None
            self.summary_notice.emit("요약할 대화 상태가 변경되었어요.", "error")
            MemorySummaryBridgeMixin._emit_summary_review_finished(
                self,
                origin,
                "failed",
            )
            return
        if isinstance(request, dict):
            requested_messages = list(request.get("messages") or [])
            if requested_messages and requested_messages != list(messages):
                self._summary_review_request = None
                self.summary_notice.emit("요약할 대화 상태가 변경되었어요.", "error")
                MemorySummaryBridgeMixin._emit_summary_review_finished(
                    self,
                    origin,
                    "failed",
                )
                return
        self._pending_summary_review = {
            **pending,
            "origin": origin,
            "completion_action": completion_action,
        }
        self._summary_review_request = None
        self._emit_summary_review()
        notice = getattr(self, "_summary_review_success_notice", "요약을 확인해 주세요.")
        self.summary_notice.emit(notice, "info")

    def _on_summary_review_failed(self, error: str, *, worker=None):
        if (
            worker is not None
            and getattr(self, "_summary_review_worker", None) is not worker
        ):
            return
        if MemorySummaryBridgeMixin._summary_bridge_is_shutting_down(self):
            return
        print("[Bridge] Manual summarize failed: summary_review_error")
        self.summary_notice.emit("요약 중 오류가 발생했어요.", "error")
        request = getattr(self, "_summary_review_request", None)
        origin, _completion_action = MemorySummaryBridgeMixin._summary_review_metadata(request)
        self._summary_review_request = None
        MemorySummaryBridgeMixin._emit_summary_review_finished(
            self,
            origin,
            "failed",
        )

    def _on_summary_review_worker_finished(self, worker):
        if MemorySummaryBridgeMixin._summary_bridge_is_shutting_down(self):
            return
        if getattr(self, "_summary_review_worker", None) is worker:
            self._summary_review_worker = None
            self._summary_review_success_notice = ""

    def _normalize_summary_result(self, summary_result):
        """LLM 요약 응답을 저장/검토에 쓰기 쉬운 형태로 정규화한다."""
        ene_facts = []
        topic_hints = []
        if isinstance(summary_result, tuple) and len(summary_result) == 5:
            summary, user_facts, ene_facts, memory_meta, topic_hints = summary_result
        elif isinstance(summary_result, tuple) and len(summary_result) == 4:
            summary, user_facts, ene_facts, memory_meta = summary_result
        elif isinstance(summary_result, tuple) and len(summary_result) == 3:
            summary, user_facts, memory_meta = summary_result
        elif isinstance(summary_result, tuple) and len(summary_result) == 2:
            summary, user_facts = summary_result
            memory_meta = {}
        else:
            raise ValueError("지원하지 않는 요약 응답 형식입니다.")

        if not isinstance(user_facts, list):
            user_facts = []
        if not isinstance(ene_facts, list):
            ene_facts = []
        if not isinstance(memory_meta, dict):
            memory_meta = {}

        topic_normalizer = getattr(self, "_normalize_topic_hints", None)
        if not callable(topic_normalizer):
            topic_normalizer = lambda hints: MemorySummaryBridgeMixin._normalize_topic_hints(self, hints)

        return (
            str(summary or "").strip(),
            user_facts,
            ene_facts,
            memory_meta,
            topic_normalizer(topic_hints),
        )

    def _normalize_topic_hints(self, topic_hints):
        """TOPIC_MEMORY 힌트를 UI payload에 넣을 수 있는 dict 목록으로 정규화한다."""
        normalized = []
        if not isinstance(topic_hints, list):
            return normalized

        allowed_keys = {
            "effective_at",
            "assertion",
            "evidence",
            "keyword",
            "subject",
            "type",
            "state",
            "text",
            "aliases",
            "retrieval_terms",
            "confidence",
        }
        list_keys = {"aliases", "retrieval_terms"}
        for hint in topic_hints:
            to_dict = getattr(hint, "to_dict", None)
            if callable(to_dict):
                raw = to_dict()
            elif isinstance(hint, dict):
                raw = hint
            else:
                continue
            if not isinstance(raw, dict):
                continue

            item = {}
            for key in allowed_keys:
                if key not in raw:
                    continue
                value = raw.get(key)
                if key in list_keys:
                    if isinstance(value, list):
                        item[key] = [str(part).strip() for part in value if str(part or "").strip()]
                    elif str(value or "").strip():
                        item[key] = [str(value).strip()]
                    else:
                        item[key] = []
                elif key == "confidence":
                    try:
                        item[key] = max(0.0, min(1.0, float(value)))
                    except (TypeError, ValueError):
                        item[key] = 0.5
                else:
                    item[key] = str(value or "").strip()
            if item:
                normalized.append(item)
        return normalized

    def _normalize_topic_hints_for_storage(self, topic_hints):
        """승인된 topic_hints 중 KnowledgeMapManager에 저장 가능한 항목만 남긴다."""
        try:
            from src.ai.knowledge_map_types import TopicMemoryHint
        except Exception as e:
            print(f"[Bridge] Topic hint type import failed: {e}")
            return []

        topic_normalizer = getattr(self, "_normalize_topic_hints", None)
        if not callable(topic_normalizer):
            topic_normalizer = lambda hints: MemorySummaryBridgeMixin._normalize_topic_hints(self, hints)

        normalized = topic_normalizer(topic_hints)
        storage_hints = []
        for item in normalized:
            if not isinstance(item, dict):
                continue
            try:
                hint = TopicMemoryHint.from_dict(item)
            except (TypeError, ValueError):
                continue
            if not hint.keyword or not hint.subject or not hint.type or not hint.state or not hint.text:
                continue
            storage_hints.append(hint.to_dict())
        return storage_hints

    def _reviewed_summary_source_memory_id(self, saved_memory, pending, source_timestamp):
        """지식 맵 단서가 어느 요약에서 왔는지 추적할 ID를 고른다."""
        memory_id = str(getattr(saved_memory, "id", "") or "").strip()
        if memory_id:
            return memory_id

        original_messages = list(pending.get("original_messages") or []) if isinstance(pending, dict) else []
        for message in original_messages:
            if not isinstance(message, dict):
                continue
            conversation_id = str(message.get("conversation_id") or "").strip()
            if conversation_id:
                return conversation_id
        return str(source_timestamp or "").strip()

    async def _persist_reviewed_topic_hints(self, topic_hints, saved_memory, pending, source_timestamp):
        """주제 적용과 실제 저장을 구분하고 저장 실패를 호출자에게 전달한다."""
        review = getattr(self, "_pending_summary_review", None)
        checkpoint = review.setdefault("checkpoints", {}).setdefault("topic", {}) if isinstance(review, dict) else {}
        storage_normalizer = getattr(self, "_normalize_topic_hints_for_storage", None)
        if not callable(storage_normalizer):
            storage_normalizer = lambda hints: MemorySummaryBridgeMixin._normalize_topic_hints_for_storage(self, hints)
        storage_hints = storage_normalizer(topic_hints)
        if not storage_hints:
            checkpoint.update(status="skipped", reason="no_accepted_hints")
            return

        knowledge_map_manager = getattr(self, "knowledge_map_manager", None)
        if knowledge_map_manager is None:
            checkpoint.update(status="skipped", reason="manager_absent")
            return

        source_builder = getattr(self, "_reviewed_summary_source_memory_id", None)
        if not callable(source_builder):
            source_builder = lambda memory, review, timestamp: MemorySummaryBridgeMixin._reviewed_summary_source_memory_id(
                self,
                memory,
                review,
                timestamp,
            )
        source_memory_id = source_builder(saved_memory, pending, source_timestamp)
        fingerprint = MemorySummaryBridgeMixin._review_manager_fingerprint(knowledge_map_manager)
        if checkpoint.get("applied") and checkpoint.get("fingerprint") != fingerprint:
            checkpoint["fingerprint"] = fingerprint
            raise StaleProfileReview("주제 상태가 바뀌었습니다. 현재 상태를 다시 확인해 주세요.")
        try:
            async_merge = getattr(knowledge_map_manager, "async_merge_hints", None)
            if checkpoint.get("applied"):
                pass
            elif callable(async_merge):
                merge_result = async_merge(storage_hints, source_memory_id=source_memory_id)
                if inspect.isawaitable(merge_result):
                    await merge_result
            else:
                merge_direct = getattr(knowledge_map_manager, "merge_hints_direct", None)
                if not callable(merge_direct):
                    merge_direct = getattr(knowledge_map_manager, "merge_hints", None)
                if not callable(merge_direct):
                    checkpoint.update(status="skipped", reason="merge_absent")
                    return
                merge_direct(storage_hints, source_memory_id=source_memory_id)

            checkpoint.update(applied=True, fingerprint=MemorySummaryBridgeMixin._review_manager_fingerprint(knowledge_map_manager))
            save = getattr(knowledge_map_manager, "save", None)
            if callable(save):
                if save() is False:
                    raise OSError("topic_save_failed")
                checkpoint["status"] = "persisted"
            else:
                checkpoint.update(status="skipped", reason="storage_absent")
        except Exception:
            checkpoint["status"] = "failed"
            raise

    def _build_summary_storage_payload(self, messages):
        """요약 저장에 필요한 원문 메시지와 출처 시각을 만든다."""
        source_timestamp = datetime.now().strftime('%Y-%m-%d %H:%M')
        if messages and len(messages[-1]) == 3 and messages[-1][2]:
            source_timestamp = str(messages[-1][2]).strip()
        conversation_id_builder = getattr(self, "_create_memory_conversation_id", None)
        if callable(conversation_id_builder):
            conversation_id = conversation_id_builder(messages)
        else:
            conversation_id = MemorySummaryBridgeMixin._create_memory_conversation_id(self, messages)

        original_messages = []
        for turn_index, item in enumerate(messages):
            role = str(item[0] if len(item) >= 1 else "unknown").strip() or "unknown"
            text = str(item[1] if len(item) >= 2 else "").strip()
            timestamp = (
                str(item[2]).strip()
                if len(item) >= 3 and item[2]
                else source_timestamp
            )
            original_messages.append(
                {
                    "role": role,
                    "text": text,
                    "timestamp": timestamp,
                    "conversation_id": conversation_id,
                    "turn_index": turn_index,
                }
            )

        return {
            "source_timestamp": source_timestamp,
            "original_messages": original_messages,
        }

    def _emit_summary_review(self):
        """현재 대기 중인 수동 요약 검토 payload를 UI로 보낸다."""
        from src.ai.profile_updates import iter_user_evidence

        pending = getattr(self, "_pending_summary_review", None)
        if not isinstance(pending, dict):
            return

        payload = {
            "review_id": pending.get("review_id", ""),
            "locked": pending.get("saved_memory") is not None,
            "review_notice": pending.get("review_notice", ""),
            "profile_proposals": [],
            "summary": str(pending.get("summary") or ""),
            "user_facts": list(pending.get("user_facts") or []),
            "ene_facts": list(pending.get("ene_facts") or []),
            "memory_meta": dict(pending.get("memory_meta") or {}),
            "topic_hints": list(pending.get("topic_hints") or []),
        }
        selections = pending.get("selection_state", {})
        for proposal in pending.get("profile_proposals", []):
            selection = selections.get(proposal.proposal_id, {})
            evidence = list(iter_user_evidence(proposal.update.get("evidence"), pending.get("original_messages")))
            payload["profile_proposals"].append({
                "proposal_id": proposal.proposal_id, "update": proposal.update,
                "fact_index": next((index for index, value in enumerate(payload["user_facts"])
                                    if value == f"[{proposal.update.get('category')}] {proposal.update.get('content')}"), -1),
                "existing": proposal.snapshot, "evidence": evidence,
                "subject_conflict": proposal.subject_conflict, "conflicting": proposal.conflicting,
                "selected": selection.get("selected", not proposal.conflicting),
                "edits": selection.get("edits", {}), "confirm_subject": selection.get("confirm_subject", False),
            })
        signal = getattr(self, "summary_review_ready", None)
        if signal is not None:
            signal.emit(json.dumps(payload, ensure_ascii=False))

    def _drop_reviewed_messages_from_buffer(self, reviewed_messages):
        """검토 대상으로 저장한 메시지만 버퍼에서 제거하고 이후 새 대화는 보존한다."""
        reviewed = list(reviewed_messages or [])
        if not reviewed:
            return

        current = list(getattr(self, "conversation_buffer", []) or [])
        reviewed_count = len(reviewed)
        if current[:reviewed_count] != reviewed:
            print("[Bridge] 요약 검토 중 대화 버퍼가 달라져 현재 버퍼를 유지합니다.")
            return

        self.conversation_buffer = current[reviewed_count:]
        loaded_topic_entries = getattr(self, "_loaded_topic_memory_context_buffer", None)
        if isinstance(loaded_topic_entries, list):
            kept_topic_entries = []
            for entry in loaded_topic_entries:
                if not isinstance(entry, dict):
                    continue
                try:
                    conversation_index = int(entry.get("conversation_index", -1))
                except Exception:
                    conversation_index = -1
                if conversation_index >= reviewed_count:
                    updated = dict(entry)
                    updated["conversation_index"] = conversation_index - reviewed_count
                    kept_topic_entries.append(updated)
            self._loaded_topic_memory_context_buffer = kept_topic_entries
        thought_entries = getattr(self, "_ene_thought_context_buffer", None)
        if not isinstance(thought_entries, list):
            return
        if not self.conversation_buffer:
            self._ene_thought_context_buffer = []
            return

        kept = []
        for entry in thought_entries:
            if not isinstance(entry, dict):
                continue
            try:
                conversation_index = int(entry.get("conversation_index", -1))
            except Exception:
                conversation_index = -1
            if conversation_index >= reviewed_count:
                updated = dict(entry)
                updated["conversation_index"] = conversation_index - reviewed_count
                kept.append(updated)
        self._ene_thought_context_buffer = kept

    async def _build_summary_review_state(self, messages):
        """요약 후보 생성 결과를 검토 대기 상태 딕셔너리로 만든다."""
        profile_snapshot = deepcopy(list(getattr(getattr(self, "user_profile", None), "facts", []) or []))
        summarizer = getattr(self, "_summarize_conversation_with_loaded_topic_memory", None)
        if not callable(summarizer):
            summarizer = lambda value: MemorySummaryBridgeMixin._summarize_conversation_with_loaded_topic_memory(
                self,
                value,
            )
        summary_result = await summarizer(messages)
        summary, user_facts, ene_facts, memory_meta, topic_hints = self._normalize_summary_result(summary_result)
        storage_builder = getattr(self, "_build_summary_storage_payload", None)
        if not callable(storage_builder):
            storage_builder = lambda value: MemorySummaryBridgeMixin._build_summary_storage_payload(self, value)
        storage_payload = storage_builder(messages)
        return {
            "review_id": uuid.uuid4().hex,
            "profile_proposals": make_proposals(profile_snapshot, memory_meta.get("profile_updates"), legacy_facts=user_facts),
            "messages": messages,
            "original_messages": storage_payload["original_messages"],
            "source_timestamp": storage_payload["source_timestamp"],
            "summary": summary,
            "user_facts": user_facts,
            "ene_facts": ene_facts,
            "memory_meta": memory_meta,
            "topic_hints": topic_hints,
        }

    async def _prepare_summary_review(self):
        """수동 요약 결과를 저장 전 검토 상태로 준비한다."""
        if not self.conversation_buffer or not self.memory_manager or not self.llm_client:
            return

        messages = self.conversation_buffer.copy()
        builder = getattr(self, "_build_summary_review_state", None)
        if not callable(builder):
            builder = lambda value: MemorySummaryBridgeMixin._build_summary_review_state(self, value)
        self._pending_summary_review = await builder(messages)
        self._emit_summary_review()

    async def _persist_reviewed_summary(self, summary, user_facts, ene_facts, memory_meta, topic_hints=None):
        """검토가 끝난 요약과 승인된 정보만 저장하고 저장된 memory를 반환한다."""
        pending = getattr(self, "_pending_summary_review", None)
        if not isinstance(pending, dict):
            raise ValueError("저장할 요약 검토 항목이 없습니다.")

        if not isinstance(memory_meta, dict):
            memory_meta = {}
        if not isinstance(user_facts, list):
            user_facts = []
        if not isinstance(ene_facts, list):
            ene_facts = []

        source_timestamp = str(pending.get("source_timestamp") or datetime.now().strftime('%Y-%m-%d %H:%M'))
        original_messages = list(pending.get("original_messages") or [])
        reviewed_messages = list(pending.get("messages") or [])
        if reviewed_messages and list(self.conversation_buffer)[:len(reviewed_messages)] != reviewed_messages:
            raise ValueError("검토 대상 대화가 변경되었습니다. 요약을 다시 생성해 주세요.")

        if "approved_context" not in pending:
            resolved = MemorySummaryBridgeMixin._resolve_profile_review_payload(self, {
                "summary": summary, "user_facts": user_facts, "ene_facts": ene_facts,
                "memory_meta": memory_meta, "topic_hints": topic_hints or [],
            })
            user_facts, memory_meta = resolved["user_facts"], resolved["memory_meta"]
        checkpoints = pending.setdefault("checkpoints", {})
        saved_memory = pending.get("saved_memory")
        if saved_memory is None:
            MemorySummaryBridgeMixin._validate_profile_review(self)
            options = dict(
            summary=str(summary or "").strip(),
            original_messages=original_messages,
            is_important=False,
            source="chat",
            memory_type=str(memory_meta.get("memory_type") or "general"),
            importance_reason=str(memory_meta.get("importance_reason")).strip() if memory_meta.get("importance_reason") else None,
            confidence=memory_meta.get("confidence"),
            entity_names=memory_meta.get("entity_names") or [],
            aliases=memory_meta.get("aliases") or [],
            trigger_terms=memory_meta.get("trigger_terms") or [],
            )
            parameters = inspect.signature(self.memory_manager.add_summary).parameters
            if "before_commit" in parameters or any(item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values()):
                options["before_commit"] = lambda: MemorySummaryBridgeMixin._validate_profile_review(self)
            saved_memory = await self.memory_manager.add_summary(**options)
            pending["saved_memory"] = saved_memory
            checkpoints["summary"] = {"status": "persisted", "memory_id": str(getattr(saved_memory, "id", ""))}
            pending["locked_payload"] = deepcopy({
                "summary": summary, "user_facts": user_facts, "ene_facts": ene_facts,
                "memory_meta": memory_meta, "topic_hints": topic_hints or [],
            })
        else:
            locked = pending["locked_payload"]
            user_facts, ene_facts, memory_meta, topic_hints = (
                locked["user_facts"], locked["ene_facts"], locked["memory_meta"], locked["topic_hints"]
            )

        profile = getattr(self, "user_profile", None)
        def apply_profile():
            if callable(getattr(profile, "apply_summary_facts", None)):
                options = dict(original_messages=original_messages, source=f"대화 요약 ({source_timestamp})",
                               source_memory_id=str(getattr(saved_memory, "id", "")), observed_at=source_timestamp, reviewed=True)
                parameters = inspect.signature(profile.apply_summary_facts).parameters
                if "review_context" in parameters:
                    options.update(review_context=pending.get("approved_context"), persist=False)
                profile.apply_summary_facts(user_facts, memory_meta.get("profile_updates"), **options)
            elif profile:
                for fact in user_facts:
                    profile.add_fact(content=fact, category="fact", source=f"대화 요약 ({source_timestamp})")
        MemorySummaryBridgeMixin._persist_review_stage(self, "profile", profile, apply_profile)

        ene = getattr(self, "ene_profile", None)
        def apply_ene():
            for fact in ene_facts if ene else []:
                options = dict(
                    content=fact,
                    category="fact",
                    source=f"대화 요약 ({source_timestamp})",
                    origin="auto",
                    auto_update=True,
                )
                if "persist" in inspect.signature(ene.add_fact).parameters:
                    options["persist"] = False
                ene.add_fact(**options)
        MemorySummaryBridgeMixin._persist_review_stage(self, "ene", ene, apply_ene)

        topic_checkpoint = checkpoints.setdefault("topic", {})
        if topic_checkpoint.get("status") not in {"persisted", "skipped"}:
            await MemorySummaryBridgeMixin._persist_topic_state(
                self, topic_hints, saved_memory, original_messages, source_timestamp, reviewed=True,
            )
            if not topic_checkpoint:
                topic_checkpoint.update(status="skipped", reason="no_accepted_hints")
        return saved_memory

    @pyqtSlot(str)
    def approve_summary_review(self, payload_json: str):
        """JS에서 호출: 사용자가 검토한 요약을 저장한다."""
        import asyncio
        loop = None
        pending = getattr(self, "_pending_summary_review", None)
        origin, _completion_action = MemorySummaryBridgeMixin._summary_review_metadata(
            pending
        )
        reviewed_messages = (
            list(pending.get("messages") or [])
            if isinstance(pending, dict)
            else []
        )
        try:
            payload = json.loads(str(payload_json or "{}"))
            if not isinstance(payload, dict):
                payload = {}
            payload = MemorySummaryBridgeMixin._resolve_profile_review_payload(self, payload)

            summary = str(payload.get("summary") or "").strip()
            if not summary:
                self.summary_notice.emit("요약 내용이 비어 있어 저장하지 않았어요.", "error")
                return

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            saved_memory = loop.run_until_complete(
                self._persist_reviewed_summary(
                    summary,
                    payload.get("user_facts") or [],
                    payload.get("ene_facts") or [],
                    payload.get("memory_meta") or {},
                    payload.get("topic_hints") or [],
                )
            )
            register = getattr(self, "_register_approved_summary", None)
            if not callable(register):
                register = lambda memory: MemorySummaryBridgeMixin._register_approved_summary(
                    self,
                    memory,
                )
            registration = pending.setdefault("checkpoints", {}).setdefault("registration", {})
            tracker = getattr(self, "life_session_tracker", None)
            def unavailable():
                return hasattr(self, "life_session_tracker") and (
                    tracker is None or (
                        getattr(tracker, "life_records_writable", None) is False
                        and getattr(tracker, "_retryable_summary_id", None) != saved_memory.id
                    )
                )
            tracker_registered = registration.get("status") == "persisted"
            if not tracker_registered and not unavailable():
                tracker_registered = register(saved_memory)
            if tracker_registered:
                registration["status"] = "persisted"
            elif unavailable():
                registration.update(status="skipped", reason="tracker_absent_or_unavailable")
            else:
                registration["status"] = "failed"
                raise OSError("summary_registration_failed")

            complete = getattr(self, "_complete_summary_context", None)
            if not callable(complete):
                complete = lambda messages: MemorySummaryBridgeMixin._complete_summary_context(
                    self,
                    messages,
                )
            complete(reviewed_messages)
            self._pending_summary_review = None
            MemorySummaryBridgeMixin._reset_auto_summary_watermark(
                self,
                from_current_buffer=False,
            )
            if tracker_registered:
                self.summary_notice.emit("대화 요약을 저장했어요.", "success")
                saved_signal = getattr(self, "summary_review_saved", None)
                if saved_signal is not None:
                    saved_signal.emit()
                outcome = "saved"
            else:
                if origin in {"manual", "auto"}:
                    self.summary_notice.emit(
                        "요약은 저장했지만 생활 기록 기준점으로 등록하지 못했어요.",
                        "error",
                    )
                outcome = "saved_unregistered"
            MemorySummaryBridgeMixin._emit_summary_review_finished(self, origin, outcome)
        except StaleProfileReview:
            if isinstance(pending, dict):
                MemorySummaryBridgeMixin._refresh_profile_review(self)
            self.summary_notice.emit("프로필이 변경돼 다시 확인해야 해요. 변경되지 않은 행의 선택은 유지했어요.", "info")
        except Exception as e:
            print(f"[Bridge] Summary review approve failed: {e}")
            import traceback
            traceback.print_exc()
            self.summary_notice.emit("요약 저장 중 오류가 발생했어요.", "error")
            if isinstance(pending, dict) and pending.get("saved_memory"):
                pending["review_notice"] = "일부 항목은 이미 저장됐습니다. 잠긴 항목은 유지하고 실패한 저장만 재시도합니다."
                MemorySummaryBridgeMixin._emit_summary_review(self)
            MemorySummaryBridgeMixin._emit_summary_review_finished(
                self,
                origin,
                "failed",
            )
        finally:
            if loop is not None:
                loop.close()

    @pyqtSlot()
    def regenerate_summary_review(self):
        """JS에서 호출: 같은 원문으로 요약 후보를 다시 생성한다."""
        try:
            pending = getattr(self, "_pending_summary_review", None)
            if not isinstance(pending, dict):
                self.summary_notice.emit("다시 만들 요약이 없어요.", "error")
                return
            if pending.get("saved_memory"):
                self.summary_notice.emit("이미 저장된 요약이 있어 남은 저장을 재시도해야 해요.", "info")
                return

            messages = list(pending.get("messages") or [])
            if not messages:
                self.summary_notice.emit("요약 원문이 없어 다시 만들 수 없어요.", "error")
                return

            starter = getattr(self, "_start_summary_review_worker", None)
            if not callable(starter):
                starter = lambda value, **kwargs: MemorySummaryBridgeMixin._start_summary_review_worker(
                    self,
                    value,
                    **kwargs,
                )
            origin, completion_action = MemorySummaryBridgeMixin._summary_review_metadata(
                pending
            )
            starter(
                messages,
                success_notice="요약을 다시 만들었어요.",
                origin=origin,
                completion_action=completion_action,
            )
        except Exception as e:
            print(f"[Bridge] Summary review regenerate failed: {e}")
            import traceback
            traceback.print_exc()
            self.summary_notice.emit("요약 재생성 중 오류가 발생했어요.", "error")

    @pyqtSlot()
    def cancel_summary_review(self):
        """JS에서 호출: 수동 요약 검토를 취소한다."""
        pending = getattr(self, "_pending_summary_review", None)
        origin, _completion_action = MemorySummaryBridgeMixin._summary_review_metadata(
            pending
        )
        threshold = MemorySummaryBridgeMixin._normalized_summary_threshold(self)
        current_count = len(list(getattr(self, "conversation_buffer", []) or []))
        watermark = int(getattr(self, "next_auto_summary_count", threshold) or 0)
        if origin == "auto" or (
            origin == "manual" and threshold > 0 and current_count >= watermark
        ):
            MemorySummaryBridgeMixin._reset_auto_summary_watermark(
                self,
                from_current_buffer=True,
            )
        self._pending_summary_review = None
        partial = isinstance(pending, dict) and pending.get("saved_memory") is not None
        if partial:
            MemorySummaryBridgeMixin._complete_summary_context(self, list(pending.get("messages") or []))
        self.summary_notice.emit("남은 저장을 취소했어요. 이미 저장된 항목은 유지돼요." if partial else "요약 저장을 취소했어요.", "info")
        MemorySummaryBridgeMixin._emit_summary_review_finished(
            self,
            origin,
            "cancelled",
        )

    @staticmethod
    def _normalized_summary_threshold(bridge) -> int:
        try:
            return max(0, int(getattr(bridge, "summarize_threshold", 10) or 0))
        except (TypeError, ValueError, OverflowError):
            return 10

    def _reset_auto_summary_watermark(
        self,
        *,
        from_current_buffer: bool,
    ) -> int:
        threshold = MemorySummaryBridgeMixin._normalized_summary_threshold(self)
        if threshold == 0:
            watermark = 0
        elif from_current_buffer:
            watermark = len(list(getattr(self, "conversation_buffer", []) or [])) + threshold
        else:
            watermark = threshold
        self.next_auto_summary_count = watermark
        return watermark

    def set_summarize_threshold(self, value: int) -> None:
        try:
            threshold = max(0, int(value))
        except (TypeError, ValueError, OverflowError):
            threshold = 10
        self.summarize_threshold = threshold
        MemorySummaryBridgeMixin._reset_auto_summary_watermark(
            self,
            from_current_buffer=True,
        )

    def _check_auto_summarize(self):
        """자동 요약 확인"""
        if not self.memory_manager:
            return

        if isinstance(getattr(self, "_pending_summary_review", None), dict):
            print("[Bridge] 수동 요약 검토 중이라 자동 요약을 미룹니다.")
            return

        threshold = MemorySummaryBridgeMixin._normalized_summary_threshold(self)
        if threshold == 0:
            return

        current_worker = getattr(self, "_summary_review_worker", None)
        is_running = getattr(current_worker, "isRunning", None)
        if getattr(self, "_summary_in_progress", False) or (
            current_worker is not None and callable(is_running) and is_running()
        ):
            return

        watermark = int(getattr(self, "next_auto_summary_count", threshold) or 0)
        if watermark <= 0:
            watermark = threshold
            self.next_auto_summary_count = watermark
        if len(self.conversation_buffer) < watermark:
            return

        print(f"[Bridge] 대화 {len(self.conversation_buffer)}개 - 자동 요약 검토 트리거")
        MemorySummaryBridgeMixin._close_life_gate_for_summary(
            self,
            self.conversation_buffer,
        )
        starter = getattr(self, "_start_summary_review_worker", None)
        if not callable(starter):
            starter = lambda messages, **kwargs: MemorySummaryBridgeMixin._start_summary_review_worker(
                self,
                messages,
                **kwargs,
            )
        starter(
            self.conversation_buffer.copy(),
            success_notice="자동 요약을 확인해 주세요.",
            origin="auto",
            completion_action="continue",
        )
    
    async def _auto_summarize(self):
        """호환 호출에서도 자동 요약을 저장하지 않고 검토 상태만 준비한다."""
        if not self.conversation_buffer or not self.memory_manager or not self.llm_client:
            return
        if (
            getattr(self, "_summary_in_progress", False)
            or getattr(self, "_summary_review_worker", None) is not None
            or isinstance(getattr(self, "_pending_summary_review", None), dict)
        ):
            return
        self._summary_in_progress = True
        MemorySummaryBridgeMixin._close_life_gate_for_summary(
            self,
            self.conversation_buffer,
        )
        
        try:
            print(f"[Bridge] 대화 요약 시작 ({len(self.conversation_buffer)}개 메시지)")
            
            messages = self.conversation_buffer.copy()
            builder = getattr(self, "_build_summary_review_state", None)
            if not callable(builder):
                builder = lambda value: MemorySummaryBridgeMixin._build_summary_review_state(
                    self,
                    value,
                )
            self._summary_review_request = {
                "origin": "auto",
                "completion_action": "continue",
                "messages": list(messages),
            }
            pending = await builder(messages)
            MemorySummaryBridgeMixin._on_summary_review_prepared(self, pending)
        except Exception as e:
            print(f"[Bridge] 자동 요약 실패: {e}")
            import traceback
            traceback.print_exc()
            MemorySummaryBridgeMixin._on_summary_review_failed(
                self,
                "summary_review_error",
            )
        finally:
            self._summary_in_progress = False

    def _complete_conversation_clear(self) -> None:
        """검토 결과가 확정된 뒤 대화 관련 상태를 실제로 초기화한다."""
        reset_public = getattr(self, "_reset_companion_conversation", None)
        if callable(reset_public):
            reset_public()

        self.conversation_buffer = []
        self._summarized_recent_context = []
        self._pending_summary_review = None
        self._ene_thought_context_buffer = []
        self._loaded_topic_memory_context_buffer = []
        self._last_request_payload = None
        self._last_assistant_response = None
        self._is_rerolling = False
        self._get_attachment_session().clear()
        self._sync_attachment_session_aliases()
        life_state = getattr(self, "life_record_state", None)
        if life_state is not None:
            life_state.last_chat_activity_at = None
        self.last_user_message_at = None
        self.user_message_count = 0
        self.away_already_triggered_since_last_user_msg = False
        self.away_trigger_count_since_last_user_msg = 0
        self.last_away_trigger_at = None
        cancel_away = getattr(self, "_cancel_away_pipeline", None)
        if callable(cancel_away):
            cancel_away()

        if self.llm_client:
            self.llm_client.clear_context()
            print("[Bridge] Conversation cleared")
        MemorySummaryBridgeMixin._reset_auto_summary_watermark(
            self,
            from_current_buffer=False,
        )

    def clear_conversation(self):
        """대화를 바로 지우거나, 남은 대화의 요약 검토를 먼저 시작한다."""
        messages = list(getattr(self, "conversation_buffer", []) or [])
        MemorySummaryBridgeMixin._close_life_gate_for_summary(self, messages)
        reviewable = (
            len(messages) >= 2
            and getattr(self, "memory_manager", None) is not None
            and getattr(self, "llm_client", None) is not None
        )
        if not reviewable:
            complete = getattr(self, "_complete_conversation_clear", None)
            if not callable(complete):
                complete = lambda: MemorySummaryBridgeMixin._complete_conversation_clear(self)
            complete()
            return

        if isinstance(getattr(self, "_pending_summary_review", None), dict):
            self.summary_notice.emit("진행 중인 요약 검토를 먼저 마쳐 주세요.", "info")
            return

        print(f"[Bridge] 대화 초기화 전 남은 {len(messages)}개 메시지 요약 검토")
        starter = getattr(self, "_start_summary_review_worker", None)
        if not callable(starter):
            starter = lambda value, **kwargs: MemorySummaryBridgeMixin._start_summary_review_worker(
                self,
                value,
                **kwargs,
            )
        starter(
            messages,
            success_notice="초기화 전에 요약을 확인해 주세요.",
            origin="clear",
            completion_action="clear",
        )

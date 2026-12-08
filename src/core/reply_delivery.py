"""TTS 보류 응답의 표시와 완료를 한 번씩만 허용한다."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .companion.requests import RequestRef


@dataclass(frozen=True, eq=False)
class ReplyCompletion:
    """같은 요청 정보라도 등록 시점이 다르면 별개의 완료 권한이다."""

    promise_id: str = ""
    proactive_id: str = ""
    normal_operation_id: int | None = None
    request_ref: RequestRef | None = None
    companion_file_result: bool = False


@dataclass(frozen=True, repr=False)
class PendingReply:
    text: str
    emotion: str
    thought: str
    gesture: str
    token_usage_payload: str
    completion: ReplyCompletion


class PendingReplyDelivery:
    """자막을 꺼내면 본문은 놓고, 모바일 재생이 끝날 때까지 완료 정보만 유지할 수 있다.

    Qt 콜백은 등록할 때 받은 완료 객체로 완료나 취소를 요청한다. 신호 처리 중
    다음 응답이 등록되더라도 이전 콜백이 그 응답을 소비하지 않게 한다.
    """

    def __init__(self) -> None:
        self._current: PendingReply | ReplyCompletion | None = None

    @property
    def awaiting_display(self) -> bool:
        return isinstance(self._current, PendingReply)

    @property
    def completion(self) -> ReplyCompletion | None:
        current = self._current
        return current.completion if isinstance(current, PendingReply) else current

    def register(
        self, text: str, emotion: str, thought: str = "", gesture: str = "", *,
        token_usage_payload: str = "", promise_id: str = "", proactive_id: str = "",
        normal_operation_id: int | None = None, request_ref: RequestRef | None = None,
        companion_file_result: bool = False,
    ) -> ReplyCompletion:
        completion = ReplyCompletion(
            promise_id=promise_id, proactive_id=proactive_id, normal_operation_id=normal_operation_id,
            request_ref=request_ref, companion_file_result=companion_file_result,
        )
        self._current = PendingReply(text, emotion, thought, gesture, token_usage_payload, completion)
        return completion

    def take_for_display(self, expected: ReplyCompletion | None) -> PendingReply | None:
        """표시 신호가 재진입하기 전에 본문을 꺼내고 완료 권한만 남긴다."""
        reply = self._current
        if not isinstance(reply, PendingReply) or reply.completion is not expected:
            return None
        self._current = reply.completion
        return reply

    def finish(self, expected: ReplyCompletion | None, *, held: bool = False) -> bool:
        if held or expected is None or self._current is not expected:
            return False
        self._current = None
        return True

    def cancel(self, expected: ReplyCompletion | None) -> None:
        if self.completion is expected:
            self._current = None

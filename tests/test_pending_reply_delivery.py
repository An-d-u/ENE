"""표시와 완료의 시점이 다른 TTS 응답의 소유권을 검증한다."""

from src.core.reply_delivery import PendingReplyDelivery


def test_only_the_registered_completion_can_take_a_subtitle():
    delivery = PendingReplyDelivery()
    old = delivery.register("합성 자막 하나", "normal", normal_operation_id=7)
    new = delivery.register("합성 자막 둘", "normal", normal_operation_id=7)
    assert delivery.take_for_display(expected=old) is None
    assert delivery.take_for_display(expected=None) is None
    assert delivery.awaiting_display
    assert delivery.take_for_display(expected=new).completion is new
    assert delivery.take_for_display(expected=new) is None


def test_display_can_be_consumed_once_while_completion_is_held():
    delivery = PendingReplyDelivery()
    completion = delivery.register("가상 자막", "normal", "가상 생각", "nod",
                                   token_usage_payload="{}", normal_operation_id=12)
    assert delivery.awaiting_display
    assert not delivery.finish(completion)
    reply = delivery.take_for_display(completion)
    assert (reply.text, reply.emotion, reply.thought, reply.gesture, reply.token_usage_payload) == (
        "가상 자막", "normal", "가상 생각", "nod", "{}",
    )
    assert reply.completion is completion
    assert not delivery.awaiting_display
    assert delivery.take_for_display(completion) is None
    assert not delivery.finish(completion, held=True)
    assert delivery.completion is completion
    assert delivery.finish(completion)
    assert not delivery.finish(completion)
    assert delivery.completion is None


def test_cancel_and_late_completion_do_not_consume_the_next_reply():
    delivery = PendingReplyDelivery()
    first = delivery.register("첫 합성 응답", "normal")
    delivery.cancel(first)
    assert delivery.take_for_display(first) is None
    second = delivery.register("다음 합성 응답", "normal")
    assert delivery.take_for_display(second).completion is second
    assert not delivery.finish(first)
    delivery.cancel(first)
    assert delivery.completion is second
    delivery.cancel(second)
    assert not delivery.finish(second)
    assert delivery.completion is None

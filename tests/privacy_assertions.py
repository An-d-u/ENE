"""합성 개인정보가 콘솔, 예외, 신호에 나타나는지 채널별로 검증한다."""

import traceback


def console_output(capsys):
    captured = capsys.readouterr()
    return captured.out + captured.err


def assert_private(visible, secrets, *, contains=(), channel="출력"):
    for secret in secrets:
        assert secret not in visible, f"{channel}에 합성 개인정보 표식 {secret!r}이 남아 있습니다."
    for expected in contains:
        assert expected in visible, f"{channel}에서 필요한 진단 항목 {expected!r}을 찾을 수 없습니다."


def assert_private_error(error, capsys, secrets):
    message, representation = str(error), repr(error)
    trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    captured = capsys.readouterr()
    secrets = tuple(secrets)
    for channel, visible in (
        ("예외 문자열", message), ("예외 표현", representation), ("호출 스택", trace),
        ("표준 출력", captured.out), ("표준 오류", captured.err),
    ):
        assert_private(visible, secrets, channel=channel)


def assert_private_life_error(error, capsys, secrets):
    assert str(error) == "life_record_generation_failed"
    assert error.__cause__ is None
    assert error.__context__ is None
    assert_private_error(error, capsys, secrets)

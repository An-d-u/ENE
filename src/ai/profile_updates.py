"""요약이 제안한 상태 변경의 시각과 사용자 발화 근거를 검증한다."""

from datetime import datetime, timezone
import re
import unicodedata


_ACKNOWLEDGMENT = re.compile(r"(?:응|네|예|넵|ㅇㅇ|그래|맞아(?:요)?|좋아(?:요)?|ok(?:ay)?|yes|yeah|yep|はい|うん)+")
_NAME_SIGNS = "+#%&*/@\\_$"
# 전각 ASCII와 활자체만 접어 단위 기호 한 글자가 여러 글자 근거로 늘어나지 않게 한다.
_EVIDENCE_FORMS = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)} | str.maketrans("’‐‑", "'--")
# 조사·웃음, 가운뎃점 목록과 키:값의 경계에서는 낱말만 인용할 수 있다.
_WORD_CHAR = r"[^ ·:ㅋㅎ가-힣ぁ-ゖァ-ヺー㐀-鿿]"


def parse_memory_time(value):
    """시간대 없는 기존 시각은 로컬 시각으로 해석해 비교한다."""
    try:
        return datetime.fromisoformat(str(value)).astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _evidence_text(value):
    """문장부호는 공백으로 바꾸고 이름을 구별하는 기호는 보존한다."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFC", value).translate(_EVIDENCE_FORMS)
    chars = []
    for index, char in enumerate(text):
        if unicodedata.category(char).startswith("P") and char not in _NAME_SIGNS:
            after = text[index + 1:index + 2]
            before = text[index - 1] if index else ""
            in_name = (
                char == "." and after.isascii() and after.isalnum()
                or char == "-" and (
                    after.isalnum() and not (before.isalpha() and after.isalpha())
                    or before.isascii() and before.isalnum() and not (after.isascii() and after.isalnum())
                )
                or char in ":'·・" and before.isalnum() and after.isalnum()
            )
            if not in_name:
                char = " "
        chars.append(" " if char.isspace() else char)
    return "".join(chars)


def iter_user_evidence(evidence, messages):
    """구체적인 근거 구절이 들어 있는 사용자 발화 원문만 차례로 반환한다."""
    quote = _evidence_text(evidence)
    letters = "".join(char for char in quote if char.isalnum())
    if not letters or _ACKNOWLEDGMENT.fullmatch(letters.casefold()):
        return
    if len(letters) < 2 and not any(char in _NAME_SIGNS + ".-" for char in quote):
        return
    words = quote.casefold().split()
    pattern = ""
    for index, word in enumerate(words):
        if index:
            pattern += " *" if words[index - 1][-1].isalnum() and word[0].isalnum() else " +"
        # 이름이나 버전의 기호 사이에 공백을 삽입해 다른 표기를 만들어 내지 않는다.
        pattern += " *".join(map(re.escape, word)) if word.isalnum() else re.escape(word)
    if re.fullmatch(_WORD_CHAR, words[0][0]):
        pattern = rf"(?<!{_WORD_CHAR})" + pattern
    if re.fullmatch(_WORD_CHAR, words[-1][-1]):
        # 영문 소유격이 완성된 곳에서는 기본 이름만 인용해도 된다.
        pattern += rf"(?=(?:'s)?(?!{_WORD_CHAR}))"
    fragment = re.compile(pattern)
    for message in messages or []:
        role = message.get("role") if isinstance(message, dict) else getattr(message, "role", "")
        content = message.get("text", "") if isinstance(message, dict) else getattr(message, "text", "")
        if role == "user" and fragment.search(_evidence_text(content).casefold()):
            yield content


def has_user_evidence(evidence, messages):
    """검토 화면의 원문 대조와 같은 기준으로 자동 저장을 검증한다."""
    return next(iter_user_evidence(evidence, messages), None) is not None


def is_current_update(update, messages):
    """확정된 현재 진술과 실제 사용자 근거를 모두 요구한다."""
    return (
        isinstance(update, dict)
        and update.get("assertion") == "current"
        and has_user_evidence(update.get("evidence"), messages)
    )

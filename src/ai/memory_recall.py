"""화자와 저장된 대상 연결만 사용하는 보수적인 후속 질문 판정."""

from dataclasses import dataclass
import re

from .profile_review import normalize_subject


@dataclass(frozen=True)
class KnownEntity:
    entity_id: str
    name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class FollowupRecall:
    entity_id: str
    entity_name: str
    aliases: tuple[str, ...]
    query: str
    expanded_query: str
    evidence_turn_id: str


def contains_entity(text, name):
    """영문 부분 문자열과 비슷한 이름의 오인 연결을 피한다."""
    normalized = normalize_subject(name)
    if not normalized:
        return False
    prefix = r"(?<!\w)"
    if re.search(r"[ぁ-ヿ一-鿿]", normalized):
        prefix = r"(?:(?<!\w)|(?<=[はがをにとでへ]))"
    suffix = r"(?=$|\W|[은는이가을를의도에과와はがをのにとでへも]|から|まで)"
    return re.search(prefix + re.escape(normalized) + suffix, normalize_subject(text)) is not None


def collect_known_entities(memories, topics=()):
    names = {}
    for memory in memories or []:
        for name in getattr(memory, "entity_names", []) or []:
            key = normalize_subject(name)
            if key:
                entry = names.setdefault(key, {"name": str(name), "aliases": set()})
                entry["aliases"].update(str(alias) for alias in getattr(memory, "aliases", []) or [])
    for topic in topics or []:
        name = getattr(topic, "keyword", "")
        key = normalize_subject(name)
        if key:
            entry = names.setdefault(key, {"name": str(name), "aliases": set()})
            entry["aliases"].update(str(alias) for alias in getattr(topic, "aliases", []) or [])
    return [KnownEntity(key, value["name"], tuple(sorted(value["aliases"]))) for key, value in names.items()]


def memory_matches_recall(memory, plan):
    names = [*(getattr(memory, "entity_names", []) or []), *(getattr(memory, "aliases", []) or [])]
    return normalize_subject(plan.entity_name) in {normalize_subject(name) for name in names}


_RECALL = (
    re.compile(r"(?:(?:그건|그거|그것은|그때|거기)\s*)?(?:(?:어떤|무슨)\s*(?:색|모양|재료|상태|크기)|(?:몇\s*개)|어디|언제|얼마)(?:이|가|에|였|이었|었|있었|었더라|였더라|이었더라|더라|지|죠|어|야|는|였어|였나|했지|였지|였죠|였을까|던가|였더라|있었지|였더라|이었지|이야|인가|였는지|인지|였더라|\s)*[?.!？]*"),
    re.compile(r"(?:what (?:colou?r|shape|size|material|state) (?:was|is) (?:it|that)|where (?:was|is) (?:it|that)|how many (?:were|was) (?:there|they)|when was (?:it|that))[?.!]*"),
    re.compile(r"(?:それ|あれ)(?:は|の)?(?:何色|どんな形|どこ|いつ|いくつ)(?:だった|でした|です|だ|にあった|の|っけ|か)*[?.!？]*"),
)
_UNSAFE = re.compile(r"""^["'“‘「『].*["'”’」』][.!?。]*$|인용|라는\s*(?:말|문구|예시)|아니|않|말고|"""
                     r"(?<!\w)(?:안|못)\s+[가-힣]|만약|가령|가정하|(?:이|더)라면|다면|"
                     r"\b(?:not|never|if|instead|unless|suppose|someone said|it says|quoted)\b|n['’]t\b|"
                     r"ではない|じゃない|なかった|ていない|ません|かもしれない|仮に|という(?:話|例|記述)|"
                     r"(?<!\w)もし(?!もし)|(?<=[はがをにでへ])もし(?=[一-鿿ァ-ヺa-z0-9\s、]|も)|"
                     # 'あたらしい' 같은 일반 낱말 내부의 'たら'는 조건형이 아니다.
                     r"(?:[っいしけげせてべめれ見出来]たら|んだら|れば|ならば|(?<=[るくすむぶぐつう一-鿿])なら)"
                     r"(?=$|\W|どう|どこ|どんな|何|いい|よい|[一-鿿ァ-ヺ])")
_TOPIC_SWITCH = re.compile(r"다른\s*(?:이야기|얘기|주제)|주제.{0,5}바|new topic|switch\s+topics?|change\s+(?:the\s+)?subject|話[題を].{0,5}変|別の話")
_COMPARISON = re.compile(r"비교(?:하|해|했|한|할|한다)|둘\s*중|중\s*(?:어느|어떤)|"
                         r"\b(?:compar(?:e|ed|ing)|versus|which (?:one|of))\b|比べ|比較(?:し|する)|どちら")
_JA_COURTESY = re.compile(
    r"(?<!\w)(?:こんにちは|こんばんは|おはよう(?:ございます)?|ありがとう(?:ございます)?|もしもし|"
    r"す[みい]ません(?:でした)?|申し訳(?:あり|ござい)ません)(?:が|けど|(?=$|\W))[\s、。,.!?]*"
)
_ACK = re.compile(r"(?:네|응|그래|알겠어|좋아|안녕(?:하세요)?|고마워(?:요)?|ok(?:ay)?|yes|got it|right|はい|うん|なるほど)[\s.!?。]*")

# 조사가 생략된 목적어와 동사 사이에 올 수 있는 부사는 대상에서 제외한다.
_KO_ADVERB = re.compile(r"(?<!\w)(?:방금|같이|함께|직접|미리|먼저)(?!\w)\s*")
# 저장된 이름이 없는 경우에도 사용자가 직접 대상을 말한 흔적은 대화 안에 남는다.
_LOCAL_SUBJECT = re.compile(
    r"\b(?:a|an|the|my|our|about)\s+(?P<en_object>[a-z][\w-]*)|"
    r"\b(?P<en_subject>[a-z][\w-]*)\s+(?:is|are|was|were|has|have|looks?)\b|"
    r"\b(?:i|we)\s+(?!(?:am|are|was|were|can|have to|will|should)\b)[a-z]+\s+(?P<en_bare>[a-z][\w-]*)|"
    r"(?<!\w)(?P<ko>[가-힣]{1,32}?)(?:에서[는도만]?|에[는도만선]?|엔|[이가을를]|[은는](?!\s+중(?:[이인일임]|$|\W)))(?!\w)|"
    r"(?<!\w)(?P<ko_bare>[가-힣]{1,32})\s+(?:만들|만든|만드|조립|제작|접[어었고는자]|펼[치쳐쳤]|"
    r"그[리려렸]|읽[어었고는자]|봤|보[고자]|꺼[내냈]|열[어었]|찾[아았]|담[아았]|먹[어었고는]|샀|맞[추췄])|"
    r"(?P<ko_topic>[가-힣]{1,32})\s+(?:얘기|이야기)|"
    r"(?P<ja>[ぁ-ヿ一-鿿]{1,32}?)(?:[はがを]|について)"
)
_NON_SUBJECT = set("it that this there here i he she who you we they to so very fine not me them about "
                   "how what when where why which 나 저 내 제 우리 그 이 이것 저것 그것 그거 이거 저거 거 것 "
                   "여기 거기 저기 이곳 그곳 저곳 어디 어느 누구 무엇 무슨 뭐 뭘 언제 왜 어떻게 "
                   "오늘 어제 내일 지금 아까 계속 다시 "
                   "그냥 잘 하 되 있 없 중 전 후 때 다음 때문 덕분 私 僕 これ それ あれ ここ そこ あそこ "
                   "何 誰 どれ どこ 今日".split())


def is_narrow_recall_query(query):
    return any(pattern.fullmatch(normalize_subject(query)) for pattern in _RECALL)


def assess_narrow_recall(query, recent_messages, known_entities):
    """생략 질문의 저장 기억 연결과 확인 질문 필요 여부를 각각 판정한다."""
    normalized = normalize_subject(query)
    aliases = {}
    entities = {entity.entity_id: entity for entity in known_entities}
    for entity in entities.values():
        for name in (entity.name, *entity.aliases):
            aliases.setdefault(normalize_subject(name), set()).add(entity.entity_id)
    # 'It'처럼 생략 질문 자체에도 나오는 별칭은 사용자가 명시한 대상의 증거가 아니다.
    aliases = {name: ids for name, ids in aliases.items() if not contains_entity(query, name)}
    mentioned = set()
    user_evidence = None
    local_subject = False
    for message in recent_messages or []:
        if not isinstance(message, dict) or message.get("role") not in {"user", "assistant"}:
            continue
        # 일본어 인사와 양해 표현은 대상도 부정도 아니므로 나머지 절만 판정한다.
        text = _JA_COURTESY.sub(" ", normalize_subject(message.get("text"))).strip()
        if not text or text == normalized:
            continue
        matches = {identity for name, identities in aliases.items() if contains_entity(text, name) for identity in identities}
        user = message["role"] == "user"
        if _TOPIC_SWITCH.search(text) or ((user or matches) and (_UNSAFE.search(text) or _COMPARISON.search(text))):
            mentioned.clear()
            user_evidence = None
            local_subject = False
            continue
        mentioned.update(matches)
        if not user:
            continue
        if matches:
            user_evidence = message.get("turn_id")
            local_subject = False
        elif not _ACK.fullmatch(text):
            # 새 대상을 과거 기억에 연결하지 않고 현재 대화에서 이어 간다.
            mentioned.clear()
            user_evidence = None
            subject_text = _KO_ADVERB.sub("", text)
            local_subject = any(match.group(match.lastgroup) not in _NON_SUBJECT for match in _LOCAL_SUBJECT.finditer(subject_text))
    if local_subject and not mentioned:
        return None, False
    if len(mentioned) == 1 and user_evidence:
        entity = entities[next(iter(mentioned))]
        return FollowupRecall(entity.entity_id, entity.name, entity.aliases, query,
                              f"{entity.name} {query}", str(user_evidence)), False
    return None, True


def resolve_followup_recall(query, recent_messages, known_entities):
    if is_narrow_recall_query(query):
        return assess_narrow_recall(query, recent_messages, known_entities)[0]
    return None

"""명시적 사용자 근거가 하나일 때만 생략된 대상을 연결한다."""

import pytest


def message(text, role="user", turn_id="turn-1"):
    return dict(text=text, role=role, turn_id=turn_id, timestamp="2025-01-01")


@pytest.mark.parametrize("query,text,name", [
    ("그건 어떤 모양이었지?", "등대 모형 이야기를 이어가자.", "등대 모형"),
    ("What color was it?", "I am assembling Lantern Kit.", "Lantern Kit"),
    ("それは何色だった？", "紙の塔について話そう。", "紙の塔"),
    ("それは何色だった？", "今日は紙の塔で作業中。", "紙の塔"),
    ("それは何色だった？", "「紙の塔」という道具を作った。", "紙の塔"),
    ("그건 무슨 색이었더라?", "등대 모형을 보고 있어.", "등대 모형"),
])
def test_unambiguous_user_entity_can_expand_narrow_recall(query, text, name):
    from src.ai.memory_recall import KnownEntity, resolve_followup_recall
    plan = resolve_followup_recall(query, [message(text)], [KnownEntity("target", name)])
    assert plan.entity_id == "target"
    assert plan.evidence_turn_id == "turn-1"
    assert plan.query == query
    assert name in plan.expanded_query


@pytest.mark.parametrize("query,messages", [
    ("그건 어떤 모양이었지?", [message("등대 모형과 바람 모형을 비교한다.")]),
    ("그건 어떤 모양이었지?", [message("등대 모형을 살펴볼까요?", "assistant")]),
    ("그건 어떤 모양이었지?", [message("설명서에 '등대 모형을 조립했다'라는 말이 있다.")]),
    ("그건 어떤 모양이었지?", [message("등대 모형을 조립한 건 아니야.")]),
    ("다른 이야기인데 그건 어떤 모양이야?", [message("등대 모형을 조립한다.")]),
    ("바람 모형은 어떤 모양이야?", [message("등대 모형을 조립한다.")]),
    ("그건 종이 비행기와 어떻게 달라?", [message("등대 모형을 조립한다.")]),
    ("그건 어떤 모양이었지?", []),
    ("그건 어떤 모양이었지?", [message("등대 모형을 조립한다."), message("바람 모형은 어때요?", "assistant")]),
])
def test_unclear_or_switched_context_does_not_expand(query, messages):
    from src.ai.memory_recall import KnownEntity, resolve_followup_recall
    entities = [KnownEntity("tower", "등대 모형"), KnownEntity("wind", "바람 모형")]
    assert resolve_followup_recall(query, messages, entities) is None


def test_local_subject_requires_a_concrete_noun_in_user_speech():
    from src.ai.memory_recall import assess_narrow_recall
    for spoken, ask in [
        ("こんにちは！", True), ("뭐 하는 중일까?", True), ("이것은 대체 뭘까?", True),
        ("여기에서는 뭐 해?", True), ("어제는 어땠어?", True), ("방금 봤어.", True), ("같이 만들었어.", True),
        ("접이식 모형 만들었어.", False), ("작은 우산 같이 만들었어.", False),
        ("상자에 담았어.", False), ("공방에서 작업했어.", False),
    ]:
        assert assess_narrow_recall("어디였지?", [message(spoken)], []) == (None, ask), spoken
    assert assess_narrow_recall("어디였지?", [message("공방에서 작업했어.", "assistant")], []) == (None, True)


def test_japanese_courtesy_preserves_context_but_negative_or_hypothetical_does_not():
    from src.ai.memory_recall import KnownEntity, assess_narrow_recall
    known = [KnownEntity("kit", "砂の門")]
    for turns, valid in [
        (["すみませんが、砂の門を作りました。"], True), (["砂の門を見た。", "すみません。"], True),
        (["砂の門はおもしろい。"], True), (["すみませんが、砂の門を作りません。"], False),
        (["もし砂の門を作ったら？"], False), (["砂の門をもし試す予定だとしたら？"], False),
        (["砂の門を作ったらどう？"], False), (["砂の門を作れば？"], False),
        (["砂の門はあたらしい。"], True), (["砂の門にともしびがある。"], True),
        (["「砂の門を見た」という話です。"], False),
        (["砂の門と塔を比べた。"], False),
    ]:
        plan, ask = assess_narrow_recall("それは何色だった？", [message(text) for text in turns], known)
        assert (bool(plan), ask) == (valid, not valid), turns


def test_alias_collision_is_not_resolved_by_recency():
    from src.ai.memory_recall import KnownEntity, resolve_followup_recall
    entities = [KnownEntity("a", "첫 모형", ("작은 탑",)), KnownEntity("b", "둘째 모형", ("작은 탑",))]
    assert resolve_followup_recall("그건 어떤 모양이었지?", [message("작은 탑을 꺼냈다.")], entities) is None


@pytest.mark.parametrize("raw_limit", [0, 3])
@pytest.mark.parametrize("prior,expected", [
    ([], "ask"),
    ([message("유리 풍차를 살펴볼까요?", "assistant")], "ask"),
    ([message("유리 풍차를 보자."), message("다른 이야기로 넘어가자. 종이 터널을 보자.")], "ask"),
    ([message("유리 풍차와 종이배를 비교해.")], "ask"),
    ([message("가령 작은 연을 접는다면?")], "ask"),
    ([message("작은 연을 안 만들었어.")], "ask"),
    ([message("It is not a blue umbrella.")], "ask"),
    ([message("It looks fine.")], "ask"),
    ([message("유리 풍차와 작은 연 중 어느 것이 더 나을까?")], "ask"),
    ([message("응, 알겠어."), message("작은 연을 보자.", "assistant")], "ask"),
    ([message("유리 풍차를 보자.")], "memory"),
    ([message("유리 풍차를 보자."), message("파란 우산을 펼쳤어.")], "conversation"),
    ([message("아까 종이학 얘기하고 있었어.")], "conversation"),
    ([message("I'm folding a paper crane."), message("Shall we continue?", "assistant")], "conversation"),
    ([message("Paper lanterns are fascinating.")], "conversation"),
    ([message("Let's talk about origami.")], "conversation"),
    ([message("다른 주제로 넘어가자."), message("파란 우산을 펼쳤어.")], "conversation"),
    ([message("小さな凧を作った。")], "conversation"),
])
def test_clarification_depends_on_recent_user_subject(tmp_path, raw_limit, prior, expected):
    import asyncio
    from types import SimpleNamespace
    from src.ai.memory import MemoryManager
    from src.ai.memory_types import MemoryEntry, MemoryContextTrace
    from src.ai.memory_context_builder import build_memory_context

    manager = MemoryManager(tmp_path / "memory.json")
    manager.memories = [MemoryEntry(str(i), name, [], "2025-01-01", entity_names=[name])
                        for i, name in enumerate(("유리 풍차", "종이배"))]
    client = SimpleNamespace(memory_manager=manager, settings=SimpleNamespace(config={"max_raw_chunks_in_context": raw_limit}))
    trace = MemoryContextTrace()
    result = asyncio.run(build_memory_context(client, "그건 어디에 있었지?", recent_memory_messages=prior, trace=trace))
    assert ("MEMORY_REFERENCE_UNRESOLVED" in result) == (expected == "ask")
    assert bool(trace.calls.get("supplemental_search")) == (expected == "memory" and raw_limit > 0)
    if not prior:
        client.settings.config["memory_search_recent_turns"] = 0
        result = asyncio.run(build_memory_context(client, "그건 어디에 있었지?", recent_memory_messages=[]))
        assert "MEMORY_REFERENCE_UNRESOLVED" not in result


@pytest.mark.parametrize("next_text", ["Switch topics. I am holding a blue umbrella.", "이제 다른 얘기를 하자.", "파란 우산을 펼쳤어."])
def test_later_user_subject_cannot_inherit_an_older_known_entity(next_text):
    from src.ai.memory_recall import KnownEntity, resolve_followup_recall
    messages = [message("Lantern Kit is complete."), message(next_text)]
    assert resolve_followup_recall("What color was it?", messages, [KnownEntity("kit", "Lantern Kit")]) is None


@pytest.mark.parametrize("primary_candidate", [False, True])
def test_followup_recovers_missing_summary_and_low_similarity_raw(tmp_path, primary_candidate):
    import asyncio
    from types import SimpleNamespace
    from src.ai.memory import MemoryManager
    from src.ai.memory_types import MemoryEntry, MemoryContextTrace
    from src.ai.memory_context_builder import build_memory_context
    manager = MemoryManager(tmp_path / "memory.json")
    memory = MemoryEntry("tower", "등대 모형을 만들었다.", [
        {"role": "user", "text": "등대 모형 받침은 육각형이다.", "timestamp": "2025-01-01"}
    ], "2025-01-01", entity_names=["등대 모형"])
    manager.memories = [memory]
    if primary_candidate:
        memory.trigger_terms = ["모양이었지"]
    base = asyncio.run(manager.find_activated("그건 어떤 모양이었지?", mark_retrieved=False))
    assert bool(base) is primary_candidate
    assert asyncio.run(manager.find_relevant_raw_chunks("그건 어떤 모양이었지?", [(item.memory, item.activation_score) for item in base])) == []
    client = SimpleNamespace(memory_manager=manager, _prompt_language=lambda: "ko",
                             settings=SimpleNamespace(config={"max_recent_memories": 0, "max_important_memories": 0}))
    trace = MemoryContextTrace()
    context = asyncio.run(build_memory_context(client, "그건 어떤 모양이었지?",
        recent_memory_messages=[message("등대 모형을 보고 있어.")], trace=trace, memory_request_id="followup"))
    assert "육각형" in context
    assert "tower" in trace.summary_ids
    assert trace.raw_chunks
    assert memory.retrieval_count == 1


def test_supplement_and_lexical_fallback_share_bound_before_embedding(tmp_path):
    import asyncio
    from src.ai.memory import MemoryManager
    from src.ai.memory_types import MemoryEntry
    from src.ai.memory_recall import KnownEntity, resolve_followup_recall
    from scripts.memory_quality_eval import SyntheticEmbedding
    class Embedding(SyntheticEmbedding):
        def __init__(self):
            self.batches = []
        async def embed_batch(self, texts):
            self.batches.append(list(texts))
            return await super().embed_batch(texts)
    embedding = Embedding()
    manager = MemoryManager(tmp_path / "memory.json", embedding)
    memory = MemoryEntry("tower", "등대 모형", [
        dict(role="user", text=f"등대 모형의 부품 {index}는 육각형이다.", timestamp="2025-01-01")
        for index in range(80)
    ], "2025-01-01", entity_names=["등대 모형"])
    manager.memories = [memory]
    plan = resolve_followup_recall("그건 어떤 모양이었지?", [message("등대 모형을 본다.")], [KnownEntity("tower", "등대 모형")])
    selected = asyncio.run(manager.find_relevant_raw_chunks(
        plan.query, [], supplemental_memories=[(memory, 1.0)], recall_plan=plan, top_k=2))
    assert selected
    assert sum(len(batch) for batch in embedding.batches) <= 6


def test_japanese_entity_and_raw_tokens_survive_normalization(tmp_path):
    import asyncio
    from src.ai.memory import MemoryManager
    from src.ai.memory_types import MemoryEntry
    manager = MemoryManager(tmp_path / "memory.json")
    memory = MemoryEntry("paper", "紙の門は白い。", [{"role": "user", "text": "紙の門は白い。"}],
                         "2025-01-01", entity_names=["紙の門"])
    manager.memories = [memory]
    results = asyncio.run(manager.find_activated("紙の門 それは何色だった？", mark_retrieved=False))
    assert results and results[0].memory is memory
    raw = asyncio.run(manager.find_relevant_raw_chunks("紙の門", [(memory, 1.0)]))
    assert raw
    assert asyncio.run(manager.find_activated("紙の門番", mark_retrieved=False)) == []


@pytest.mark.parametrize("query,expected,unrelated", [
    *((f"만화경{particle}", "만화경을 돌린다.", "만화경받침을 깎는다.") for particle in ("도", "만", "부터", "까지")),
    ("팽이도 어디에 있었지?", "팽이는 청동으로 만든다.", "팽이버섯을 놓는다."),
    ("18밀리미터", "홈 깊이는 18밀리미터입니다.", "홈 깊이는 118밀리미터입니다."),
    ("점도계", "계측기는 점도계다.", "계측기는 점도계받침이다."),
    ("QS74 pulley bronze ceramic", "qs74.", "QS741."),
    ("해상도", "해상도만 표시한다.", "해상풍력을 표시한다."),
    ("동판 그림은", "그림을 동판에 새긴다.", "그림을 벽면에 건다."),
    ("羅針盤のレンズはどれ？", "レンズを羅針盤に戻す。", "羅針盤座のレンズケースを並べる。"),
    ("模型からつみき", "木箱につみき。", "封筒からはがき。"),
    ("柿の葉", "柿の葉は赤い。", "柿の葉書を送る。"),
    ("Where was the spindle?", "SPINDLE.", "The spindlewood was dense."),
    ("Where is the magnet?", "부품은MAGNET입니다.", "부품은magnetite입니다."),
    ("Which archive vessel carried samples with four grooves during calibration?",
     "Cast with four grooves.", "Four ridges cover separate grooves."),
    ("Which workshop catalog lists a lever of brass beside the spare latch?",
     "On the tray was a lever of brass.", "Brass shavings cover a lever."),
])
def test_raw_recall_selects_lexical_matches_without_embeddings(tmp_path, query, expected, unrelated):
    import asyncio
    from src.ai.memory import MemoryManager
    from src.ai.memory_types import MemoryEntry

    manager = MemoryManager(tmp_path / "memory.json")
    manager.memories = [
        MemoryEntry(key, "", [{"role": "user", "text": text}], "2025-01-01")
        for key, text in (("other", unrelated), ("match", expected))
    ]
    # 요약 후보가 비어 있어도 질의와 관련된 원문 하나만 복구한다.
    selected = asyncio.run(manager.find_relevant_raw_chunks(query, []))
    assert [chunk.memory_id for chunk, _, _ in selected] == ["match"]


@pytest.mark.parametrize("query,text", [
    ("부품은 부품이", "부품을 담는다."),
    ("오늘도", "오늘은 바람이 분다."),
    ("생각만", "생각을 적는다."),
    ("작업부터", "작업을 마친다."),
    ("내용도", "내용을 옮긴다."),
    ("대화만", "대화를 마쳤다."),
    ("만화경", "만화경받침을 깎는다."),
    ("帆船の修復でしたか", "車輪の交換でしたか。"),
    ("台車の寸法はどこですか", "鉛筆の箱はどこですか。"),
    ("Can you locate the cog?", "You can fold the tray."),
    ("What was in the tin?", "The acorn was in a pouch."),
])
def test_raw_recall_ignores_incidental_overlap(tmp_path, query, text):
    from src.ai.memory import MemoryManager

    manager = MemoryManager(tmp_path / "memory.json")
    assert manager._raw_recall_overlap(query, text) == 0


@pytest.mark.parametrize("raw_limit", [0, 2])
def test_supplement_disabled_or_failed_keeps_original_context(tmp_path, raw_limit):
    import asyncio
    from types import SimpleNamespace
    from src.ai.memory import MemoryManager
    from src.ai.memory_types import MemoryEntry
    from src.ai.memory_context_builder import build_memory_context
    manager = MemoryManager(tmp_path / "memory.json")
    manager.memories = [MemoryEntry("tower", "등대 모형을 만들었다.", [], "2025-01-01",
                                   entity_names=["등대 모형"], trigger_terms=["모양이었지"])]
    client = SimpleNamespace(memory_manager=manager, _prompt_language=lambda: "ko",
                             settings=SimpleNamespace(config={"max_raw_chunks_in_context": raw_limit}))
    query = "그건 어떤 모양이었지?"
    original = asyncio.run(build_memory_context(client, query))
    calls = []
    search = manager.find_activated
    async def failing_supplement(text, **kwargs):
        calls.append(text)
        if text != query:
            raise RuntimeError("합성 보완 검색 실패")
        return await search(text, **kwargs)
    manager.find_activated = failing_supplement
    result = asyncio.run(build_memory_context(client, query, recent_memory_messages=[message("등대 모형을 본다.")]))
    assert result == original
    assert len(calls) == (1 if raw_limit == 0 else 2)

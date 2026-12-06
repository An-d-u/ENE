import json

from src.ai.memory_types import MemoryMessage
from src.ai.profile_updates import has_user_evidence
from src.ai.user_profile import ProfileFact, UserProfile


def _seed(tmp_path):
    profile = UserProfile(tmp_path / "profile.json")
    profile.facts = [ProfileFact("작업할 때 긴 도표 설명을 선호한다.", "preference", "2026-01-01T10:00:00+09:00", subject="설명 방식")]
    profile.preferences["likes"] = [profile.facts[0].content, "수동 항목"]
    return profile


def _change(profile, **overrides):
    update = {
        "content": "간단한 도표를 선호한다.", "category": "preference",
        "subject": "설명 방식", "replaces": profile.facts[0].id,
        "state": "active", "assertion": "current",
        "effective_at": "2026-02-01T10:00:00+09:00",
        "evidence": "앞으로는 간단한 도표로 설명해 줘.",
    }
    update.update(overrides)
    return update


def _apply(profile, update, *, selected=True, role="user"):
    profile.apply_summary_facts(
        [f"[{update['category']}] {update['content']}"] if selected else [],
        [update],
        original_messages=[{"role": role, "text": update["evidence"]}],
        source="가상 대화", source_memory_id="memory-example",
        observed_at="2026-02-01T11:00:00+09:00",
    )


def test_shorter_explicit_correction_preserves_history_and_syncs_preferences(tmp_path):
    profile = _seed(tmp_path)
    old = profile.facts[0].content
    update = _change(profile)
    _apply(profile, update)
    _apply(profile, update)
    loaded = UserProfile(profile.profile_file)
    assert len(loaded.facts) == 1
    assert loaded.facts[0].content == update["content"]
    assert [item["content"] for item in loaded.facts[0].history] == [old]
    assert loaded.facts[0].source_memory_id == "memory-example"
    assert loaded.preferences["likes"] == ["수동 항목", update["content"]]


def test_historical_or_uncertain_claim_cannot_replace_current_profile(tmp_path):
    for assertion in ("historical", "uncertain"):
        profile = _seed(tmp_path)
        old = profile.facts[0].content
        _apply(profile, _change(profile, assertion=assertion))
        assert len(profile.facts) == 1
        assert profile.facts[0].content == old


def test_older_effective_time_does_not_reverse_current_state(tmp_path):
    profile = _seed(tmp_path)
    _apply(profile, _change(profile, effective_at="2025-01-01"))
    assert profile.facts[0].content == "작업할 때 긴 도표 설명을 선호한다."


def test_unselected_or_assistant_only_evidence_does_not_update(tmp_path):
    profile = _seed(tmp_path)
    old = profile.facts[0].content
    update = _change(profile)
    _apply(profile, update, selected=False)
    _apply(profile, update, role="assistant")
    assert profile.facts[0].content == old


def test_user_evidence_accepts_short_quotes_and_presentation_differences():
    for quote, spoken in [
        ("완료", "조립 완료!"), ("銀紙", "銀紙です。"), ("접이식상자", "접이식 상자"),
        ("MINT lid", "Use mint,\n  LID."), ("paper-folding", "paper folding"),
        ("O-", "가상 표본 O-를 선택했다."), ("lantern", "The lantern’s base is round."),
        ("UX", "가상 분류 UX·UI"), ("UI", "가상 분류 UX·UI"), ("240", "길이:240"), ("FoX", "FoXㅋㅋ"),
        ("box's lid", "The box’s lid is blue."), ("C++", "예시는 C++로 작성한다."), ("c#", "Ｃ＃です。"),
    ]:
        message = MemoryMessage("user", spoken, "", "sample", 0)
        assert has_user_evidence(quote, [message]), (quote, spoken)


def test_user_evidence_rejects_acknowledgments_and_single_characters():
    for quote in ("응!", "응~", "네네", "ＯＫ", "O.K.", "Okay.", "はい", "猫。", "猫🐾", "...", "++"):
        assert not has_user_evidence(quote, [{"role": "user", "text": quote}]), quote


def test_user_evidence_preserves_word_symbol_and_turn_boundaries():
    for quote, spoken in [
        ("AB-", "표본 AB형"), ("O-", "O+"), ("can", "can't"), ("tile", "tile'set"),
        ("mold", "remolded"), ("use C", "use C++"), ("C++", "C#"), ("C#", "C++"),
        ("pin", "pin-2"), ("pin", "kit・pin"), ("A&B", "A B"), ("use C++", "use C++17"),
        ("v1.2", "v12"), ("v12", "v1．2"), ("v1.2", "v1.20"), ("use C", "use C＃"), ("C++", "C + +"),
    ]:
        assert not has_user_evidence(quote, [{"role": "user", "text": spoken}]), (quote, spoken)
    messages = [
        {"role": "user", "text": "접이식"}, {"role": "assistant", "text": "접이식 등대"},
        {"role": "user", "text": "등대"},
    ]
    assert not has_user_evidence("접이식등대", messages)
    assert not has_user_evidence("봉투", messages)
    assert not has_user_evidence("None", [{"role": "user", "text": None}])


def test_deleted_target_is_not_recreated_by_delayed_summary(tmp_path):
    profile = _seed(tmp_path)
    update = _change(profile)
    profile.delete_fact(0)
    _apply(profile, update)
    assert profile.facts == []
    assert profile.preferences["likes"] == ["수동 항목"]


def test_goal_cancellation_has_state_and_previous_evidence(tmp_path):
    profile = _seed(tmp_path)
    profile.facts[0].category = "goal"
    _apply(profile, _change(profile, category="goal", state="cancelled", content="모형 제작 계획을 취소했다."))
    assert profile.facts[0].state == "cancelled"
    assert "cancelled" in profile.get_context_string()


def test_legacy_fact_ids_are_stable_without_migration_write(tmp_path):
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"facts": [{"content": "가상 관찰", "category": "habit", "timestamp": "2026-01-01"}]}), encoding="utf-8")
    before = path.read_bytes()
    first = UserProfile(path)
    second = UserProfile(path)
    assert first.facts[0].id == second.facts[0].id
    assert first.facts[0].id
    assert path.read_bytes() == before


def test_manual_review_edit_replaces_target_only_when_reviewed(tmp_path):
    from src.ai.profile_review import make_proposals, review_proposal
    profile = _seed(tmp_path)
    update = _change(profile, content="대신 표로 설명하는 방식을 선호한다.", evidence="", manual_edit=True)
    _apply(profile, update)
    assert profile.facts[0].content != update["content"]
    proposal = make_proposals(profile.facts, [{**update, "content": profile.facts[0].content}])[0]
    reviewed = review_proposal(proposal, edits={"content": update["content"]})
    profile.apply_summary_facts(
        [f"[preference] {update['content']}"], [reviewed.update], original_messages=[],
        observed_at="2026-02-01T11:00:00+09:00", reviewed=True,
        review_context=[reviewed],
    )
    assert profile.facts[0].content == update["content"]


def test_invalid_update_content_does_not_abort_other_valid_updates(tmp_path):
    profile = _seed(tmp_path)
    update = _change(profile)
    profile.apply_summary_facts(
        [f"[preference] {update['content']}"], [{**update, "content": {"invalid": True}}, update],
        original_messages=[{"role": "user", "text": update["evidence"]}],
        observed_at="2026-02-01T11:00:00+09:00",
    )
    assert profile.facts[0].content == update["content"]


def test_legacy_summary_without_evidence_cannot_change_current_basic_info(tmp_path):
    profile = UserProfile(tmp_path / "profile.json")
    profile.basic_info["occupation"] = "가상 역할 A"
    profile.apply_summary_facts(
        ["[basic] 직업: 오래전에 맡았던 가상 역할 B"], None,
        original_messages=[], source="가상 과거 회상",
    )
    assert profile.basic_info["occupation"] == "가상 역할 A"
    assert profile.facts == []


def test_new_confirmation_blocks_delayed_older_change_without_new_history(tmp_path):
    profile = _seed(tmp_path)
    old = profile.facts[0].content
    _apply(profile, _change(profile, content=old))
    assert profile.facts[0].history == []
    _apply(profile, _change(profile, effective_at="2026-01-15"))
    assert profile.facts[0].content == old

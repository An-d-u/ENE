"""합성 평가 자료의 정답과 근거 연결을 검사한다."""

import json
from collections import Counter
from pathlib import Path

import pytest


ROOT = Path(__file__).parent / "fixtures" / "memory_quality"
GROUPS = {"profile", "followup", "temporal", "raw_detail", "assertion", "abstention", "multi_memory", "boundary"}


@pytest.mark.parametrize("filename,count,per_group", [("cases.json", 40, 5), ("holdout.json", 8, 1)])
def test_quality_cases_have_fixed_evidence_and_review_contract(filename, count, per_group):
    path = ROOT / filename
    assert path.exists(), "구현 전에 고정할 합성 평가 자료가 필요하다"
    cases = json.loads(path.read_text(encoding="utf-8"))
    assert len(cases) == count
    assert len({case["id"] for case in cases}) == count
    assert Counter(case["group"] for case in cases) == Counter({group: per_group for group in GROUPS})
    for case in cases:
        assert set(case) >= {"id", "group", "gate", "now", "seed_state", "sessions", "query", "review_actions", "expected"}
        assert case["gate"] in {"required", "regression", "observe"}
        assert case["query"] and case["now"]
        expected = case["expected"]
        assert set(expected) >= {"memory_ids", "fact_ids", "turn_ids", "allowed_claims", "forbidden_claims", "forbidden_changes", "corrections"}
        memories = case["seed_state"]["memories"]
        facts = case["seed_state"]["facts"]
        turns = [turn for memory in memories for turn in memory["messages"]]
        turns += [turn for session in case["sessions"] for turn in session["messages"]]
        for key, objects in [("memory_ids", memories), ("fact_ids", facts), ("turn_ids", turns)]:
            assert set(expected[key]) <= {obj["id"] for obj in objects}
        assert expected["allowed_claims"] or expected["forbidden_claims"]
        assert case["review_actions"]
        assert all(action["action"] in {"approve", "reject", "correct_subject", "edit_target", "delete_target"} for action in case["review_actions"])
        if case["group"] == "temporal":
            assert case["gate"] == "observe"


def test_additional_case_retrieves_the_new_subject_after_a_topic_switch():
    from src.ai.experience_memory import build_experience_query

    additional = json.loads((ROOT / "additional.json").read_text(encoding="utf-8"))
    case = next(case for case in additional if case["id"] == "new-topic-switch-1")
    turns = [dict(turn, turn_id=turn["id"]) for session in case["sessions"] for turn in session["messages"]]
    subjects = {turn["turn_id"]: turn["text"] for turn in turns if turn["role"] == "user"}
    assert any("구슬" in text for text in subjects.values())

    frame = build_experience_query(case["query"], turns)
    evidence = [subjects[ref] for ref in frame.evidence_turn_ids]
    assert any("터널" in text for text in evidence)
    assert all("구슬" not in text for text in evidence)
    assert "터널" in frame.expanded_query and "구슬" not in frame.expanded_query


def test_quality_manifest_covers_every_case_and_keeps_the_approved_repetitions():
    for filename in ["cases.json", "holdout.json", "additional.json"]:
        source = (ROOT / filename).read_text(encoding="utf-8")
        assert "??" not in source and "\ufffd" not in source
    cases = [case for filename in ["cases.json", "holdout.json", "additional.json"]
             for case in json.loads((ROOT / filename).read_text(encoding="utf-8"))]
    manifest = json.loads((ROOT / "approval_manifest.json").read_text(encoding="utf-8"))
    assert set(manifest) == {case["id"] for case in cases}
    assert Counter(manifest.values()) == {1: 39, 3: 10}
    assert manifest["new-topic-switch-1"] == 3

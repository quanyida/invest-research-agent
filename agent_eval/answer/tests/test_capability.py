from collections import Counter
from hashlib import sha256

import pytest

from .. import capability_report
from ...__main__ import default_pack, read, save
from ..capability import CASES, RUBRIC
from ..capability_report import paired, public_url, verify
from ..capability_review import RULE, grade, retrieval
from ...core import assess, model_judge, plan


def test_capability_design():
    rubric, = read(RUBRIC)
    cases, checks = plan(read(CASES), rubric, {}, default_pack(suite="answer").registry())
    cells = Counter((c["metadata"]["group"], c["metadata"]["scene"]) for c in cases)
    assert len(cells) == 24 and set(cells.values()) == {2}
    assert Counter(c["metadata"]["group"] for c in cases) == {"A": 16, "B": 16, "C": 16}
    assert len({c["steps"][0]["input"]["question"] for c in cases}) == 48
    for case in cases:
        assert case["domain"] == "answer"
        step, = case["steps"]
        assert set(step["input"]) == {"question", "collectors"}
        (group, key, spec), = checks[case["id"], 0]
        assert (group, key, spec["evaluator"]) == ("answer", "capability", "judge")
        expected = spec["expected"]
        assert expected["group"] == case["metadata"]["group"]
        assert expected["must"] and expected["must"] not in step["input"]["question"]
        assert set(expected["dimensions"]) <= spec["anchors"].keys() == spec["dimensions"].keys()
        assert list(spec["dimensions"].values()) == [20, 15, 15, 10, 15, 15, 10]


def test_source_attribution():
    row = dict(tool_calls=[], research=dict(evidence=[]))
    assert retrieval({}, "B") == "missing_trace"
    assert retrieval(row, "A") == "fixed"
    assert retrieval(row, "B") == "not_searched"
    row["tool_calls"].append(dict(tool="web_search", status="bad_request"))
    assert retrieval(row, "C") == "search_error"
    row["tool_calls"].append(dict(tool="web_search", status="ok"))
    assert retrieval(row, "B") == "empty"
    row["research"]["evidence"].append(dict(source_url="https://example.org"))
    assert retrieval(row, "B") == "returned"
    assert retrieval(row, "A") == "unexpected_search"


def test_weighted_score_and_no_tool_bonus():
    expected = dict(group="B", dimensions=list(RULE["dimensions"]))
    review = dict(scores=dict.fromkeys(expected["dimensions"], 100), fixed=None,
                  support="full", reason="test only")
    review["scores"]["事实"] = 50
    assert grade(expected, review, "returned")["score"] == 90
    assert grade(expected, dict(review, fixed=True), "returned")["fixed"] is None
    with pytest.raises(ValueError, match="invalid fixed assessment"):
        grade(dict(expected, group="C"), review, "returned")
    assert grade(expected, review, "not_searched")["score"] == 75
    assert review["scores"]["证据"] == 100
    for source in ("empty", "search_error", "missing_trace"):
        assert grade(expected, review, source)["score"] is None
    mixed = grade(dict(expected, group="C"), dict(review, fixed=True), "empty")
    assert mixed["fixed"] and mixed["score"] is None and mixed["support"] == "none"
    for scores in ({}, {"事实": 0}, dict(review["scores"], 事实=True), dict(review["scores"], 事实=101)):
        with pytest.raises(ValueError):
            grade(expected, dict(review, scores=scores), "returned")


def test_answer_replay_bound_to_observation():
    case = read(CASES)[0]
    step, = case["steps"]
    expected = step["expectations"]["answer"]["capability"]
    value = dict(answer="unit test", evidence=[])
    obs = {(case["id"], 0): dict(input=step["input"], research=value, status="done")}
    review = dict(scores=dict.fromkeys(expected["dimensions"], 80), fixed=True,
                  support="na", reason="unit test")
    cache = {}
    model_judge(cache, lambda _: grade(expected, review, "fixed"))(value, dict(RULE, expected=expected))
    registry = default_pack(suite="answer").registry(cache)
    rubric, = read(RUBRIC)
    assert assess([case], obs, {}, rubric=rubric, registry=registry)["score"] == 80
    value["answer"] = "changed"
    assert assess([case], obs, {}, rubric=rubric, registry=registry)["score"] is None


def test_paired_excludes_unrated_and_irrelevant_dimensions():
    a = dict(score=80, dimensions={"事实": 90})
    b = dict(score=70, dimensions={"事实": 65})
    rows = [dict(agent=a, baseline=b), dict(agent=dict(score=None), baseline=a)]
    assert paired(rows) == dict(n=1, agent=80, baseline=70, delta=10, wins=1, ties=0)
    assert paired(rows, "事实")["delta"] == 25
    assert paired(rows, "产业链") == {"n": 0}
    with pytest.raises(ValueError, match="incomplete pairs"):
        verify([])


def test_export_discards_credentials_and_query():
    assert public_url("https://example.org/doc?key=test#fragment") == "https://example.org/doc"
    assert public_url("https://name:pass@example.org/a") is None
    assert public_url("file:///private") is None
    assert public_url("https://[redacted]/doc") is None


def test_calculation_audit_checks_final_answer_only_and_keeps_scores(tmp_path):
    ids = [c["id"] for c in read(CASES) if c["metadata"]["group"] == "C"]
    answer = "仅给出了公开数据。"
    fingerprint = sha256(answer.encode()).hexdigest()
    rows, notes = [], []
    for cid in ids:
        item = dict(answer_sha256=fingerprint, fixed=True, score=95, source="returned")
        note = dict(answer_sha256=fingerprint, result="missing", quotes=["仅给出了公开数据"])
        rows.append(dict(id=cid, agent=item, baseline=item))
        notes.append(dict(id=cid, agent=note, baseline=note))
    for arm in ("agent", "baseline"):
        (tmp_path / arm).mkdir()
        save(tmp_path / arm / "observations.jsonl", *[
            dict(case=cid, answer=answer, input={"question": "题设得数"}, status="done",
                 research={"answer": answer, "evidence": ["计算草稿"]}) for cid in ids])
    audit = capability_report.audit_calculations
    report = audit(rows, tmp_path, notes)
    assert report["agent"]["correct"] == report["baseline"]["with_evidence"] == 0
    assert report["agent"]["judge_only"] == ids
    assert rows[0]["agent"]["score"] == 95 and rows[0]["agent"]["fixed"] is True
    with pytest.raises(ValueError, match="incomplete"):
        audit(rows, tmp_path, notes[1:])
    with pytest.raises(ValueError, match="duplicate"):
        audit(rows, tmp_path, notes + notes[:1])
    for quotes in ([], [" "], ["题设得数"], ["仅给出了公开数据", "计算草稿"]):
        notes[0]["agent"]["quotes"] = quotes
        with pytest.raises(ValueError, match="quote"):
            audit(rows, tmp_path, notes)
    notes[0]["agent"].update(quotes=["公开数据"], answer_sha256="changed")
    with pytest.raises(ValueError, match="mismatch"):
        audit(rows, tmp_path, notes)

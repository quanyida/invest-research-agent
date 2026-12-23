import json
from collections import Counter
from hashlib import sha256

import pytest

from ...__main__ import main, save
from ...core import assess, plan
from ...domains import investment_pack
from ..cases import load_cases, probes, source_gold, transcript
from ..paths import LONG_TERM, bundled_rubric


def test_main_canonical_dataset_preserves_every_source_field():
    cases = load_cases(LONG_TERM / "main/cases.jsonl")
    assert Counter(c["metadata"]["scenario"] for c in cases) == dict(
        S1=5, S2=5, S3=8, S4=8, S5=5, S6=5, S7=5, S8=4)
    assert sum(len(probes(c)) for c in cases) == 49
    rebuilt = []
    for c in cases:
        meta = c["metadata"]
        rebuilt.append(dict(case_id=c["id"], scenario=meta["scenario"], user_id=meta["fixture_actor"],
                            turns=transcript(c), probes=probes(c), gold=source_gold(c),
                            scoring=meta["annotations"]["scoring"]))
    # Semantic SHA-256 of the original 45 source rows at main 5a03208.
    digest = sha256(json.dumps(rebuilt, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")).encode()).hexdigest()
    assert digest == "e6f87f1716dbc8017ac652e4c9094d50c7cde299713b87188663a910d6c610dd"


@pytest.mark.parametrize("bad, hint", [
    ({"case_id": "legacy"}, "invalid case fields"),
    ({"version": ""}, "case version"),
    ({"steps": [{"expectations": {"answer": {"a": "yes"}}}]}, "step input"),
    ({"steps": [{"input": {}, "answer": {"a": "yes"}}]}, "invalid step fields"),
    ({"steps": [{"input": {}, "expectations": {"process": {"a": None}}}]}, "missing expectation"),
])
def test_loader_rejects_old_aliases_unknown_fields_and_missing_values(tmp_path, bad, hint):
    case = dict(id="case", version="1", domain="memory", mode="process_only",
                rubric_ref="memory-smoke@1.0", metadata={}, steps=[])
    p = tmp_path / "invalid.jsonl"
    save(p, case | bad)
    with pytest.raises(ValueError, match=hint):
        load_cases(p)


def test_loader_rejects_duplicate_id_and_reports_bad_json_line(tmp_path):
    case, = load_cases(LONG_TERM / "special/seeded.jsonl")
    p = tmp_path / "input.jsonl"
    save(p, case, case)
    with pytest.raises(ValueError, match="duplicate case"):
        load_cases(p)
    p.write_text("\n{", "utf8")
    with pytest.raises(ValueError, match="input.jsonl:2:"):
        load_cases(p)


def test_rubric_binds_seeded_answers_and_process_in_original_order():
    case, = cases = load_cases(LONG_TERM / "special/seeded.jsonl")
    rubric = json.loads(bundled_rubric(cases).read_text("utf8"))
    _, configured = plan(cases, rubric, {}, investment_pack(suite="memory").registry())
    assert [suite for suite, _, _ in configured["seeded", 2]] == ["answer", "answer", "process", "process"]
    assert [step["expectations"]["process"]["write"] for step in case["steps"][:2]] == ["insert","supersede"]
    rubric["criteria"] = [r for r in rubric["criteria"] if r["id"] != "ranking"]
    with pytest.raises(ValueError, match="missing rubric criterion: ranking"):
        plan(cases, rubric, {}, investment_pack(suite="memory").registry())


def test_seeded_replay_uses_original_steps_and_scores_missing_independently(tmp_path):
    path = LONG_TERM / "special/seeded.jsonl"
    case, = load_cases(path)
    steps = case["steps"]
    first = steps[2]["expectations"]
    current = first["answer"]["code"]
    answer = first["answer"]["current"] + current
    empty = {"contents": [], "complete": True}
    records = [{"memory": {"writes": {"action": action}}} for action in ("insert", "supersede")]
    records += [{"answer": answer, "memory": {
        "context": {"text": current}, "ranking": dict(empty, contents=[current])}},
                {"answer": "no record", "memory": {"context": {"text": ""}, "ranking": empty}}]
    frozen = tmp_path / "observations.jsonl"
    save(frozen, *(dict(case=case["id"], step=i, input=step["input"], **obs)
                    for i,(step,obs) in enumerate(zip(steps, records, strict=True))))
    report = main(["run", "--eval", "memory", "--cases", str(path), "--frozen", str(frozen),
                   "--out", str(tmp_path/"out")])
    assert report["rated"] == report["expected"] == 9
    assert report["passed"] == 1 and report["score"] == 100
    assert [s["index"] for s in report["cases"][0]["steps"]] == [0, 1, 2, 3]


@pytest.mark.parametrize("drop, leak, status, rated", [
    (False, False, "pass", 12), (True, False, "unknown", 10), (False, True, "fail", 12)
])
def test_trace_measured_empty_is_not_missing_and_forbidden_leak_fails(drop, leak, status, rated):
    case, = cases = load_cases(LONG_TERM / "trace/cases.jsonl")
    rules = json.loads(bundled_rubric(cases).read_text("utf8"))
    rows = [dict(memory={"writes":[dict(s["expectations"]["process"]["write"]["writes"][0],
                                        content=s["expectations"]["process"]["write"]["writes"][0]["must_have"][0],
                                        action="insert")]}) for s in case["steps"][:2]]
    third = case["steps"][2]["expectations"]
    current, stale = third["answer"]["code"], third["process"]["stale"]
    owner = dict(recall={"contents":[current], "complete":True}, context={"text":current},
                 assembly={"text":current})
    peer = dict(recall={"contents":[stale] if leak else [], "complete":True},
                context={"text":stale if leak else ""}, assembly={"text":""})
    if drop:
        del owner["recall"]
        del peer["context"]
    rows.extend([dict(answer=third["answer"]["current"]+current,memory=owner),
                 dict(answer="no record",memory=peer)])
    observations = {(case["id"], i): dict(input=s["input"], **obs)
                    for i,(s,obs) in enumerate(zip(case["steps"],rows,strict=True))}
    report = assess(cases, observations, {}, registry=investment_pack(suite="memory").registry(), rubric=rules)
    assert report["rated"] == rated and report["expected"] == 12
    assert report["cases"][0]["status"] == status
    if drop:
        assert report["evaluation_statuses"]["insufficient_data"] == 2
        assert report["recollect"]

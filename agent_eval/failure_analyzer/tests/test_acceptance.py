from copy import deepcopy
import json
from pathlib import Path

import pytest

from agent_eval.core import EvaluatorRegistry, assess, normalize_case, result
from agent_eval.failure_analyzer.__main__ import run
from agent_eval.failure_analyzer.pipeline import analyze

ROOT = Path(__file__).resolve().parents[1]
CASES = [json.loads(s) for s in (ROOT / "acceptance.jsonl").read_text(encoding="utf-8").splitlines()]


def analysis(case, hypotheses=(), answer_audit=()):
    source = case["request"]
    return analyze(list(enumerate(source["cases"], 1)), list(enumerate(source["observations"], 1)),
                   source["report"], hypotheses=hypotheses, answer_audit=answer_audit)


def check_case(case, obs, spec):
    expected = spec["expected"]
    main = obs["analysis"]["cases"][0]["primary"]
    verdict = [main["failure_category"], main["mechanism"], main["confidence"]]
    good = verdict == expected["want"]
    if "cluster" in expected:
        recurring = [c["affected_cases"] for c in obs["analysis"]["clusters"] if c["pattern"] == "recurring"]
        good = good and recurring == [expected["cluster"]]
    return result(100 if good else 0, repr(verdict))


@pytest.mark.parametrize("case", CASES, ids=[c["case_id"] for c in CASES])
def test_analyzer_acceptance_uses_existing_evaluator(case):
    source = deepcopy(case)
    normalized = normalize_case(case)
    output = analysis(case)
    assert case == source
    registry = EvaluatorRegistry()
    registry.register("attribution", check_case)
    report = assess(
        [normalized], {(normalized["id"], 0): {"input": case["request"], "analysis": output, "status": "done"}},
        {}, registry=registry, rubric={"id": "analyzer-acceptance", "version": "1", "criteria": [
            {"id": "attribution", "evaluator": "attribution", "target": "analysis", "threshold": 100, "required": True}
        ]},
    )
    assert report["passed"] == 1
    first = output["cases"][0]
    assert first["eval_score"] == 0 and first["eval_case_status"] == "fail"
    assert first["primary"]["supporting_evidence"]
    assert all(key in output["references"] for key in first["primary"]["supporting_evidence"])


def test_hypothesis_cannot_cite_other_case_or_upgrade_to_confirmed():
    cohort = CASES[8]
    frozen = analysis(cohort)
    primary, other = frozen["cases"][:2]
    draft = dict(case_id=primary["case_id"], step=0, confidence="probable", hypothesis="待核查原因",
                 target_component="harness", supporting_evidence=primary["primary"]["supporting_evidence"][:1])
    allowed = analysis(cohort, [draft])
    assert allowed["cases"] == frozen["cases"] and allowed["improvements"] == frozen["improvements"]
    assert allowed["model_hypotheses"] == [draft]
    for bad in [
        {**draft, "confidence": "confirmed"},
        {**draft, "supporting_evidence": ["REF-000000000000"]},
        {**draft, "supporting_evidence": other["primary"]["supporting_evidence"][:1]},
        {**draft, "eval_score": 100},
    ]:
        with pytest.raises(ValueError):
            analysis(cohort, [bad])


def test_frozen_bytes_and_score_stay_exact(tmp_path):
    source = CASES[3]["request"]
    cases, obs, report = (tmp_path / n for n in ("cases.jsonl", "observations.jsonl", "report.json"))
    for path, key in ((cases, "cases"), (obs, "observations")):
        path.write_text("\n" + "\n".join(json.dumps(r) for r in source[key]) + "\n", encoding="utf-8")
    report.write_text(json.dumps(source["report"]), encoding="utf-8")
    original = [p.read_bytes() for p in (cases, obs, report)]
    for out in ("one", "two"):
        run(cases, obs, report, tmp_path / out, origin="synthetic")
    assert [p.read_bytes() for p in (cases, obs, report)] == original
    for output in ("analysis.json", "case-report.md", "cluster-report.md"):
        assert (tmp_path / "one" / output).read_bytes() == (tmp_path / "two" / output).read_bytes()
    read = json.loads((tmp_path / "one" / "analysis.json").read_text("utf-8"))
    assert any(r["source"] == "observations" and r["line"] == 2 for r in read["references"].values())


def test_expected_tamper_and_fence_controls_are_not_failures():
    case = deepcopy(CASES[4])
    s = case["request"]
    s["report"]["cases"][0]["status"] = "pass"
    s["observations"][0]["fault"] = {"armed": True}
    o = analysis(case)
    assert o["cases"][0]["lane"] == "injected_fault" and o["cases"][0]["primary"] is None
    assert o["clusters"] == []


def test_existing_answer_audit_is_annotation_not_new_gold():
    cohort = CASES[-1]
    record = dict(id="a-unknown", status="fail", 主因="评分", 复核依据="已复核旧题中的评估口径")
    out = analysis(cohort, answer_audit=[(1, record)])
    assert out["cases"][0]["primary"]["confidence"] == "probable"
    assert out["cases"][0]["primary"]["mechanism"] == "legacy_scoring"
    assert out["cases"][0]["eval_score"] == 0


def test_same_amount_in_unrelated_statement_is_not_a_binding_attribution():
    case = deepcopy(CASES[3])
    raw = case["request"]["cases"][0]
    raw["expected_outcome"]["process"]["self_verification"]["claims"][0]["operation"] = "mean"
    case["request"]["observations"][0]["claims"][0]["text"] = "汇总总额8亿元"
    out = analysis(case)
    assert out["cases"][0]["primary"]["confidence"] == "unknown"


def test_extra_or_wrong_observation_is_rejected():
    wrong = deepcopy(CASES[0])
    wrong["request"]["observations"][0]["input"] = {"question": "另一个问题"}
    with pytest.raises(ValueError, match="input mismatch"):
        analysis(wrong)

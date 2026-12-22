"""Contracts for portable cases, evaluator composition and missing observations."""
import json
from copy import deepcopy

import pytest

from ..core import (EvaluatorRegistry, assess, normalize_case, normalize_observation,
                   result, validate)


def product(**opts):
    return dict(case_id="lamp", version="1", name="lamp description",
                request={"product": "desk lamp"}, expected_outcome={"answer": {"title": "lamp"}},
                **opts)


def standard(**options):
    criterion = dict(id="title", target="final_answer", evaluator="contains")
    return dict(id="shop", version="1", criteria=[criterion | options])


def records(**extra):
    return {("lamp", 0): dict(request={"product": "desk lamp"}, final_answer="a lamp", **extra)}


def checks(report):
    return report["cases"][0]["steps"][0]["checks"]


def test_case_and_observation_round_trip():
    source = product(description="demo", environment={"language": "en"},
                     stopping_criteria={"max_turns": 1}, tags=["short"], rubric_ref="shop@1",
                     metadata={"batch": 2})
    original = deepcopy(source)
    case = normalize_case(source)
    assert case["steps"] == [{"input": source["request"], "expectations": source["expected_outcome"]}]
    assert case["stop"] == source["stopping_criteria"]
    for key in ("name", "description", "environment", "tags", "rubric_ref", "metadata"):
        assert case[key] == source[key]
    assert normalize_case(json.loads(json.dumps(case))) == case
    assert source == original
    obs = normalize_observation(dict(request="q", final_answer="a", execution_status="done",
                                     execution_trace=[], token_usage={"total_tokens": 4}, latency_ms=0,
                                     evidences=[], custom={"enabled": False}))
    assert obs == dict(input="q", answer="a", status="done", events=[], usage={"total_tokens": 4},
                       wall_ms=0, evidence=[], custom={"enabled": False})
    assert normalize_observation(json.loads(json.dumps(obs))) == obs
    assert "events" not in normalize_observation({"answer": "a"})
    with pytest.raises(ValueError, match="conflict"):
        normalize_observation({"final_answer": "yes", "answer": "no"})
    validate([source])


def test_multiturn_aliases_and_final_expectation():
    c = normalize_case(dict(case_id="a", version="1", steps=[{"request": "first"}, {"input": "next"}],
                            expected_outcome={"answer": {"ok": True}}))
    assert c["steps"][0] == {"input": "first"}
    assert c["steps"][1]["expectations"]["answer"]["ok"] is True
    validate([c])


def test_registry_receives_normalized_context_and_custom_scale():
    seen = []

    def name_check(case, obs, spec):
        seen.append((case["id"], obs["answer"], spec["expected"]))
        return result(4, "custom scale", obs["input"], max_score=5, details={"count": 1})

    registry = EvaluatorRegistry()
    registry.register("name_check", name_check)
    with pytest.raises(ValueError, match="duplicate"):
        registry.register("name_check", name_check)
    report = assess([product()], records(), {}, registry=registry,
                    rubric=standard(evaluator="name_check", threshold=80))
    check, = checks(report)
    assert seen == [("lamp", "a lamp", "lamp")]
    assert check["evaluator_id"] == "name_check" and check["status"] == "scored"
    assert check["max_score"] == 5 and check["score"] == 4 and check["passed"] is True
    assert check["details"] == {"count": 1}
    assert report["score"] == 80 and report["failed"] == 1  # case cutoff is 85


def test_zero_na_insufficient_and_error_are_not_interchangeable():
    registry = EvaluatorRegistry()
    registry.register("na", lambda *_: result(None, "irrelevant", status="not_applicable"))
    registry.register("bad", lambda *_: 1 / 0)
    outcomes = []
    for evaluator, obs in [("exact", records()), ("na", records()), ("exact", {}), ("bad", records())]:
        r = assess([product()], obs, {}, registry=registry, rubric=standard(evaluator=evaluator))
        check, = checks(r)
        outcomes.append((check["status"], check["score"], check["passed"], r["coverage"]))
    assert outcomes == [("scored", 0, False, 1), ("not_applicable", None, None, 0),
                        ("insufficient_data", None, None, 0), ("error", None, None, 0)]


def test_black_box_vs_required_trace_and_known_empty():
    case = product(mode="combined")
    case["expected_outcome"]["process"] = {"tools": []}
    rubric = standard()
    rubric["criteria"].append(dict(id="tools", evaluator="trajectory", target="execution_trace"))
    for mode in ("black_box", "auto"):
        r = assess([dict(case, observation_mode=mode)], records(), {}, rubric=rubric)
        assert r["passed"] == 1 and r["coverage"] == .5
        assert checks(r)[1]["status"] == "not_applicable"
        assert checks(r)[1]["details"]["recollect"] == ["execution_trace"]
    white = dict(case, observation_mode="white_box")
    failed = assess([white], records(), {}, rubric=rubric)
    assert failed["failed"] == 1 and failed["collection_errors"]
    empty = assess([white], records(execution_trace=[]), {}, rubric=rubric)
    assert empty["passed"] == 1 and empty["coverage"] == 1
    wrong = assess([white], records(events=[{"name": "unexpected"}]), {}, rubric=rubric)
    assert checks(wrong)[1]["score"] == 0
    assert not wrong["collection_errors"]


def test_new_evaluator_can_reuse_expectation_and_request_additional_fields():
    registry = EvaluatorRegistry()
    registry.register("tools", lambda *_: result(0, "bad"), requires=["tool_calls"])
    rubric = standard()
    rubric["criteria"].append(dict(id="extra", expectation_ref="title", evaluator="tools",
                                   target="answer", required=True, weight=3))
    missing = assess([product()], records(), {}, registry=registry, rubric=rubric)
    assert checks(missing)[1]["details"]["recollect"] == ["tool_calls"]
    assert missing["unknown"] == 1 and missing["score"] == 100
    rated = assess([product()], records(tool_calls=[]), {}, registry=registry, rubric=rubric)
    assert rated["failed"] == 1 and rated["score"] == 25


@pytest.mark.parametrize("options", [dict(observation_mode="white"), dict(required_fields="events"),
                                     dict(required_fields=[""]), dict(weight=True), dict(threshold=False)])
def test_invalid_contracts(options):
    with pytest.raises(ValueError):
        validate([product(**options)])


def test_registry_gets_canonical_case_and_identity_without_replacing_expectations():
    seen = []
    registry = EvaluatorRegistry()

    def inspect(case, obs, spec):
        seen.append((case, obs["case"], obs["step"]))
        return result(100, "ok")

    registry.register("inspect", inspect)
    r = assess([product()], records(), {}, registry=registry, rubric=standard(evaluator="inspect"))
    assert r["passed"] == 1 and seen == [(normalize_case(product()), "lamp", 0)]
    for attrs in (dict(case_id="other"), dict(step=8), dict(step=True)):
        with pytest.raises(ValueError, match="mismatch|invalid"):
            assess([product()], records(**attrs), {}, rubric=standard())


def test_white_box_missing_specific_data_fails_even_with_other_trace():
    c = product(observation_mode="white_box")
    r = assess([c], records(events=[]), {}, rubric=standard(requires=["memory.recall"]))
    assert r["failed"] == 1 and r["collection_errors"] == [
        dict(case="lamp", step=0, fields=["memory.recall"])]
    complete = assess([c], records(memory={"recall": []}), {}, rubric=standard(requires=["memory.recall"]))
    assert complete["passed"] == 1 and not complete["recollect"]


def test_archived_report_compare_ignores_only_new_metadata():
    from ..core.report import compare, markdown
    current = assess([product()], records(), {"version": "a"}, rubric=standard())
    current["run"] = {"id": "test"}
    old = deepcopy(current)
    del old["evaluation_statuses"]
    for key in ("status", "max_score", "evaluator_id", "details"):
        del checks(old)[0][key]
    assert "100 · matched" in markdown(old)
    assert "0/answer/title" not in compare(old, current)
    checks(old)[0]["evidence"] = "another"
    assert "evidence" in compare(old, current)


def test_bad_evaluator_does_not_erase_other_scores_or_disclose_payload():
    from ..core.report import markdown
    reg = EvaluatorRegistry()

    def broken(*_):
        raise RuntimeError("confidential")

    reg.register("broken", broken)
    rule = standard()
    rule["criteria"].append(dict(id="extra", evaluator="broken", target="answer",
                                 expectation_ref="title"))
    report = assess([product()], records(), {}, registry=reg, rubric=rule)
    assert report["score"] == 100 and report["unknown"] == 1 and report["coverage"] == .5
    assert report["evaluation_statuses"] == {"scored": 1, "error": 1}
    assert "confidential" not in str(report)
    assert "评分器异常" in markdown(dict(report, run={"id": "a"}))


@pytest.mark.parametrize("ref", ["missing", "", "extra", 42])
def test_reject_invalid_reuse_references(ref):
    r = standard()
    r["criteria"].append(dict(id="extra", evaluator="contains", target="answer", expectation_ref=ref))
    with pytest.raises(ValueError, match="expectation_ref"):
        assess([product()], records(), {}, rubric=r)


def test_custom_maximum_at_exact_threshold():
    registry = EvaluatorRegistry()
    registry.register("custom", lambda *_: result(29, "hits", max_score=50))
    report = assess([product()], records(), {"threshold": 58}, registry=registry,
                    rubric=standard(evaluator="custom", threshold=58, required=True))
    assert report["score"] == 58 and report["passed"] == 1

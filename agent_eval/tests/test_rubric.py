import asyncio
from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path

import pytest

from .. import assess, result, validate
from ..__main__ import collect, compare, read, save, score
from ..domains import evaluators, legacy


def scenario(mode="process_only"):
    steps = [dict(input="setup"), dict(input="ask", expectations={"process": {"hits": ["new"]}})]
    return dict(id="c", version="1", mode=mode, steps=steps)


def standard(**changes):
    rule = dict(id="hits", evaluator="contains_all", target="memory.contents", required=True)
    return dict(id="memory", version="1", criteria=[rule | changes])


def sample():
    return {("c", 1): dict(input="ask", status="done", memory=dict(contents=["new", "extra"]))}


def test_process_only_no_answer_and_no_mutation():
    cases, rubric = [scenario()], standard()
    original = deepcopy((cases, rubric))
    report = assess(cases, sample(), {}, rubric=rubric)
    assert report["passed"] == 1 and report["expected"] == report["rated"] == 1
    assert report["cases"][0]["steps"][0]["score"] is None
    assert (cases, rubric) == original
    missing = assess(cases, {}, {}, rubric=rubric)
    assert missing["score"] is None and missing["coverage"] == 0 and missing["unknown"] == 1
    assert assess(cases, sample(), {}, rubric=standard(evaluator="contains_none"))["failed"] == 1


@pytest.mark.parametrize("mode", [None, "answer_only", "combined", "invalid"])
def test_invalid_mode(mode):
    case = scenario(mode)
    if mode is None:
        case.pop("mode")
    with pytest.raises(ValueError):
        validate([case])


@pytest.mark.parametrize("bad", [None, {}, {"other": {"a": 1}}, {"answer": {"a": None}},
                                {"process": {"hits": None}}, {"answer": {"a": 1}, "process": {"a": 2}}])
def test_invalid_expectations(bad):
    case = scenario("combined")
    case["steps"][1]["expectations"] = bad
    with pytest.raises(ValueError):
        validate([case])


@pytest.mark.parametrize("rule", [None, {}, standard(id="other"), standard(target=""),
                                  standard(evaluator="missing"), standard(required=1),
                                  standard(weight=0), standard(threshold=101), standard(expected="bad")])
def test_invalid_standard(rule):
    with pytest.raises(ValueError):
        assess([scenario()], sample(), {}, rubric=rule)


def test_duplicate_rule_and_override():
    rubric = standard()
    rubric["criteria"] *= 2
    with pytest.raises(ValueError, match="duplicate"):
        assess([scenario()], sample(), {}, rubric=rubric)
    with pytest.raises(ValueError, match="override"):
        assess([scenario()], sample(), dict(checks=dict(hits=dict(expected=[]))), rubric=standard())


def test_independent_groups_weight_and_plugin():
    c = scenario("combined")
    c["steps"][1]["expectations"]["answer"] = dict(correct=False)
    rule = standard(weight=3)
    rule["criteria"].append(dict(id="correct", evaluator="custom", target="answer"))
    obs = sample()
    obs["c", 1]["answer"] = True
    plugins = {"custom": lambda v, spec: result(100 if v == spec["expected"] else 0, "checked")}
    assert assess([c], obs, {}, plugins, rubric=rule)["score"] == 75
    c["mode"] = "answer_only"
    del c["steps"][1]["expectations"]["process"]
    assert assess([c], obs, {}, plugins, rubric=rule)["score"] == 0


def test_collect_once_two_rubrics(tmp_path):
    args = Namespace(cases=tmp_path/"cases", format="native", frozen=None, action="run",
                     out=tmp_path/"run", profile=None, reviews=None, judge=False, verdicts=None)
    save(args.cases, scenario())
    calls = []

    async def driver(inputs):
        calls.extend(inputs)
        yield dict(observation=dict(status="done"))
        yield dict(observation=sample()["c", 1])

    with pytest.raises(ValueError, match="rubric"):
        asyncio.run(collect(args, driver))
    assert not calls and not args.out.exists()
    args.action = "collect"
    asyncio.run(collect(args, driver))
    args.run = args.out
    raw = args.run/"observations.jsonl"
    before = raw.read_bytes()
    reports = []
    for version, kind in [("1", "contains_all"), ("2", "exact")]:
        args.out, args.rubric = tmp_path/version, tmp_path/(version + ".json")
        save(args.rubric, standard(evaluator=kind) | {"version": version})
        reports.append(score(args))
    assert [r["score"] for r in reports] == [100, 0]
    assert "memory@2" in compare(*reports)
    assert raw.read_bytes() == before and calls == ["setup", "ask"]


def test_all_historical_cases_have_real_process_targets():
    root = Path(__file__).parents[1]
    cases = [legacy(c, {}, process_only=True)[0]
             for c in read(root/"cases/memory/long_term/main/memory_eval_cases_v1.jsonl")]
    rubric = json.loads((root/"memory/rubrics/memory-process.json").read_text())
    report = assess(cases, {}, {}, evaluators({}), rubric=rubric)
    assert len(cases) == report["unknown"] == 45
    assert report["expected"] == 104 and report["rated"] == 0
    assert all("pending" not in c and c["mode"] == "process_only" for c in cases)



def test_trace_migration_preserves_check_results():
    root = Path(__file__).parents[1]
    old, = read(root/"cases/memory/long_term/trace/trace.jsonl")
    new, = read(root/"cases/memory/long_term/trace/memory_trace.jsonl")
    rules = json.loads((root/"memory/rubrics/memory-trace.json").read_text())
    assert [s["input"] for s in new["steps"]] == [s["input"] for s in old["steps"]]
    assert "evaluator" not in json.dumps(new)
    before = assess([old], {}, {}, evaluators({}))
    after = assess([new], {}, {}, evaluators({}), rubric=rules)
    assert before["expected"] == after["expected"] == 12
    for x, y in zip(before["cases"][0]["steps"], after["cases"][0]["steps"], strict=True):
        for left, right in zip(x["checks"], y["checks"], strict=True):
            assert left["config"] == right["config"] and left["group"] == right["group"]

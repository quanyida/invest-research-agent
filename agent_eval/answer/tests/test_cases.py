"""Schema, static rule binding and historical input compatibility. No collection or scoring."""
from collections import Counter

import pytest

from ...__main__ import default_pack, read
from ...core import plan
from ..cases.loaders import ROOT, benchmark, load_cases, load_native_cases, to_native
from ..cases.schema import validate_cases


def test_all_answer_datasets():
    sizes = Counter()
    rows = []
    rubrics = {"investment_capability": "investment_capability_v1.json",
               "investment_research": "investment-v2.json", "tool_usage": "tool-usage-v1.json"}
    registry = default_pack(suite="answer").registry()
    for path in sorted(ROOT.rglob("*.jsonl")):
        cases = load_cases(path)
        rows.extend(cases)
        category = cases[0]["category"]
        sizes[category] += len(cases)
        native = load_native_cases(path)
        assert native == read(ROOT.parents[1] / "cases" / path.relative_to(ROOT))
        rubric = read(ROOT.parent / "rubrics" / rubrics[category])[0] if category in rubrics else None
        _, checks = plan(native, rubric, {}, registry)
        for case, run in zip(cases, native, strict=True):
            assert run["id"] == case["case_id"]
            last = len(run["steps"]) - 1
            assert all(not checks[run["id"], i] for i in range(last))
            assert {rule["evaluator"] for _, _, rule in checks[run["id"], last]} == set(case["evaluators"])
    assert len(validate_cases(rows)) == 224
    assert sizes == dict(answer_benchmark=60, investment_capability=48, investment_research=100, tool_usage=16)


def test_benchmark_context_and_legacy_format():
    path = ROOT / "answer_benchmark_v1.jsonl"
    case = load_native_cases(path)[-1]
    first, last = case["steps"]
    flat = last["answer"]["reference"]["expected"]
    assert first == {"input": {"question": flat["context"]}}
    assert last["input"] == {"question": flat["question"], "requires_context": True}
    assert benchmark(flat) == benchmark(case) == case
    assert list(last["answer"]) == ["reference", "quality"]
    row = load_cases(path)[-1]
    row["evaluators"] = ["benchmark"]
    assert list(to_native(validate_cases([row])[0])["steps"][-1]["answer"]) == ["reference"]


def test_answer_and_tool_checks_share_one_input():
    case = load_cases(ROOT / "investment_capability_v1.jsonl")[0]
    case["expected"]["process"] = {"execution_fact": {}}
    case["evaluators"].append("tool_usage")
    native = to_native(validate_cases([case])[0])
    step, = native["steps"]
    assert native["mode"] == "combined"
    assert set(step["input"]) == {"collectors", "question"}
    assert set(step["expectations"]) == {"answer", "process"}
    rubric, = read(ROOT.parent / "rubrics/investment_capability_v1.json")
    tools, = read(ROOT.parent / "rubrics/tool-usage-v1.json")
    rubric["criteria"].extend(tools["criteria"])
    _, checks = plan([native], rubric, {}, default_pack(suite="answer").registry())
    assert [rule["evaluator"] for _, _, rule in checks[native["id"], 0]] == ["judge", "tool_usage"]


def test_reject_invalid_and_duplicate_cases():
    case = load_cases(ROOT / "tool_usage_v1.jsonl")[0]
    with pytest.raises(ValueError, match="duplicate case_id"):
        validate_cases([case, case])
    for change in ({"case_id": ""}, {"input": {}}, {"input": {"question": "q", "expected": {}}},
                   {"expected": {}}, {"evaluators": ["judge"]}, {"evaluators": ["tool_usage"] * 2},
                   {"category": "unknown"}, {"metadata": []}):
        with pytest.raises(ValueError):
            validate_cases([case | change])

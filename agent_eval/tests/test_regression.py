"""Deterministic compatibility checks using the unmodified historical case sets."""
from pathlib import Path

import pytest

from ..__main__ import main, read, save


ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize("suite,count,score,failures", [
    ("tool_usage_v1", 32, 97.39583333333333, []),
    ("tool_usage_regression_v1", 41, 88.54166666666667, ["TU02_R2"]),
])
def test_original_tool_usage_sets(tmp_path, suite, count, score, failures):
    # Scores were measured on the same synthetic rows at 37fa99b. Inject a real zero-call
    # observation on the second attempt so the negative case cannot pass by being skipped.
    cases = ROOT/f"answer/cases/{suite}.jsonl"
    rows = []
    for case in read(cases):
        cid = case["id"]
        q = case["steps"][0]["input"]["question"]
        tools = {"TU04": [], "TU05": [], "TU06": ["memory_search"],
                 "TU02": ["web_search", "web_search"]}.get(cid[:4], ["web_search"])
        if cid == "TU02_R2":
            tools = []
        calls = [dict(tool=name, query_text=q, status="ok", created_at="2026-12-01") for name in tools]
        rows.append(dict(id=cid, question=q, answer="已核实" if tools else "概念解释",
                         tool_calls=calls, evidence=[{}]*4 if "web_search" in tools else [], status="done"))
    frozen = tmp_path/"frozen.jsonl"
    save(frozen, *rows)
    report = main(["run", "--cases", str(cases), "--frozen", str(frozen),
                   "--rubric", str(ROOT/"answer/rubrics/tool-usage-v1.json"), "--out", str(tmp_path/"run")])
    assert report["score"] == pytest.approx(score)
    assert report["expected"] == report["rated"] == count
    assert report["unknown"] == 0 and report["passed"] == 8 - len(failures)
    assert [c["id"] for c in report["cases"] if c["status"] == "fail"] == failures


@pytest.mark.parametrize("mode,pending", [("legacy", 45), ("memory-process", 0)])
def test_memory_legacy_offline_conversion(tmp_path, mode, pending):
    cases = ROOT/"cases/memory/long_term/main/memory_eval_cases_v1.jsonl"
    frozen = tmp_path/"empty.jsonl"
    frozen.touch()
    args = ["run", "--format", mode, "--cases", str(cases), "--frozen", str(frozen),
            "--out", str(tmp_path/"run")]
    if not pending:
        args.extend(["--rubric", str(ROOT/"memory/rubrics/memory-process.json")])
    report = main(args)
    assert report["expected"] == 104 + pending and report["rated"] == 0
    assert report["unknown"] == 45 and len(report["pending"]) == pending
    assert "error" not in report["evaluation_statuses"]

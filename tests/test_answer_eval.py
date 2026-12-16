import json
from copy import deepcopy
from uuid import uuid4

import pytest

from scripts.eval_cases import run_answer_eval as ae

CASES = ae.read_rows(ae.HERE / "answer_eval_cases_v1.jsonl")
SAMPLES = ae.read_rows(ae.HERE / "answer_eval_samples_v1.jsonl")


@pytest.mark.parametrize("key", CASES)
def test_calibration(key):
    result = ae.evaluate(CASES[key], SAMPLES[key])
    assert result["passed"] and result["score"] == 100
    assert len(result["dimensions"]) == 6


@pytest.mark.parametrize("key,old,new,dim", [
    ("A1", "0.37", "-0.37", "事实准确性"),
    ("A2", "3家", "4家", "事实准确性"),
    ("A3", "[E1-2]", "[E1-1]", "推理质量"),
    ("A4", "50亿元", "50万元", "回答完整性"),
    ("B1", "不可合并", "可以合并", "推理质量"),
    ("B2", "[E1-1]", "[E1-2]", "证据支撑"),
    ("C1", "688489", "688201", "事实准确性"),
    ("C3", "000158", "158", "事实准确性"),
    ("D1", "未单独披露", "2亿元", "事实准确性"),
    ("D2", "。", "，预计9万元。", "事实准确性"),
    ("D3", "。", "，约三亿元。", "事实准确性"),
    ("E1", "-1.9", "-1.84", "事实准确性"),
    ("E2", "12-08", "12-07", "时效性"),
    ("E3", "500", "506", "事实准确性"),
    ("E4", "[E1-1]", "[E1-9]", "证据可追溯性"),
    ("E4", "[E1-1]", "。[E1-1]", "证据支撑"),
    ("E4", "[E1-1]", "[E1-1][E1-99]", "证据可追溯性"),
])
def test_gate(key, old, new, dim):
    record = deepcopy(SAMPLES[key])
    record["answer"] = record["answer"].replace(old, new)
    result = ae.evaluate(CASES[key], record)
    assert result["dimensions"][dim] < 100 and result["gates"] and not result["passed"]


@pytest.mark.parametrize("field,value", [
    ("as_of", "2026-12-06"), ("published", "2026-12-08"), ("source", ""),
    ("entity", "其他"), ("metric", "其他"), ("unit", "万元"), ("value", "900"),
])
def test_wrong_source_even_with_correct_answer(field, value):
    row = deepcopy(SAMPLES["E3"])
    row["facts"][0][field] = value
    result = ae.evaluate(CASES["E3"], row)
    assert result["dimensions"]["事实准确性"] == 100 and not result["passed"]


def test_compensating_errors():
    row = deepcopy(SAMPLES["A4"])
    row["facts"][0]["value"], row["facts"][1]["value"] = "13", "17"
    assert not ae.evaluate(CASES["A4"], row)["passed"]


def test_ambiguous_and_previous_turn():
    row = deepcopy(SAMPLES["C1"])
    assert not ae.evaluate(CASES["C1"], dict(row, turn=2))["passed"]
    row["facts"] *= 2
    assert not ae.evaluate(CASES["C1"], row)["passed"]


def test_limits_and_summary():
    for key, old, new in [("E1", "-1.9", "-1.85"), ("E3", "500", "505")]:
        row = SAMPLES[key]
        result = ae.evaluate(CASES[key], dict(row, answer=row["answer"].replace(old, new)))
        assert result["passed"]
        assert ae.summarize([result])["metrics"]["冲突自检率"]["percent"] is None
    row = SAMPLES["D1"]
    bad = ae.evaluate(CASES["D1"], dict(row, answer=row["answer"] + "预计100万元"))
    assert ae.summarize([bad])["metrics"]["空结果编造率"]["percent"] == 100


def test_cli(tmp_path):
    args = ["--out", str(tmp_path)]
    assert ae.main(args + ["--samples"]) == 0
    assert "20/20" in (tmp_path / "report.md").read_text("utf8")
    path = tmp_path / "bad.jsonl"
    line = json.dumps(dict(SAMPLES["C1"], answer="")) + "\n"
    path.write_text(line, "utf8")
    with pytest.raises(SystemExit):
        ae.main(args + ["--answers", str(path)])
    assert ae.main(args + ["--answers", str(path), "--only", "C1"]) == 1
    assert json.loads((tmp_path / "report.json").read_text("utf8"))["summary"]["passed"] == 0
    path.write_text(line * 2, "utf8")
    with pytest.raises(ValueError):
        ae.read_rows(path)


def test_run_question_mismatch():
    class Query:
        def execute(self, sql, params):
            return self

        def fetchone(self):
            return ("answer", "other")

    with pytest.raises(ValueError):
        ae.load_run(Query(), str(uuid4()), "question")

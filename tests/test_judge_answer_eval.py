import json
from decimal import Decimal

import pytest

from scripts.eval_cases import judge_answer_eval as judge


def row():
    table = ("|证券简称|日期|营业收入（单位：亿元）|\n|---|---|---|\n"
             "|甲公司|20251231|120.25|\n|甲公司|20241231|100|\n|乙公司|20251231|80|")
    return dict(id="A", question="同比？", status="done", started_at="2026-03-01", turn=1,
                answer="甲公司2025年同比增长20.25%[E1-1]",
                evidence=[dict(seq=1, raw_excerpt=json.dumps({"data": {"answer": table}}))])


def review(item, **changes):
    claim = dict(line=1, text=item["answer"], refs=["E1-1"], op="growth", cells=["c1", "c2"],
                 result="20.25", verdict="supported", reason="同比")
    claim.update(changes)
    return dict(model="test", digest=judge.digest(judge.prepare(item)),
                review=dict(claims=[claim], reasoning=2, completeness=2, freshness=2, rationale="测试"))


def test_growth():
    item = row()
    result = judge.evaluate(item, review(item))
    assert result["passed"] and result["score"] == 100
    assert Decimal(result["claims"][0]["expected"]) == Decimal("20.25")


@pytest.mark.parametrize("cells", [["c2", "c1"], ["c1", "c1"], ["c1", "c3"], ["c4"], []])
def test_bad_growth_inputs(cells):
    item = row()
    result = judge.evaluate(item, review(item, cells=cells))
    assert not result["passed"] and "计算输入不可验证" in result["gates"]


def test_sum_and_basis_points():
    cells = judge.prepare(row())["cells"]
    a, b = cells["c1"], cells["c3"]
    assert judge.compute("sum", [a, b]) == Decimal("200.25")
    pct = [dict(a, unit="%", value="1.08"), dict(b, unit="%", value="0.94")]
    assert judge.compute("bp", pct) == 14
    with pytest.raises(ValueError):
        judge.compute("sum", pct)
    with pytest.raises(ValueError):
        judge.compute("sum", [a, dict(b, metric="净利润")])


@pytest.mark.parametrize("text,reason", [
    ("甲公司营业收入120.26亿元[E1-1]", "重算不符"),
    ("乙公司营业收入120.25亿元[E1-1]", "主体错误"),
    ("甲公司营业收入120.25万元[E1-1]", "单位错误"),
    ("甲公司2024年收入120.25亿元[E1-1]", "报告期错误"),
    ("甲公司收入120.25亿元[E2-1]", "未引用或来源不存在"),
])
def test_hard_rules_override_judge(text, reason):
    item = dict(row(), answer=text)
    record = review(item, op="value", cells=["c1"], result="120.26" if "120.26" in text else "120.25")
    result = judge.evaluate(item, record)
    assert not result["passed"] and reason in result["gates"]


def test_future_and_unsupported():
    item = dict(row(), started_at="2025-01-01")
    result = judge.evaluate(item, review(item, verdict="unsupported"))
    assert "未来数据" in result["gates"] and "支撑不足" in result["gates"]


def test_quote_and_coverage():
    item = dict(row(), answer="主营云服务[E1-1]", evidence=[dict(seq=1, raw_excerpt="公司主营云服务")])
    record = review(item, op="text", cells=[], result="", quote="主营云服务")
    assert judge.evaluate(item, record)["passed"]
    item["answer"] += "并获利99亿元"
    record["digest"] = judge.digest(judge.prepare(item))
    assert "漏核数字 99" in judge.evaluate(item, record)["gates"]
    record["review"]["claims"][0]["quote"] = "不存在"
    assert "引文无法定位" in judge.evaluate(item, record)["gates"]


def test_invalid_reviews():
    item = row()
    record = review(item)
    record["review"]["reasoning"] = 5
    assert not judge.evaluate(item, record)["dimensions"]
    for missing in [None, {}, dict(record, error="timeout")]:
        assert not judge.evaluate(item, missing)["passed"]
    item["evidence"].append(item["evidence"][0])
    with pytest.raises(ValueError):
        judge.prepare(item)


def test_replay_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(judge, "judge", lambda *_: pytest.fail("network"))
    item = row()
    src, reviews = tmp_path / "src", tmp_path / "reviews"
    reviews.write_text(json.dumps(review(item) | {"id": "A"}), "utf8")
    src.write_text(json.dumps(item), "utf8")
    args = ["--frozen", str(src), "--reviews", str(reviews), "--out"]
    assert judge.main(args + [str(tmp_path / "first")]) == 0
    with pytest.raises(FileExistsError):
        judge.main(args + [str(tmp_path / "first")])
    item["answer"] = "被修改"
    src.write_text(json.dumps(item) + "\n" + json.dumps(dict(item, id="B", status="degraded")), "utf8")
    assert judge.main(args + [str(tmp_path / "second")]) == 1
    summary = json.loads((tmp_path / "second/report.json").read_text("utf8"))["summary"]
    assert summary["total"] == 2 and summary["scored"] == 0 and summary["mean_score"] is None

import json
from dataclasses import replace

import pytest

from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.claim_checker import check_claims
from agent_service.agents.claim_evidence import Claim

TEXT = "贵州茅台2024年营业收入为1741.44亿元"
FACT = dict(fact_id="E3-1", entity="贵州茅台", metric="营业收入",
            period="2024年", value="1741.44", unit="亿元")
CLAIM = Claim("C001", TEXT, ["E3-1"], "linked", [])


def evidence(fact, *, ref="E3-9"):
    return {"id": ref, "facts": [fact], "source_title": "年度报告",
            "source_url": "https://example.com/report.pdf#page=15"}


def check(evidences, claim=CLAIM, mode="fact", audits=()):
    [result] = check_claims([claim], evidences, mode=mode, tool_audits=list(audits))
    return result


@pytest.mark.parametrize(("patch", "status", "code", "scope"), [
    ({}, "sourced", None, None),
    ({"value": "1741.45"}, "unverified", "value_mismatch", None),
    ({"value": "174144000000", "unit": "元"}, "sourced", None, None),
    ({"unit": "美元"}, "unverified", "incompatible_unit", None),
    ({"value": "N/A"}, "unverified", "invalid_fact_value", None),
    ({"entity": "五粮液"}, "unverified", "fact_scope_mismatch", "entity"),
    ({"metric": "净利润"}, "unverified", "fact_scope_mismatch", "metric"),
    ({"period": "2023年"}, "unverified", "fact_scope_mismatch", "period"),
    ({"period": "2024-12-31"}, "unverified", "fact_scope_mismatch", "period"),
    ({"period_label": "2024年度", "period": "2024-12-31"}, "sourced", None, None),
    ({"period_label": "2024年度", "period": "2023-12-31"}, "unverified", "missing_fact_fields", None),
    ({"entity": None}, "unverified", "missing_fact_fields", None),
    ({"metric": None}, "unverified", "missing_fact_fields", None),
    ({"period": None}, "unverified", "missing_fact_fields", None),
    ({"derived_from": ["E3-2"]}, "unverified", "non_atomic_fact", None),
    ({"is_aggregate": True}, "unverified", "non_atomic_fact", None),
])
def test_exact_scope_decimal_and_units(patch, status, code, scope):
    result = check([evidence({**FACT, **patch})])
    assert result["status"] == status
    assert result["extracted"] == {
        "entity": "贵州茅台", "metric": "营业收入", "period": "2024年",
        "value": "1741.44", "unit": "亿元",
    }
    if code:
        [issue] = result["issues"]
        assert issue["code"] == code
        if scope:
            assert issue["fields"] == [scope]
    else:
        assert not result["issues"]
        assert result["matched_evidence_ids"] == ["E3-1"]


def test_conflict_is_not_hidden_by_one_matching_value_and_sources_are_preserved():
    b = {**evidence({**FACT, "fact_id": "E3-2", "value": "1742", "unit": "亿元"}),
         "source_url": "https://example.com/other.pdf"}
    ds = [evidence(FACT), b]
    claim = replace(CLAIM, evidence_ids=["E3-1", "E3-2"])
    result = check(ds, claim)
    assert result["status"] == "unverified" and result["matched_evidence_ids"] == []
    [issue] = result["issues"]
    assert issue["code"] == "conflicting_values"
    assert [(f["evidence_id"], f["value"], f["unit"], f["source_url"]) for f in issue["facts"]] == [
        ("E3-1", "1741.44", "亿元", ds[0]["source_url"]),
        ("E3-2", "1742", "亿元", ds[1]["source_url"]),
    ]
    ds[1]["facts"][0].update(value="174144000000", unit="元")
    result = check(ds, claim)
    assert result["status"] == "sourced"
    assert result["matched_evidence_ids"] == ["E3-1", "E3-2"]


@pytest.mark.parametrize(("text", "code"), [
    ("公司盈利能力保持稳定", "unsupported_claim"),
    ("2022年六国化工归母净利润二季度比一季度增加58413137.33元", "calculation_receipt_missing"),
    ("贵州茅台2024年营收平均值为1741.44亿元", "calculation_receipt_missing"),
    ("贵州茅台2024年营业收入约为1741.44亿元", "unsupported_claim"),
])
def test_unsupported_claims_are_not_calculated(text, code):
    result = check([evidence(FACT)], replace(CLAIM, text=text))
    assert result["extracted"] is None
    assert result["status"] == "unverified"
    assert result["issues"] == [{"code": code}]


def test_linkage_and_checker_outcomes_are_independent():
    raw = TEXT + "[E3-1][E3-99]。" + TEXT + "。"
    ds = [evidence(FACT)]
    guard = guard_answer(raw, ds)
    checks = check_claims(guard.claims, ds, mode=guard.verify.mode, tool_audits=[])
    assert [c.verification_status for c in guard.claims] == ["invalid_reference", "unlinked"]
    assert [c["status"] for c in checks] == ["sourced", "unverified"]
    assert checks[0]["issues"] == [{"code": "missing_evidence", "evidence_id": "E3-99"}]
    assert checks[1]["issues"] == [{"code": "no_references"}]
    assert "[E3-99]" not in guard.answer

    ds = [{"id": "E3-1", "raw_text": json.dumps({"rows": [{"sum": 1741.44, "count": 2}]})}]
    guard = guard_answer(TEXT + "[E3-1]。", ds)
    assert guard.claims[0].verification_status == "linked"
    result = check(ds, guard.claims[0], mode="raw")
    assert result["status"] == "unverified"
    assert result["issues"] == [{"code": "no_atomic_facts", "evidence_id": "E3-1"}]


def test_malformed_raw_decimal_does_not_fail_run():
    row = {"id": "E3-1", "seq": 1, "source_tool": "mcp__aktools__get_data",
           "raw_text": '{"name":"index_zh_daily_sina","rows":[{"date":"2026-12-25","close":1e99999999999999999999999999}]}'}
    audit = {"step": 1, "tool": "mcp__aktools__get_data", "status": "ok",
             "args": {"name": "index_zh_daily_sina", "params": {"symbol": "sh000001"}}}
    claim = replace(CLAIM, text="上证指数2026-12-25收盘点位为3557.737点")
    result = check([row], claim, mode="raw", audits=[audit])
    assert result["status"] == "unverified"
    assert result["issues"] == [{"code": "no_atomic_facts", "evidence_id": "E3-1"}]


def test_citation_suffix_and_spaced_year_keep_strict_scope():
    ds = [evidence(FACT)]
    def verify(body):
        guard = guard_answer(body + "[E3-1]。", ds)
        return check(ds, guard.claims[0])
    assert verify("示例甲2024年营业收入为1741.44亿元")["status"] == "unverified"
    assert verify("贵州茅台 2024 年营业收入为 **1741.44 亿元**，引用编号为 ")["status"] == "sourced"
    assert verify("贵州茅台 2023 年营业收入为 1741.44 亿元，引用编号为 ")["status"] == "unverified"
    assert verify("贵州茅台2024年营业收入为1741.44亿元，净利润为12亿元，引用编号为 ")["status"] == "unverified"


def test_unreferenced_matching_fact_cannot_rescue_wrong_reference():
    wrong = evidence({**FACT, "fact_id": "E3-2", "period": "2023年"})
    assert check([evidence(FACT), wrong], replace(CLAIM, evidence_ids=["E3-2"]))["status"] == "unverified"
    assert check([evidence(FACT)], replace(CLAIM, evidence_ids=["E3-2"]))["issues"] == [
        {"code": "missing_evidence", "evidence_id": "E3-2"},
    ]

import json
from dataclasses import replace

import pytest

from tests.offline_claim_guard import guard_answer
from agent_eval.self_verification.claim_checker import check_claims
from agent_eval.self_verification.claim_evidence import Claim

TEXT = "贵州茅台2024年营业收入为1741.44亿元"
from agent_eval.self_verification.fixture import source_evidence, fixture_audits
RUN = "run-claim-fixture"
FACT = dict(entity="贵州茅台", metric="营业收入", period="2024年", value="1741.44", unit="亿元")
CLAIM = Claim("C001", TEXT, ["E3-1"], "linked", [])

def evidence(row, *, ref="E3-1"):
    return source_evidence(RUN, int(ref.split("-")[-1]), turn=3, **row)

def check(evidences, claim=CLAIM, mode="raw", audits=None):
    [result] = check_claims([claim], evidences, tool_audits=fixture_audits(evidences) if audits is None else list(audits), run_id=RUN)
    return result

@pytest.mark.parametrize(("patch", "status", "code", "scope"), [
    ({}, "sourced", None, None),
    ({"value": "1741.45"}, "unverified", "value_mismatch", None),
    ({"value": "174144000000", "unit": "元"}, "sourced", None, None),
    ({"unit": "美元"}, "unverified", "incompatible_unit", None),
    ({"value": "N/A"}, "unverified", "unverifiable_evidence_data", None),
    ({"entity": "五粮液"}, "unverified", "evidence_scope_mismatch", "entity"),
    ({"metric": "净利润"}, "unverified", "evidence_scope_mismatch", "metric"),
    ({"period": "2023年"}, "unverified", "evidence_scope_mismatch", "period"),
    ({"period": "2024-12-31"}, "unverified", "evidence_scope_mismatch", "period"),
    ({"period_label": "2024年度", "period": "2024-12-31"}, "sourced", None, None),
    ({"period_label": "2024年度", "period": "2023-12-31"}, "unverified", "unverifiable_evidence_data", None),
    ({"entity": None}, "unverified", "unverifiable_evidence_data", None),
    ({"metric": None}, "unverified", "unverifiable_evidence_data", None),
    ({"period": None}, "unverified", "unverifiable_evidence_data", None),
    ({"derived_from": ["E3-2"]}, "unverified", "unverifiable_evidence_data", None),
    ({"is_aggregate": True}, "unverified", "unverifiable_evidence_data", None),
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
    b = {**evidence({**FACT, "value": "1742", "unit": "亿元"}, ref="E3-2"),
         "source_url": "https://example.com/other.pdf"}
    ds = [evidence(FACT), b]
    claim = replace(CLAIM, evidence_ids=["E3-1", "E3-2"])
    result = check(ds, claim)
    assert result["status"] == "unverified" and result["matched_evidence_ids"] == []
    [issue] = result["issues"]
    assert issue["code"] == "conflicting_values"
    assert [(f["evidence_id"], f["value"], f["unit"], f["source_url"]) for f in issue["cells"]] == [
        ("E3-1", "1741.44", "亿元", ds[0]["source_url"]),
        ("E3-2", "1742", "亿元", ds[1]["source_url"]),
    ]
    ds[1] = evidence({**FACT, "value":"174144000000", "unit":"元"}, ref="E3-2")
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
    checks = check_claims(guard.claims, ds, tool_audits=fixture_audits(ds), run_id=RUN)
    assert [c.verification_status for c in guard.claims] == ["invalid_reference", "unlinked"]
    assert [c["status"] for c in checks] == ["sourced", "unverified"]
    assert checks[0]["issues"] == [{"code": "missing_evidence", "evidence_id": "E3-99"}]
    assert checks[1]["issues"] == [{"code": "no_references"}]
    assert "[E3-99]" not in guard.answer

    ds = [{"id": "E3-1", "run_id":RUN, "raw_text": json.dumps({"rows": [{"sum": 1741.44, "count": 2}]})}]
    guard = guard_answer(TEXT + "[E3-1]。", ds)
    assert guard.claims[0].verification_status == "linked"
    result = check(ds, guard.claims[0], mode="raw")
    assert result["status"] == "unverified"
    assert result["issues"] == [{"code": "unverifiable_evidence_data", "evidence_id": "E3-1"}]


def test_malformed_raw_decimal_does_not_fail_run():
    row = {"id": "E3-1", "seq": 1, "run_id":RUN, "source_tool": "mcp__aktools__get_data",
           "raw_text": '{"name":"index_zh_daily_sina","rows":[{"date":"2026-12-25","close":1e99999999999999999999999999}]}'}
    audit = {"step": 1, "tool": "mcp__aktools__get_data", "status": "ok",
             "args": {"name": "index_zh_daily_sina", "params": {"symbol": "sh000001"}}}
    claim = replace(CLAIM, text="上证指数2026-12-25收盘点位为3557.737点")
    result = check([row], claim, mode="raw", audits=[audit])
    assert result["status"] == "unverified"
    assert result["issues"] == [{"code": "unverifiable_evidence_data", "evidence_id": "E3-1"}]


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
    wrong = evidence({**FACT, "period": "2023年"}, ref="E3-2")
    assert check([evidence(FACT), wrong], replace(CLAIM, evidence_ids=["E3-2"]))["status"] == "unverified"
    assert check([evidence(FACT)], replace(CLAIM, evidence_ids=["E3-2"]))["issues"] == [
        {"code": "missing_evidence", "evidence_id": "E3-2"},
    ]

def test_same_display_name_different_security_is_ambiguous():
    ds=[evidence({**FACT,"entity_id":"600001"}),evidence({**FACT,"entity_id":"600002"},ref="E3-2")]
    result=check(ds,replace(CLAIM,evidence_ids=["E3-1","E3-2"]))
    assert result["status"]=="unverified"
    assert result["issues"][0]["code"]=="ambiguous_evidence_scope"

def test_annual_and_unit_annotation_requires_consistency():
    ds=[evidence(FACT)]
    assert check(ds,replace(CLAIM,text=TEXT+"（按年报口径，单位：亿元）"))["status"]=="sourced"
    assert check(ds,replace(CLAIM,text=TEXT+"（按年报口径，单位：万元）"))["status"]=="unverified"
    assert check(ds,replace(CLAIM,text=TEXT+"（按季报口径，单位：亿元）"))["status"]=="unverified"
    assert check(ds,replace(CLAIM,text=TEXT+"（另一家公司营收为20亿元）"))["status"]=="unverified"

def test_uncited_contradictory_authorized_original_data_blocks_source_verdict():
    ds=[evidence(FACT),evidence({**FACT,"value":"1742"},ref="E3-2")]
    result=check(ds,CLAIM)
    assert result["status"]=="unverified"
    assert result["issues"][0]["code"]=="conflicting_values"

def test_redundant_conversion_and_annual_annotation_with_real_binding():
    ds=[evidence({**FACT,"value":"12000","unit":"万元"})]
    def checked(body):
        guard=guard_answer(body+"[E3-1]。",ds,run_id=RUN)
        return check_claims(guard.claims,ds,tool_audits=fixture_audits(ds),run_id=RUN)[0]
    assert checked("贵州茅台 2024 年营业收入为 **1.2 亿元**（按年报口径，单位：亿元）")["status"]=="sourced"
    good=checked("贵州茅台 2024 年营业收入为 **12,000 万元**，即 **1.2 亿元**（按 12,000 ÷ 10,000 换算）")
    assert good["status"]=="sourced" and good["extracted"]["unit"]=="亿元" and good["extracted"]["value"]=="1.2"
    for false in ("贵州茅台2024年营业收入为12000万元，即1.3亿元",
                  "贵州茅台2024年营业收入为12000万元，即1.2亿美元",
                  "贵州茅台2024年营业收入为12000万元，即1.2亿元（按12000÷1000换算）",
                  "贵州茅台2024年营业收入为12000万元，即1.2亿元（另有利润5亿元）"):
        assert checked(false)["status"]=="unverified"

def test_schema_like_untrusted_result_without_adapter_attestation_is_unverified():
    e=evidence(FACT);e.pop("source_verification_contract")
    assert check([e])["status"]=="unverified"

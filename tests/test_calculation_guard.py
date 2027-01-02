"""Production math-only guard, with source-authorized receipts and no Claim layer."""
from copy import deepcopy
from uuid import uuid4

import pytest

from agent_eval.self_verification.fixture import source_evidence, ref, fixture_audits
from agent_service.agents.answer_guard import guard_answer, verify_payload
from agent_service.agents.calculation_receipt import EvidenceInputs, create_receipt, KIND, TOOL


def fixture_values(current="120", previous="100", operation="percentage_change", unit="亿元"):
    run = uuid4()
    rows = [source_evidence(run, 1, value=current, unit=unit),
            source_evidence(run, 2, value=previous, unit=unit, period="2023年")]
    receipt = create_receipt(EvidenceInputs(run, rows, fixture_audits(rows)), operation, [ref(r) for r in rows])
    rows.append({"id": "E1-3", "run_id": str(run), "source_tool": TOOL, "seq": 3,
                 "evidence_type": KIND, "calculation_receipt": receipt})
    return run, rows


def guard(text, run, rows, audits=None):
    return guard_answer(text, rows, run_id=run, tool_audits=fixture_audits(rows) if audits is None else audits)


def test_mock_answer_only_calculated_value_is_checked():
    run, rows = fixture_values()
    answer = "某公司2024年营业收入为999亿元[E1-1]。同比增长25%[E1-3]。机构预计增长[E1-2]。"
    result = guard(answer, run, rows)
    assert result.answer == answer
    assert not result.verify.passed and result.answer_quality == "unverified"
    assert result.verify.conflicts == 1 and result.verify.number_count == 0
    [check] = result.calculation_checks
    assert (check["status"], check["actual"], check["expected"]) == ("mismatch", "25", "20")
    assert check["receipt_verified"] is True and check["evidence_id"] == "E1-3"
    assert check["issues"] == [{"code": "calculation_value_mismatch"}]
    payload = verify_payload(result.verify, result.answer, rows, calculation_checks=result.calculation_checks)
    assert "claims" not in payload and "claim_checks" not in payload
    assert payload["calculation_checks"] == result.calculation_checks


@pytest.mark.parametrize("text,status", [
    ("同比增长20%[E1-3]。","recomputed"),
    ("同比 **20.00 %** [E1-3]。","recomputed"),
    ("同比增长20%。[E1-3]","recomputed"),
    ("同比增长25%（E1-3）。","mismatch"),
    ("同比下降20%[E1-3]。","mismatch"),
    ("同比增长20个百分点[E1-3]。","unverified"),
    ("同比增长2 0 %[E1-3]。","unverified"),
    ("同比增长10%-20%[E1-3]。","unverified"),
    ("计算式为1/20%[E1-3]。","unverified"),
    ("计算式为1 ÷ 20%[E1-3]。","unverified"),
    ("同比为1e20%[E1-3]。","unverified"),
    ("同比不超过20%[E1-3]。","unverified"),
    ("同比20%（对比去年10%）[E1-3]。","unverified"),
    ("据计算凭证[E1-3]。","unverified"),
])
def test_calculation_span_conservative(text, status):
    run, rows = fixture_values()
    result = guard(text, run, rows)
    [check] = result.calculation_checks
    assert check["status"] == status
    assert result.verify.passed is (status == "recomputed")


def test_receipt_uses_display_precision_and_explicit_unit_conversion():
    run, rows = fixture_values("175", "100")  # 75 percent
    assert guard("同比75.0%[E1-3]。", run, rows).calculation_checks[0]["status"] == "recomputed"
    run, rows = fixture_values("1.2345", "1", "subtract", "亿元")
    assert guard("差额2345万元[E1-3]。", run, rows).calculation_checks[0]["status"] == "recomputed"
    assert guard("差额0.23亿元[E1-3]。", run, rows).calculation_checks[0]["status"] == "recomputed"
    assert guard("差额0.24亿元[E1-3]。", run, rows).calculation_checks[0]["status"] == "mismatch"
    assert guard("差额0.2345亿美元[E1-3]。", run, rows).calculation_checks[0]["status"] == "unverified"


def test_multiple_citations_and_repeated_receipt_occurrences():
    run, rows = fixture_values()
    result = guard("收入120亿元[E1-1]，同比20%[E1-3]。另处同比25%[E1-3]。", run, rows)
    assert [c["status"] for c in result.calculation_checks] == ["recomputed", "mismatch"]
    assert guard("同比20%[E1-1][E1-3]。", run, rows).calculation_checks[0]["status"] == "recomputed"
    assert guard("原文120亿元[E1-1]。\n`25%[E1-3]` 仅为代码。", run, rows).calculation_checks == []


@pytest.mark.parametrize("field", ["input_hash","output","operation","expression","input_evidence_ids"])
def test_invalid_receipt_citation_removed_and_diagnosed(field):
    run, rows = fixture_values()
    rows[-1]["calculation_receipt"][field] = "tampered"
    result = guard("同比20%[E1-3]。收入120亿元[E1-1]。", run, rows)
    [check] = result.calculation_checks
    assert check["status"] == "invalid_receipt" and check["receipt_verified"] is False
    assert "E1-3" in result.verify.removed_citation_ids and "E1-3" not in result.answer
    assert "E1-1" in result.answer and not result.verify.passed


def test_missing_audit_cross_run_and_no_receipt():
    run, rows = fixture_values()
    result = guard("同比20%[E1-3]。", run, rows, audits=fixture_audits(rows[:-1]))
    assert result.calculation_checks[0]["status"] == "invalid_receipt"
    result = guard("同比20%[E1-3]。", uuid4(), rows)
    assert result.calculation_checks == [] and "E1-3" in result.verify.removed_citation_ids
    result = guard("同比999%[E1-1]。", run, rows[:-1])
    assert result.calculation_checks == [] and result.answer_quality == "normal"
    assert "unverified_number" not in [i["code"] for i in result.quality_issues]


def test_matching_one_of_conflicting_receipts_is_not_verified():
    run = uuid4()
    rows = [source_evidence(run, 1, entity="甲", value="10", weights={"w1":"1", "w2":"1"}),
            source_evidence(run, 2, entity="乙", value="30", weights={"w1":"1", "w2":"3"})]
    index = EvidenceInputs(run, rows, fixture_audits(rows))
    for n, weights in [(3, "w1"), (4, "w2")]:
        receipt = create_receipt(index, "weighted_mean", [ref(r) for r in rows[:2]],
                                 [ref(r, weights) for r in rows[:2]])
        rows.append({"id": f"E1-{n}", "run_id": str(run), "source_tool": TOOL,
                     "evidence_type": KIND, "seq":n, "calculation_receipt":receipt})
    result = guard("加权平均为20亿元[E1-3]。", run, rows)
    [check] = result.calculation_checks
    assert check["status"] == "conflict" and len(check["issues"][0]["receipts"]) == 2


def test_arithmetic_warning_retained_without_any_receipt():
    result = guard_answer("100亿元+20亿元=125亿元。", [])
    assert result.calculation_checks == []
    assert result.verify.conflicts == 1 and not result.verify.passed
    assert "120亿元" in result.answer

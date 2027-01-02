from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest

from tests.offline_claim_guard import guard_answer
from agent_service.agents.calculation_receipt import (
    EvidenceInputs, CalculationError, KIND, TOOL, create_receipt, verify_receipt,
)
from agent_eval.self_verification.claim_checker import check_claims
from packages.citations import build_citation_support


from agent_eval.self_verification.fixture import source_evidence, ref, fixture_audits

def fact(run, seq, **kwargs):
    return source_evidence(run, seq, **kwargs)

def index_for(run, rows):
    return EvidenceInputs(run, rows, fixture_audits(rows))

def receipt_evidence(run, receipt, seq=3):
    return {"id": f"E1-{seq}", "seq": seq, "run_id": str(run), "source_tool": TOOL, "evidence_type": KIND,
            "source_title": "非原始凭证", "calculation_receipt": receipt, "facts": []}


def test_equal_and_weighted_mean_sum_ten_stocks():
    run = uuid4()
    rows = [fact(run, i, entity=f"示例股{i}", value=str(i), weights={"w":str(i)}) for i in range(1, 11)]
    index = index_for(run, rows)
    refs = [ref(row) for row in rows]
    mean = create_receipt(index, "mean", refs)
    assert mean["output"] == "5.5" and mean["output_unit"] == "亿元"
    assert create_receipt(index, "sum", refs)["output"] == "55"
    weighted = create_receipt(index, "weighted_mean", refs, [ref(row,"w") for row in rows])
    assert weighted["output"] == "7"
    assert weighted["input_evidence_ids"] == [r["id"] for r in rows]
    assert [w["field_path"] for w in weighted["weights"]] == ["data.rows.w"] * 10
    assert weighted["inputs"][-1]["source"]["source_url"].endswith("/10")
    assert verify_receipt(weighted, index)
    assert mean["receipt_id"] != weighted["receipt_id"]


@pytest.mark.parametrize(("op", "answer", "unit"), [
    ("add", "22", "亿元"), ("subtract", "18", "亿元"), ("multiply", "40", "亿元×亿元"),
    ("divide", "10", "倍"),
])
def test_binary_operations(op, answer, unit):
    run = uuid4()
    rows = [fact(run, 1), fact(run, 2, metric="净利润", value="2")]
    receipt = create_receipt(index_for(run, rows), op, [ref(r) for r in rows])
    assert (receipt["output"], receipt["output_unit"]) == (answer, unit)


def test_explicit_quarter_over_quarter_is_adjacent_and_replayable():
    run = uuid4()
    rows = [fact(run, 1, period="2024Q1", value="15"), fact(run, 2, period="2023Q4", value="10"),
            fact(run, 3, period="2023Q1", value="12")]
    index = index_for(run, rows)
    receipt = create_receipt(index, "percentage_change", [ref(r) for r in rows[:2]],
                             comparison="quarter_over_quarter")
    assert receipt["output"] == "50" and verify_receipt(receipt, index)
    assert receipt["scope"]["claim_prefix"] == "贵州茅台2024Q1营业收入环比变动为"
    assert not verify_receipt({k: v for k, v in receipt.items() if k != "comparison"}, index)
    with pytest.raises(CalculationError, match="not_comparable_quarter"):
        create_receipt(index, "percentage_change", [ref(rows[0]), ref(rows[2])],
                       comparison="quarter_over_quarter")
    ev = rows + [receipt_evidence(run, receipt, 4)]
    def verify(text):
        guard = guard_answer(text + "[E1-4]。", ev)
        return check_claims(guard.claims, ev, tool_audits=fixture_audits(ev), run_id=run)[0]
    assert verify("贵州茅台 2024Q1 营业收入环比变动为 **50 %**")["status"] == "recomputed"
    assert verify("贵州茅台 2024Q1 营业收入环比变动为 5 0 %")["status"] == "unverified"


def test_yoy_and_decimal_rounding():
    run = uuid4()
    rows = [fact(run, 1, value="5"), fact(run, 2, period="2023年", value="3")]
    index = index_for(run, rows)
    receipt = create_receipt(index, "percentage_change", [ref(r) for r in rows])
    assert receipt["output"] == "66.66666667" and receipt["output_unit"] == "%"
    assert receipt["rounding"] == "ROUND_HALF_EVEN" and receipt["scale"] == 8
    rows = [fact(run, 1, value="1.234567885"), fact(run, 2, value="1", metric="净利润")]
    assert create_receipt(index_for(run, rows), "divide", [ref(r) for r in rows])["output"] == "1.23456788"


@pytest.mark.parametrize(("op", "fields", "code"), [
    ("add", {"entity": "其他公司"}, "mixed_entity"),
    ("add", {"period": "2023年"}, "mixed_periods"),
    ("add", {"unit": "美元"}, "mixed_units"),
    ("add", {"scope": "母公司"}, "mixed_scope"),
    ("add", {"metric": "板块平均涨幅"}, "evidence_input"),
    ("add", {"metric": "average_close"}, "evidence_input"),
    ("add", {"is_aggregate": True}, "evidence_input"),
    ("add", {"derived_from": ["E1-8"]}, "evidence_input"),
    ("divide", {"value": "0"}, "division_by_zero"),
    ("percentage_change", {"period": "2022年"}, "not_comparable_year_over_year"),
])
def test_reject_incompatible_and_nonatomic(op, fields, code):
    run = uuid4()
    rows = [fact(run, 1), fact(run, 2, **({"metric": "净利润"} | fields))]
    with pytest.raises(CalculationError, match=code):
        create_receipt(index_for(run, rows), op, [ref(r) for r in rows])


def test_run_and_reference_provenance():
    run = uuid4()
    a, b = fact(run, 1), fact(uuid4(), 2, metric="净利润")
    with pytest.raises(CalculationError, match="evidence_input"):
        create_receipt(index_for(run, [a, b]), "add", [ref(a), ref(b)])
    b["run_id"] = str(run)
    with pytest.raises(CalculationError, match="evidence_input"):
        create_receipt(index_for(run, [a, b]), "add", [ref(a), {**ref(b), "row_index": 90}])
    idx = index_for(run, [a, b])
    receipt = create_receipt(idx, "add", [ref(a), ref(b)])
    assert not verify_receipt(receipt, index_for(uuid4(), [a, b]))
    assert not verify_receipt(receipt, index_for(run, [a]))
    newer = uuid4()
    same_refs = [{**row, "run_id": str(newer)} for row in (a, b)]
    assert not verify_receipt({**receipt, "run_id": str(newer)}, index_for(newer, same_refs))


@pytest.mark.parametrize("field", ["inputs", "expression", "output", "input_hash", "scope", "tool_version"])
def test_tampered_receipt_is_rejected(field):
    run = uuid4()
    rows = [fact(run, 1), fact(run, 2, metric="净利润")]
    idx = index_for(run, rows)
    receipt = create_receipt(idx, "add", [ref(r) for r in rows])
    assert verify_receipt(receipt, idx)
    forged = deepcopy(receipt)
    if field == "inputs":
        forged["inputs"][0]["value"] = "123"
    else:
        forged[field] = "invalid"
    assert not verify_receipt(forged, idx)


def test_claim_recomputed_is_independent_of_binding_and_requires_scope_and_proof():
    run = uuid4()
    rows = [fact(run, 1, value="30"), fact(run, 2, period="2023年", value="20")]
    receipt = create_receipt(index_for(run, rows), "percentage_change", [ref(r) for r in rows])
    rows.append(receipt_evidence(run, receipt))
    text = "贵州茅台2024年营业收入同比变动为50%"
    guard = guard_answer(text + "[E1-3]。", rows)
    check = lambda claims, es=rows: check_claims(claims, es, tool_audits=fixture_audits(es), run_id=run)[0]
    assert guard.claims[0].verification_status == "linked"
    assert check(guard.claims)["status"] == "recomputed"
    assert build_citation_support(guard.answer, rows)[0]["independent_sources"] == 0
    for bad in (text.replace("50%", "49%"), text.replace("2024", "2025"), text.replace("%", "个百分点")):
        assert check([replace(guard.claims[0], text=bad)])["status"] == "unverified"
    assert check([replace(guard.claims[0], evidence_ids=["E1-1"])])["issues"][0]["code"] == "calculation_receipt_missing"
    # A contradictory original value blocks replay even if not separately cited.
    assert check(guard.claims, rows + [fact(run, 4, value="310000", unit="万元")])["issues"][0]["code"] == "invalid_calculation_receipt"
    assert check(guard.claims, rows + [fact(run, 4, value="300000", unit="万元")])["status"] == "recomputed"


@pytest.mark.asyncio
async def test_receipt_uses_evidence_namespace_and_failed_tool_keeps_no_receipt():
    from types import SimpleNamespace

    from agentscope.message import ToolResultState
    from agent_service.agents.evidence_collector import EvidenceCollector, ToolOutcome
    from agent_service.tools.tool.calculation import calculate

    run = uuid4()
    collector = EvidenceCollector(1, run)
    ctx = SimpleNamespace(run=SimpleNamespace(run_id=run), collector=collector, settings=SimpleNamespace())
    for n, (metric, value) in enumerate([("营业收入", "20"), ("净利润", "0")], start=1):
        row = fact(run, n, metric=metric, value=value, tool="test_data")
        collector.add_outcome("test_data", {"metric": metric},
                              ToolOutcome("ok", row, None, 0, False, "", []), channel="ifind")
    refs = [ref(row) for row in collector.public_evidences()]
    failed = await calculate(ctx, "divide", refs)
    assert failed.state == ToolResultState.ERROR and "division_by_zero" in failed.content[0].text
    assert len(collector.public_evidences()) == 2
    added = await calculate(ctx, "add", refs)
    ds = collector.public_evidences()
    receipt = ds[-1]["calculation_receipt"]
    assert ds[-1]["evidence_type"] == KIND and "facts" not in ds[-1]
    text = receipt["scope"]["claim_prefix"] + "20亿元" + f"[{ds[-1]['id']}]。"
    assert text in added.content[0].text
    guarded = guard_answer(text, ds, run_id=run)
    assert guarded.verify.mode == "raw" and guarded.claims[0].verification_status == "linked"
    [result] = check_claims(guarded.claims, ds, tool_audits=collector.audits(), run_id=run)
    assert result["status"] == "recomputed"
    with pytest.raises(CalculationError, match="evidence_input"):
        create_receipt(index_for(run, ds), "add", [refs[0], ref(ds[-1])])


def test_conflicting_receipts_for_same_scope_never_pick_one():
    run = uuid4()
    rows = [fact(run, 1, entity="甲", value="10", weights={"w1":"1","w2":"1"}), fact(run, 2, entity="乙", value="30", weights={"w1":"1","w2":"3"})]
    idx = index_for(run, rows)
    a = create_receipt(idx, "weighted_mean", [ref(r) for r in rows], [ref(r,"w1") for r in rows])
    b = create_receipt(idx, "weighted_mean", [ref(r) for r in rows], [ref(r,"w2") for r in rows])
    rows += [receipt_evidence(run, a), receipt_evidence(run, b, 4)]
    guard = guard_answer("甲、乙2024年营业收入加权平均为20亿元[E1-3]。", rows)
    [result] = check_claims(guard.claims, rows, tool_audits=fixture_audits(rows), run_id=run)
    assert result["status"] == "unverified"
    assert result["issues"][0]["code"] == "conflicting_calculations"

def test_source_value_changed_even_with_old_receipt_snapshot_and_hash_rejects():
    import json, hashlib
    run = uuid4()
    rows = [fact(run, 1), fact(run, 2, metric="净利润", value="2")]
    audits = fixture_audits(rows)
    receipt = create_receipt(EvidenceInputs(run, rows, audits), "add", [ref(r) for r in rows])
    changed = deepcopy(rows)
    raw = json.loads(changed[0]["source_raw_json"])
    raw["data"]["rows"][0]["value"] = "999"
    changed[0]["source_raw_json"] = json.dumps(raw, ensure_ascii=False)
    changed[0]["source_snapshot_sha256"] = hashlib.sha256(changed[0]["source_raw_json"].encode()).hexdigest()
    assert not verify_receipt(receipt, EvidenceInputs(run, changed, audits))
    assert not verify_receipt(receipt, index_for(run, changed))
    assert not verify_receipt(receipt, EvidenceInputs(run, rows, []))
    with pytest.raises(CalculationError, match="evidence_input"):
        create_receipt(EvidenceInputs(run, rows, [{**a, "status":"failed"} for a in audits]), "add", [ref(r) for r in rows])
    with pytest.raises(CalculationError, match="evidence_input"):
        create_receipt(index_for(run, rows), "add", [ref(rows[0],"missing"), ref(rows[1])])

def test_no_model_supplied_weights_or_values():
    run = uuid4()
    rows = [fact(run, 1, entity="甲"), fact(run, 2, entity="乙")]
    idx = index_for(run, rows)
    with pytest.raises(CalculationError, match="invalid_reference"):
        create_receipt(idx, "weighted_mean", [ref(r) for r in rows], ["1", "3"])
    with pytest.raises(CalculationError, match="invalid_reference"):
        create_receipt(idx, "mean", [{**ref(rows[0]), "value":"1"}, ref(rows[1])])

def test_same_name_different_code_never_combines_in_pair():
    run=uuid4()
    rows=[fact(run,1,entity="同名",entity_id="600001",value="20"),
          fact(run,2,entity="同名",entity_id="600002",metric="净利润",value="5")]
    with pytest.raises(CalculationError,match="mixed_entity"):
        create_receipt(index_for(run,rows),"divide",[ref(r) for r in rows])

def test_calculation_receipt_needs_its_own_success_audit():
    from agent_service.agents.calculation_receipt import valid_receipt_evidences
    run=uuid4()
    rows=[fact(run,1,value="30"),fact(run,2,value="20",period="2023年")]
    receipt=create_receipt(index_for(run,rows),"percentage_change",[ref(r) for r in rows])
    derived=receipt_evidence(run,receipt)
    assert valid_receipt_evidences(run,rows+[derived],fixture_audits(rows))==[]
    assert valid_receipt_evidences(run,rows+[derived],fixture_audits(rows+[derived]))==[derived]

def test_redundant_annotations_are_verified_only_if_identical():
    run=uuid4()
    rows=[fact(run,1,value="15"),fact(run,2,value="10",period="2023年")]
    receipt=create_receipt(index_for(run,rows),"percentage_change",[ref(r) for r in rows])
    ds=[*rows,receipt_evidence(run,receipt)]
    def status(body):
        g=guard_answer(body+"[E1-3]。",ds)
        return check_claims(g.claims,ds,tool_audits=fixture_audits(ds),run_id=run)[0]["status"]
    assert status("贵州茅台2024年营业收入同比变动为+50%（即增长50%）")=="recomputed"
    assert status("贵州茅台2024年营业收入同比变动为+50%（即增长49%）")=="unverified"
    assert status("贵州茅台2024年营业收入同比变动为+50%（即下降50%）")=="unverified"
    assert status("贵州茅台2024年营业收入同比变动为+50%（新订单100亿）")=="unverified"


def test_mean_annotation_and_weight_specific_conflict():
    run=uuid4()
    rows=[fact(run,1,entity="甲",value="10",weights={"w1":"1","w2":"1"}),
          fact(run,2,entity="乙",value="30",weights={"w1":"1","w2":"3"})]
    idx=index_for(run,rows)
    mean=create_receipt(idx,"mean",[ref(r) for r in rows])
    ds=rows+[receipt_evidence(run,mean)]
    guard=guard_answer("甲、乙2024年营业收入（等权）平均为20亿元[E1-3]。",ds)
    assert check_claims(guard.claims,ds,tool_audits=fixture_audits(ds),run_id=run)[0]["status"]=="recomputed"
    a=create_receipt(idx,"weighted_mean",[ref(r) for r in rows],[ref(r,"w1") for r in rows])
    b=create_receipt(idx,"weighted_mean",[ref(r) for r in rows],[ref(r,"w2") for r in rows])
    ds=rows+[receipt_evidence(run,a),receipt_evidence(run,b,4)]
    guard=guard_answer("甲、乙2024年营业收入按1:3加权平均为25亿元[E1-4]。",ds)
    [check]=check_claims(guard.claims,ds,tool_audits=fixture_audits(ds),run_id=run)
    assert check["status"]=="unverified" and check["issues"][0]["code"]=="conflicting_calculations"


@pytest.mark.asyncio
async def test_untyped_evidence_blocks_calculator_until_new_authorized_source():
    import json
    from types import SimpleNamespace
    from agent_service.agents.evidence_collector import EvidenceCollector, ToolOutcome
    from agent_service.tools.tool.calculation import calculate, CalculationAvailabilityMiddleware
    from agentscope.message import ToolResultState
    run=uuid4()
    collector=EvidenceCollector(1,run)
    ctx=SimpleNamespace(run=SimpleNamespace(run_id=run),collector=collector)
    # Real-looking but untyped raw reference must not become a receipt.
    unknown=fact(run,1,value="30",tool="test_data")
    unknown.pop("source_verification_contract")
    collector.add_outcome("test_data",{"scope":"untyped"},ToolOutcome("ok",unknown,None,0,False,"",[]),channel="calculation")
    row=collector.public_evidences()[0]
    refs=[ref(row),{**ref(row),"row_index":1}]
    mw=CalculationAvailabilityMiddleware(ctx)
    schemas=[{"type":"function","function":{"name":"calculate_evidence"}},
             {"type":"function","function":{"name":"get_data"}}]
    async def next_handler(**kw):return kw
    assert [t["function"]["name"] for t in (await mw.on_model_call(None,{"tools":schemas},next_handler))["tools"]]==["get_data"]
    fail=await calculate(ctx,"percentage_change",refs)
    body=json.loads(fail.content[0].text)
    assert fail.state==ToolResultState.ERROR and body["reason"]=="source_contract_unavailable"
    assert body["retryable"] is False and body["recoverable_by"]=="new_verified_evidence"
    assert [t["function"]["name"] for t in (await mw.on_model_call(None,{"tools":schemas},next_handler))["tools"]]==["get_data"]
    # A stale/manual call cannot mint a receipt or reset the guard.
    failed_again=await calculate(ctx,"divide",refs)
    assert json.loads(failed_again.content[0].text)["retryable"] is False
    assert len(collector.public_evidences())==1
    # New untyped evidence is not sufficient to reopen the calculator.
    other=fact(run,2,tool="test_data")
    other.pop("source_verification_contract")
    collector.add_outcome("test_data",{"scope":"still-untyped"},ToolOutcome("ok",other,None,0,False,"",[]),channel="calculation")
    assert len((await mw.on_model_call(None,{"tools":schemas},next_handler))["tools"])==1
    # New authorized numeric source opens the tool again; it can compute.
    for n,period,value in [(3,"2024年","30"),(4,"2023年","20")]:
        ev=fact(run,n,period=period,value=value,tool="test_data")
        collector.add_outcome("test_data",{"period":period},ToolOutcome("ok",ev,None,0,False,"",[]),channel="calculation")
    assert len((await mw.on_model_call(None,{"tools":schemas},next_handler))["tools"])==2
    meaningful=[ref(x) for x in collector.public_evidences()[-2:]]
    ok=await calculate(ctx,"percentage_change",meaningful)
    assert ok.state==ToolResultState.SUCCESS
    assert collector.public_evidences()[-1]["calculation_receipt"]["output"]=="50"
    # No shared mutation across unrelated Run contexts.
    other_ctx=SimpleNamespace(run=SimpleNamespace(run_id=uuid4()),collector=EvidenceCollector(1,uuid4()))
    assert len((await CalculationAvailabilityMiddleware(other_ctx).on_model_call(None,{"tools":schemas},next_handler))["tools"])==1


@pytest.mark.asyncio
async def test_wrong_reference_can_be_corrected_once_then_blocked_without_mutating_schemas():
    import json
    from types import SimpleNamespace
    from agent_service.agents.evidence_collector import EvidenceCollector, ToolOutcome
    from agent_service.tools.tool.calculation import calculate, CalculationAvailabilityMiddleware
    from agentscope.message import ToolResultState
    run=uuid4()
    collector=EvidenceCollector(1,run)
    ctx=SimpleNamespace(run=SimpleNamespace(run_id=run),collector=collector)
    for n,period,value in [(1,"2024年","30"),(2,"2023年","20")]:
        ev=fact(run,n,period=period,value=value,tool="test_data")
        collector.add_outcome("test_data",{"period":period},ToolOutcome("ok",ev,None,0,False,"",[]),channel="calculation")
    good=[ref(x) for x in collector.public_evidences()]
    bad=[{**good[0],"field_path":"wrong"},good[1]]
    fail=await calculate(ctx,"percentage_change",bad)
    body=json.loads(fail.content[0].text)
    assert body["retryable"] and body["available_inputs"]
    # Corrected operation is permitted and resets the consecutive failure count.
    ok=await calculate(ctx,"percentage_change",good)
    assert ok.state==ToolResultState.SUCCESS
    assert json.loads((await calculate(ctx,"percentage_change",bad)).content[0].text)["retryable"]
    assert not json.loads((await calculate(ctx,"percentage_change",bad)).content[0].text)["retryable"]
    schemas=[{"function":{"name":"calculate_evidence"}},{"function":{"name":"get_data"}}]
    async def next_handler(**kw): return kw
    out=await CalculationAvailabilityMiddleware(ctx).on_model_call(None,{"tools":schemas},next_handler)
    assert [x["function"]["name"] for x in out["tools"]]==["get_data"]
    assert len(schemas)==2


@pytest.mark.asyncio
async def test_tool_accepts_exact_column_without_prefix_and_preserves_receipt_path():
    from types import SimpleNamespace
    from agentscope.message import ToolResultState
    from agent_service.agents.evidence_collector import EvidenceCollector, ToolOutcome
    from agent_service.tools.tool.calculation import calculate, CalculationAvailabilityMiddleware
    run=uuid4()
    collector=EvidenceCollector(1,run)
    ctx=SimpleNamespace(run=SimpleNamespace(run_id=run),collector=collector)
    mw=CalculationAvailabilityMiddleware(ctx)
    schemas=[{"function":{"name":"calculate_evidence"}},{"function":{"name":"get_data"}}]
    async def next_handler(**kw):return kw
    assert len((await mw.on_model_call(None,{"tools":schemas},next_handler))["tools"])==1
    for n,period,value in [(1,"2024年","30"),(2,"2023年","20")]:
        ev=fact(run,n,period=period,value=value,tool="test_data")
        collector.add_outcome("test_data",{"period":period},ToolOutcome("ok",ev,None,0,False,"",[]),channel="calculation")
        assert len((await mw.on_model_call(None,{"tools":schemas},next_handler))["tools"])==n
    refs=[{**ref(x),"field_path":"value"} for x in collector.public_evidences()]
    ok=await calculate(ctx,"percentage_change",refs)
    assert ok.state==ToolResultState.SUCCESS
    receipt=collector.public_evidences()[-1]["calculation_receipt"]
    assert receipt["output"]=="50"
    assert [x["field_path"] for x in receipt["inputs"]]==["data.rows.value"]*2
    assert verify_receipt(receipt,EvidenceInputs(run,collector.public_evidences(),collector.audits()))
    # Bare names are exact columns, not path expressions; no untyped cells can enter.
    for candidate in ("../value", "data.rows[0].value", "unknown"):
        bad=await calculate(ctx,"percentage_change",[{**refs[0],"field_path":candidate},refs[1]])
        assert bad.state==ToolResultState.ERROR
    assert len(schemas)==2

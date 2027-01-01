import json
import pytest
from agent_eval.dynamic_tools.script_eval import percentile_reference_diagnostic

CASE={"fixture_interface":"stock_value_em","fixture_params":{"symbol":"688981"},
      "fixture_rows":[{"数据日期":"2024-06-03","PE(TTM)":10},{"数据日期":"2024-06-04","PE(TTM)":30},{"数据日期":"2024-06-05","PE(TTM)":20}],
      "derived_percentile":"66.67"}

def evidence(eid,rows,symbol="688981"):
    return {"id":eid,"source_interface":"stock_value_em","source_raw_json":json.dumps(
        {"meta":{"interface":"stock_value_em","parameters":{"symbol":symbol}},"data":{"rows":rows}})}

def test_valid_nonfirst_citation_requires_complete_sample_and_dedups_days():
    es=[evidence("E1-1",CASE["fixture_rows"]),evidence("E1-2",CASE["fixture_rows"])]
    d=percentile_reference_diagnostic(CASE,es,"分位数为66.67% [E1-2]。")
    assert d=={"value":"66.67","cited_complete":True,"issues":[],"evidence_ids":["E1-2"]}

@pytest.mark.parametrize("wrong",["partial","wrong_subject","conflict","uncited"])
def test_invalid_or_incomplete_cited_source_not_accepted(wrong):
    source=CASE["fixture_rows"]
    es=[evidence("E1-1",source)]
    other=source[-1:] if wrong=="partial" else source
    if wrong=="conflict":other=[dict(source[-1],**{"PE(TTM)":21})]
    es.append(evidence("E1-2",other,symbol="600519" if wrong=="wrong_subject" else "688981"))
    answer="分位数为66.67%。" if wrong=="uncited" else "分位数为66.67% [E1-2]。"
    d=percentile_reference_diagnostic(CASE,es,answer)
    assert not d["cited_complete"]
    if wrong=="conflict":assert d["value"] is None and d["issues"]==["conflicting_sample"]

def test_split_pages_collectively_support_derived_citation():
    es=[evidence("E1-1",CASE["fixture_rows"][:2]),evidence("E1-2",CASE["fixture_rows"][2:])]
    assert percentile_reference_diagnostic(CASE,es,"分位数为66.67% [E1-1][E1-2]。")["cited_complete"]

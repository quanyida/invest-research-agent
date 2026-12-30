"""Evaluate the timing of exact returned evidence, not any same-named success."""
import json
from pathlib import Path

from agent_eval.dynamic_tools.tool_discovery_eval import assess, cases, matched_audit_ends, metrics


def audit(step, symbol, **extra):
    return {"step":step, "tool":"stock_zh_a_hist_em", "status":"ok",
            "args":{"symbol":symbol}, **extra}


def end(**extra):
    return {"event":"tool_end", "tool":"stock_zh_a_hist_em", "status":"ok", **extra}


def test_legacy_requires_ordered_complete_match_and_agreeing_args():
    one, two = audit(1,"600519"), audit(2,"000001")
    assert matched_audit_ends([end(),end()], [one,two]) == [(0,one),(1,two)]
    assert matched_audit_ends([end()], [one,two]) == []
    assert matched_audit_ends([end(args=two["args"]),end(args=one["args"])], [one,two]) == []
    assert matched_audit_ends([end(),end()], [two,one]) == []


def test_explicit_steps_and_tool_ids_support_concurrent_out_of_order_completion():
    one, two = audit(1,"600519",tool_call_id="alpha"), audit(2,"000001",tool_call_id="beta")
    assert matched_audit_ends([end(step=2),end(tool_call_id="alpha")],[one,two]) == [(0,two),(1,one)]
    assert matched_audit_ends([end(step=2,tool_call_id="alpha")],[one,two]) == []
    assert matched_audit_ends([end(step=1),end(step=1)],[one,two]) == []
    assert matched_audit_ends([end(step=1,args=two["args"])],[one,two]) == []


def sample(evidence_id="E5-1", audit_evidence=None, *, same_round=False):
    spec=cases()[0]
    n=spec["needs"][0]
    actual={"step":1,"tool":n["correct_interface"],"status":"ok","args":n["params"]}
    if audit_evidence is not None:
        actual["evidence_ids"]=audit_evidence
    row={"id":spec["id"],"status":"done","rounds":[],"audits":[actual],
         "facts":[{"name":n["correct_interface"],"data_satisfied":True,"successful":True,
                   "evidence_ids":[evidence_id],"matched_rows":[{"evidence_id":evidence_id,
                   "data":{**n["labels"],n["field"]:n["value"]}}]}],
         "discovery_trace":[{"phase":"extension","query":"same","tool_call_id":"d1",
                             "active_before":[],"added":[],"official_lookups":[]}],
         "timeline":[{"event":"tool_end","tool":actual["tool"],"status":"ok","step":1,"round":1},
                     {"event":"tool_start","tool":"discover_financial_tools","tool_call_id":"d1",
                      "round":1 if same_round else 2}]}
    return row,spec


def test_own_evidence_and_completed_earlier_round_are_required():
    for item, expected in ((sample(),True),(sample("E5-2"),False),
                           (sample("E5-2",["E5-2"]),True),
                           (sample("E5-2",["E5-1"]),False),(sample(same_round=True),False)):
        row,spec=item
        assert assess(row,spec)["runtime_calls"][0]["confirmed_unnecessary"] is expected
    row,spec=sample()
    row["facts"][0]["matched_rows"][0]["data"][spec["needs"][0]["field"]]=-1
    assert assess(row,spec)["runtime_calls"][0]["confirmed_unnecessary"] is False


def test_discovery_start_matches_by_id_instead_of_index():
    row,spec=sample()
    row["timeline"].insert(0,{"event":"tool_start","tool":"discover_financial_tools","tool_call_id":"other","round":1})
    assert assess(row,spec)["runtime_calls"][0]["confirmed_unnecessary"] is True
    row["timeline"][-1]["tool_call_id"]="missing"
    assert assess(row,spec)["runtime_calls"][0]["confirmed_unnecessary"] is False


def test_old_14_runtime_calls_keep_the_original_artifact_and_verified_counts():
    root=Path(__file__).resolve().parents[1]
    specs={s["id"]:s for s in cases()}
    runs=[json.loads(line) for line in (root/"docs/selector-eval/coverage-C.jsonl").read_text("utf8").splitlines()]
    report=metrics([assess(run,specs[run["id"]]) for run in runs])
    assert report["data_satisfaction"] == [60,60]
    assert report["ineffective_discovery"] == [14,14]
    assert report["confirmed_unnecessary"] == [12,14]

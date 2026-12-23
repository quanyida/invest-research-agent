import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from prepare import EXPECTED_LOCK, EXPECTED_MODEL, assemble, prepare
from report import build, registered_refs

from agent_eval.memory.summary_cases import load_suite


def http(q,arm="off",answer="14"):
    return {"case_id":q,"arm":arm,"repetition":1,"actual_model":EXPECTED_MODEL,
            "run_status":"done","status":"done","answer":answer,"elapsed_ms":12,
            "id_map":{"fixture":"mapped"}}


def wire(q,n,arm="off",**fields):
    return {"case_id":q,"arm":arm,"repetition":1,"settings":{"model":EXPECTED_MODEL,
            "enable_thinking":arm=="on","temperature":.2,"max_tokens":8192},
            "request_no":n,"status":200,"returned_reasoning":arm=="on",
            "elapsed_ms":8,"usage":{"prompt_tokens":9,"completion_tokens":3,
                     "completion_tokens_details":{"reasoning_tokens":2 if arm=="on" else 0}},**fields}


def test_join_uses_final_http_answer_and_remaps_only_observed_original_ids():
    sent={"id":"abc","tool":"search_conversation_messages","arguments":"{}"}
    result={"tool_call_id":"abc","output":json.dumps({"items":[{"id":"mapped","role":"user","content":"fixture"}]})}
    row=assemble(http("Q03"),[wire("Q03",3,tool_results=[result],answer="not public final"),
                             wire("Q03",2,tool_calls=[sent])])
    assert row["answer"]=="14"
    assert row["tool_calls"][0]["observed_by_model"]
    assert json.loads(row["tool_calls"][0]["output"])["items"][0]["id"]=="fixture"
    assert json.loads(row["tool_calls"][0]["raw_wire_output"])["items"][0]["id"]=="mapped"
    assert row["model_calls"][0]["usage"]["thinking_tokens"]==0
    assert row["model_calls"][0]["usage"]["cost"] is None


def test_partial_report_excludes_missing_gold_cases_from_denominator_and_explicitly_na(tmp_path):
    raw=tmp_path/"raw"
    raw.mkdir()
    regs=registered_refs(load_suite())
    manifests={"model":EXPECTED_MODEL,"locked":EXPECTED_LOCK,"matched_l1":10,
               "fixture_sha256":{"cases.jsonl":"fixture"},"provider_host":"fixture.invalid"}
    (raw/"run-manifest.json").write_text(json.dumps(manifests),"utf8")
    def write(name,rows):
        (raw/name).write_text("\n".join(map(json.dumps,rows))+"\n","utf8")
    write("http-runs.jsonl",[http("N01"),http("N01","on")])
    write("gateway-off.jsonl",[wire("N01",1)])
    write("gateway-on.jsonl",[wire("N01",2,"on")])
    out=tmp_path/"captures"
    prepare(raw,out,{"model":EXPECTED_MODEL,"gate_passed":True})
    report=build(json.loads((out/"off-1.json").read_text("utf8")),
                 json.loads((out/"on-1.json").read_text("utf8")))
    assert not report["coverage"]["complete_primary_pairs"]
    assert report["coverage"]["primary_pairs"]==1
    assert report["arms"]["on"]["tool_selection"]=={"pass":1,"fail":0,"unknown":0,"rate":1.0}
    assert report["arms"]["on"]["final_answer"]["rate"] is None
    assert report["arms"]["on"]["quality_audits"]["unsupported_claim"]["rate"] is None
    assert report["arms"]["on"]["efficiency"]["thinking_tokens"]["value"]==2
    assert regs

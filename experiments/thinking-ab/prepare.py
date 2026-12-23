"""Normalize real HTTP + gateway observations; keep original trace logs separate."""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path

from report import ROOT

EXPECTED_MODEL = "deepseek/deepseek-v4.1-flash-1214"
EXPECTED_LOCK = {"LLM_TEMPERATURE":"0.2","LLM_CONTEXT_SIZE":"278528",
                 "CONTEXT_COMPRESSION_THRESHOLD":"0.90","LLM_MAX_TOKENS":"8192"}


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8-sig").splitlines() if line.strip()]


def index(row):
    return row["arm"],row["case_id"],row["repetition"]


def numeric(value):
    return value if type(value) in (int,float) and math.isfinite(value) and value>=0 else None


def process_usage(row):
    u=row.get("usage") or {}
    d=u.get("completion_tokens_details") or {}
    currency=u.get("cost_currency") or u.get("currency")
    billed=numeric(u.get("cost",u.get("total_cost")))
    return {"input_tokens":numeric(u.get("prompt_tokens")),"output_tokens":numeric(u.get("completion_tokens")),
            "thinking_tokens":numeric(d.get("reasoning_tokens")),
            "cached_input_tokens":numeric((u.get("prompt_tokens_details") or {}).get("cached_tokens")),
            # Cross-currency aggregation is not justified. Preserve original provider amount/unit.
            "cost":billed if currency=="USD" else None,
            "provider_cost":billed,"provider_cost_currency":currency}


def tool_payload(output,reverse):
    if isinstance(output,list):
        output="".join(x.get("text","") for x in output if isinstance(x,dict))
    if not isinstance(output,str):
        return None
    try:
        raw=json.loads(output)
    except ValueError:
        return output
    if not isinstance(raw,dict):
        return output
    for item in raw.get("items",[]):
        if not isinstance(item,dict):
            continue
        if "id" in item:
            item["id"]=reverse.get(str(item["id"]),item["id"])
        if "message_id" in item:
            item["message_id"]=reverse.get(str(item["message_id"]),item["message_id"])
        if "source_message_ids" in item and isinstance(item["source_message_ids"],list):
            item["source_message_ids"]=[reverse.get(str(i),i) for i in item["source_message_ids"]]
    return json.dumps(raw,ensure_ascii=False)


def assemble(http, wire):
    reverse={str(actual):original for original,actual in http["id_map"].items()}
    if len(reverse)!=len(http["id_map"]):
        raise ValueError("non-unique fixture ID mapping")
    requests=sorted(wire,key=lambda x:x["request_no"])
    results={}
    calls={}
    for request in requests:
        for result in request.get("tool_results",[]):
            if result["tool_call_id"]:
                results[result["tool_call_id"]]=result.get("output")
        for call in request.get("tool_calls",[]):
            key=call.get("id")
            if key:
                if key in calls and calls[key]!=call:
                    raise ValueError("inconsistent observations with same tool call id")
                calls[key]=call
    normalized=[]
    for key,call in calls.items():
        output=results.get(key)
        normalized.append({"id":key,"tool":call["tool"],"arguments":call["arguments"],
                           "output":tool_payload(output,reverse),"raw_wire_output":output,
                           "observed_by_model":key in results})
    successful=any(x.get("status")==200 for x in requests)
    persisted=http.get("run_status")=="done" and isinstance(http.get("answer"),str)
    model_calls=[{"usage":process_usage(x),"ms":x.get("elapsed_ms"),"wire_status":x.get("status"),
                  "request_no":x["request_no"],"returned_reasoning":bool(x.get("returned_reasoning")),
                  "provider_finish_reason":x.get("finish_reason"),"response_model":x.get("response_model"),
                  "settings":x.get("settings"),"transport_error":x.get("transport_error")}
                for x in requests]
    return {"answer":http["answer"] if persisted else None,
            "error":None if successful and persisted else http.get("failure_reason") or
                   ("wire_usage_unavailable" if not successful else "final_answer_not_persisted"),
            "finish_reason":"completed" if persisted and http.get("status")=="done" else http.get("status"),
            "tool_calls":normalized,"model_calls":model_calls,"ms":http["elapsed_ms"],
            "thinking_content_observed":any(x.get("returned_reasoning") for x in requests),
            "http":{k:v for k,v in http.items() if k not in ("id_map","answer") },
            "id_map":http["id_map"]}


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def prepare(input_dir, out, proof):
    manifest=read(input_dir/"run-manifest.json")
    if manifest.get("model")!=EXPECTED_MODEL or manifest.get("locked")!=EXPECTED_LOCK:
        raise ValueError("frozen model/settings differ from protocol")
    if manifest.get("matched_l1")!=10 or not manifest.get("fixture_sha256"):
        raise ValueError("initial L1/fixture parity unverified")
    if proof.get("gate_passed") is not True or proof.get("model")!=EXPECTED_MODEL:
        raise ValueError("preflight did not prove Thinking activation")
    raw_by_id={}
    for row in jsonl(input_dir/"http-runs.jsonl"):
        if index(row) in raw_by_id:
            raise ValueError("duplicate HTTP run")
        if row.get("actual_model")!=EXPECTED_MODEL:
            raise ValueError("HTTP actual model mismatch")
        raw_by_id[index(row)]=row
    wire=defaultdict(list)
    observed=defaultdict(lambda:defaultdict(int))
    orphan_counts=defaultdict(int)
    response_models=defaultdict(set)
    for arm in ("off","on"):
        for row in jsonl(input_dir/f"gateway-{arm}.jsonl"):
            if row.get("case_id") is None:
                orphan_counts[arm]+=1
                continue
            if row["arm"]!=arm or row["settings"].get("enable_thinking") is not (arm=="on"):
                raise ValueError("wire Thinking flag differs from paired arm")
            settings=row["settings"]
            if (settings.get("model")!=EXPECTED_MODEL or settings.get("temperature")!=.2 or
                  (settings.get("max_completion_tokens") or settings.get("max_tokens"))!=8192):
                raise ValueError("wire model settings differ from frozen protocol")
            if row.get("status")==200:
                if row.get("response_model"):
                    response_models[arm].add(row["response_model"])
                observed[arm]["successful_requests"]+=1
                if row.get("returned_reasoning"):
                    observed[arm]["requests_with_returned_reasoning"]+=1
                details=(row.get("usage") or {}).get("completion_tokens_details") or {}
                if numeric(details.get("reasoning_tokens")) is not None:
                    observed[arm]["requests_with_measured_reasoning_usage"]+=1
                    observed[arm]["reported_reasoning_tokens"]+=details["reasoning_tokens"]
            wire[index(row)].append(row)
    # Partial captures remain reportable, but must not claim activation if the B
    # run is absent. A successful B body with zero verified activation stops grading.
    if observed["off"]["requests_with_returned_reasoning"] or observed["off"]["reported_reasoning_tokens"]:
        raise ValueError("OFF unexpectedly returned reasoning")
    if observed["on"]["successful_requests"] and not (
            observed["on"]["requests_with_returned_reasoning"] or observed["on"]["reported_reasoning_tokens"]):
        raise ValueError("no Thinking activation in successful ON case requests")
    pairs=defaultdict(dict)
    for key,http in raw_by_id.items():
        arm,qid,repeat=key
        if arm not in {"off","on"} or not isinstance(repeat,int) or repeat<1:
            raise ValueError("invalid arm/repetition label")
        pairs[repeat,arm][qid]=assemble(http,wire.get(key,[]))
    # Ensure actual fixture IDs correspond across each isolated pair.
    for arm,qid,rep in raw_by_id:
        peer="on" if arm=="off" else "off"
        if (peer,qid,rep) in raw_by_id and raw_by_id[arm,qid,rep]["id_map"]!=raw_by_id[peer,qid,rep]["id_map"]:
            raise ValueError(f"paired fixture ID mapping differs: {qid} repetition {rep}")
    summary_fingerprints={str(p.relative_to(ROOT)):digest(p) for p in sorted(
        (ROOT/"agent_eval/cases/memory/conversation_summary").rglob("*.jsonl"))}
    skill_fingerprints={str(p.relative_to(ROOT)):digest(p) for p in sorted(
        (ROOT/"skills/conversation-history").rglob("*")) if p.is_file()}
    base={"actual_model":EXPECTED_MODEL,"mode":"live","provider":manifest.get("provider_host"),
          "fixture_fingerprint":{"input":manifest["fixture_sha256"],"l1":manifest.get("l1_sha256")},
          "frozen_gold_fingerprints":summary_fingerprints,"skill_fingerprint":skill_fingerprints,
          "thinking_canary":proof,"unattributed_provider_requests":dict(orphan_counts),
          "unjoined_wire_cases":sum(k not in raw_by_id for k in wire)}
    out.mkdir(parents=True,exist_ok=False)
    for repeat in sorted({r for r,a in pairs} | {1}):
        for arm in ("off","on"):
            record={"metadata":{**base,"wire_activation":dict(observed[arm]),"wire_response_models":sorted(response_models[arm]),"repetition":repeat,
                               "model_config":{"temperature":.2,"context_size":278528,"compression_threshold":.90,
                                               "max_output_tokens":8192,"thinking":arm=="on"}},
                    "questions":pairs[repeat,arm]}
            (out/f"{arm}-{repeat}.json").write_text(json.dumps(record,ensure_ascii=False,indent=2)+"\n","utf8")
    return {"http_rows":len(raw_by_id),"observed":dict(observed)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",required=True,type=Path)
    parser.add_argument("--preflight",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(prepare(args.input,args.out,read(args.preflight)),ensure_ascii=False))


if __name__=="__main__":
    main()

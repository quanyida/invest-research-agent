"""V2 grading: old L2 checks are retained as N/A, not counted as passes."""
from collections import Counter, defaultdict
import json

from .summary_cases import load_suite
from .summary_score import fact, matches, metrics, raw_hit, distribution

HISTORY = "search_conversation_history"
ORIGINAL = "search_conversation_messages"


def tool_items(calls,name):
    for call in calls:
        if call["tool"]!=name:
            continue
        try:
            data=json.loads(call.get("output",""))
        except (ValueError,TypeError):
            continue
        if isinstance(data,dict):
            for item in data.get("items", []):
                if isinstance(item,dict):
                    yield item


def normalized_arguments(value):
    try:
        return json.dumps(json.loads(value),sort_keys=True,ensure_ascii=False)
    except (ValueError, TypeError):
        return str(value)


def score_v2(collection):
    suite = load_suite()
    by_segment = {r["segment_index"]:r for r in collection["segments"]}
    refs = collection["refs"]
    mode=collection["metadata"]["mode"]
    rows=[]
    def emit(group,cid,expected,actual,ok,reason,**details):
        rows.append(dict(group=group,case_id=cid,expected=expected,actual=actual,
                         status="unknown" if ok is None else "pass" if ok else "fail",
                         score=None if ok is None else int(ok)*100, failure_reason=None if ok else reason,
                         model=collection["metadata"]["actual_model"],actual_llm=mode=="live",**details))

    # Preserve the exact original Gold in the frozen suite. New live L2 results
    # are explicitly retired. Corresponding factual assertions are separately
    # applied to the L1 corpus as a diagnostic, not used to relabel L2.
    l1_corpus = [item for row in by_segment.values() for item in row["summary_json"]["items"]]
    for case in suite.ordered_checks():
        group=case["metadata"]["group"]
        inp=case["steps"][0]["input"]
        expected=case["steps"][0]["expectations"]["process"]["summary"]
        cid=case["id"]
        if group in {"overview_quality","overview_rebuild"}:
            emit(group,cid,expected,None,None,"retired: L2 no longer generated")
            if group=="overview_quality" or inp.get("check","").startswith("state"):
                boundary=inp.get("boundary",100)
                corpus=l1_corpus if boundary==100 else [
                    item for n,row in by_segment.items() if n<=boundary//10 for item in row["summary_json"]["items"]]
                ok, actual, reason=fact(corpus,refs,expected)
                emit("l1_state_intent",cid+"-L1",expected,actual,ok,reason)
        elif group=="segment_quality":
            index=inp["segment"]
            row=by_segment.get(index,{})
            items=row.get("summary_json",{}).get("items",[])
            segment_refs={str(uid):refs[str(uid)] for uid in row.get("source_message_ids",[]) if str(uid) in refs}
            if inp["check"]=="source":
                bad=[]
                for item in items:
                    for key in item["source_message_ids"]:
                        required={"user_statement":"user","assistant_analysis":"assistant"}.get(item["kind"])
                        if (key not in segment_refs or required and required!=segment_refs[key]["role"]
                                or item["kind"]=="tool_result"):
                            bad.append(key)
                emit(group,cid,expected,bad,bool(items) and not bad,"no valid segment or invalid source/role")
            else:
                ok,actual,reason=fact(items,segment_refs,expected)
                emit(group,cid,expected,actual,ok,reason)
        elif group=="token_efficiency" and "question_case_id" not in inp:
            boundary=next(b for b in collection["boundaries"] if b["turn"]==inp["boundary"])
            available=next((x["usage"]["output_tokens"] for x in reversed(boundary["calls"])
                            if x.get("validation")=="accepted" and x.get("usage")),None)
            emit(group,cid,expected,available,None,"legacy L2 component retired; generated L1 usage preserved",
                 ms=boundary["generation_ms"])
        else:
            qid=inp["question_case_id"].removeprefix("question-")
            q=collection["questions"][qid]
            calls=q["tool_calls"]
            if group=="retrieval":
                results=list(tool_items(calls,HISTORY))
                actual=sorted({x["segment_index"] for x in results if isinstance(x.get("segment_index"),int)})
                emit(group,cid,expected,actual,set(expected)==set(actual),"unexpected or missing segment",
                     segment_ids=sorted({str(x["segment_id"]) for x in results if x.get("segment_id")}))
            elif group=="raw_recall":
                originals=[]
                for x in tool_items(calls,ORIGINAL):
                    ident=x.get("id") or x.get("message_id")
                    if ident and "role" in x and "content" in x:
                        originals.append(dict(x,id=ident))
                if "forbidden" in expected:
                    ok=not any(call["tool"]==ORIGINAL for call in calls)
                    verified, shown=[],[]
                elif not originals and not expected["required"]:
                    ok=None
                    verified, shown=[],[]
                else:
                    verified,shown=raw_hit(originals,originals,refs,expected)
                    ok=bool(shown)
                emit(group,cid,expected,{"fetched":verified,"seen_in_model_context":shown},ok,
                     "no exact original observed, forbidden fallback, or optional fallback not exercised")
            else:
                # Legacy on/off and mandatory hint measurements are not comparable.
                # Keep Gold and expose actual per-request/final token measurements without
                # inventing old context metrics in the new architecture.
                usage=[x["usage"] for x in q["model_calls"]]
                emit(group,cid,expected,usage,None,"legacy on/off and mandatory hint no longer apply",ms=q["ms"])

    wanted_segments={r["case_id"]:set(r["expected"]) for r in rows if r["group"]=="retrieval"}
    originals_ok={r["case_id"].removesuffix("-L0"):r["status"]=="pass"
                  for r in rows if r["group"]=="raw_recall"}
    for qid,q in collection["questions"].items():
        calls=q["tool_calls"]
        names=[c["tool"] for c in calls if c["tool"] in {HISTORY,ORIGINAL}]
        needed=qid not in {"N01","Q23"}
        required_original=qid=="Q03"
        checks={"search_policy":HISTORY in names if needed else not names,
                "original_fallback":(HISTORY in names and ORIGINAL in names and
                                     names.index(HISTORY)<names.index(ORIGINAL)) if required_original else True,
                "bounded":len(names)<=4,
                "completed":q["error"] is None and bool(q["model_calls"])
                            and q.get("finish_reason") in {None,"completed"}}
        reply=q["answer"]
        control={"required":[r"^\s*14\s*$"],"forbidden":[]}
        rule=control if qid=="N01" else suite.questions["question-"+qid]["steps"][0]["expectations"]["answer"]["summary_answer"]
        answer_ok=(all(matches(p,reply) for p in rule["required"])
                   and not any(matches(p,reply) for p in rule["forbidden"])) if reply is not None else None
        if mode=="live":
            checks["answer_correct"]=answer_ok is True
            if required_original:
                checks["original_provenance"]=originals_ok.get(qid,False)
            relevant=wanted_segments.get(qid,set())
            observed={x.get("segment_index") for x in tool_items(calls,HISTORY)}
            if relevant:
                checks["historical_evidence_available"]=bool(relevant & observed or originals_ok.get(qid))
        signature=[(c["tool"],normalized_arguments(c.get("arguments",""))) for c in calls if c["tool"] in {HISTORY,ORIGINAL}]
        checks["no_duplicate_query"]=len(signature)==len(set(signature))
        seg_ids=[str(x["segment_id"]) for x in tool_items(calls,HISTORY) if x.get("segment_id")]
        raw_ids=[str(x.get("id") or x.get("message_id")) for x in tool_items(calls,ORIGINAL)
                 if x.get("id") or x.get("message_id")]
        counted=[x["usage"] for x in q["model_calls"]]
        emit("tool_selection",qid+"-TOOLS",{"history_required":needed,"original_after_history":required_original,
                                          "max_calls":4,"answer":rule},
             checks,all(checks.values()),"; ".join(k for k,v in checks.items() if not v),
             answer=reply,answer_ok=answer_ok,tool_calls=calls,segment_ids=seg_ids,message_ids=raw_ids,
             error=q["error"],finish_reason=q.get("finish_reason"),ms=q["ms"],input_tokens=sum(x["input_tokens"] for x in counted if x["input_tokens"] is not None)
                if any(x["input_tokens"] is not None for x in counted) else None,
             output_tokens=sum(x["output_tokens"] for x in counted if x["output_tokens"] is not None)
                if any(x["output_tokens"] is not None for x in counted) else None,
             final_context_tokens=counted[-1]["input_tokens"] if counted else None)
        token_ok=bool(counted) and all(isinstance(x["input_tokens"],int) and x["input_tokens"]>0
                                      and isinstance(x["output_tokens"],int) and x["output_tokens"]>=0 for x in counted)
        emit("v2_token_observation",qid+"-USAGE",{"positive_input":True,"nonnegative_output":True},
             counted,token_ok if mode=="live" else None,
             "provider usage missing" if mode=="live" else "mock: estimate only")
    return rows


def summarize_v2(rows,collection):
    groups=defaultdict(Counter)
    for row in rows:
        groups[row["group"]][row["status"]]+=1
    tools=[r for r in rows if r["group"]=="tool_selection"]
    rr=[r for r in rows if r["group"]=="retrieval"]
    expected=[f"{r['case_id']}:{s}" for r in rr for s in r["expected"]]
    actual=[f"{r['case_id']}:{s}" for r in rr for s in r["actual"]]
    model_calls=[call for boundary in collection["boundaries"] for call in boundary["calls"]]
    summary_usage=[c["usage"] for c in model_calls if c.get("usage")]
    return dict(groups=dict(groups),retrieval_micro=metrics(expected,actual),
                segment_generation={"calls":len(model_calls),
                                    "elapsed_ms":sum(c["ms"] for c in model_calls),
                                    "input_tokens":sum(c["input_tokens"] for c in summary_usage if c["input_tokens"] is not None)
                                       if any(c["input_tokens"] is not None for c in summary_usage) else None,
                                    "output_tokens":sum(c["output_tokens"] for c in summary_usage if c["output_tokens"] is not None)
                                       if any(c["output_tokens"] is not None for c in summary_usage) else None},
                billing={"cost":None,"reason":"provider response does not include charge"},
                answer_accuracy=dict(Counter(str(r["answer_ok"]) for r in tools if r["case_id"]!="N01-TOOLS")),
                token_totals={k:sum(r[k] for r in tools if r[k] is not None)
                              if any(r[k] is not None for r in tools) else None
                              for k in ("input_tokens","output_tokens")},
                final_context=distribution([r["final_context_tokens"] for r in tools]),
                latency_ms=distribution([r["ms"] for r in tools]),
                retired=["overview_quality","overview_rebuild"],protocol=collection["protocol"])

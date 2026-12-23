"""Paired Thinking A/B reporting; uses production v2 Gold without modifying it."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from math import comb
from pathlib import Path
from statistics import mean, stdev
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_eval.memory.history_score import HISTORY, ORIGINAL, score_v2
from agent_eval.memory.summary_cases import legacy_turn, load_suite
from agent_eval.memory.summary_score import distribution, metrics

FOCUS = ("Q04", "Q12", "Q16", "Q21", "Q25")
QUALITY = ("key_fact_omission", "attribution_error", "report_period_confusion", "unsupported_claim")
MISSING = {"tool_calls": [], "answer": None, "error": "not_run", "model_calls": [], "ms": None}


def strict_bool(value):
    return type(value) is bool


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def coverage(values):
    counts = Counter(str(item) for item in values)
    return {"pass": counts["True"], "fail": counts["False"], "unknown": counts["None"],
            "rate": ratio(counts["True"], counts["True"] + counts["False"])}


def all_known_total(values):
    return sum(values) if values and all(v is not None for v in values) else None


def known_mean(values):
    known = [x for x in values if x is not None]
    return {"value": mean(known) if known else None, "observed": len(known), "total": len(values)}


def registered_refs(suite):
    refs = {}
    for turn in map(legacy_turn, suite.dialogue):
        refs[turn["u"]] = {"role":"user","content":turn["q"],"turn":turn["i"]}
        refs[turn["a_msg"]] = {"role":"assistant","content":turn["a"],"turn":turn["i"]}
    return refs


def source_items(calls,name):
    for call in calls:
        if call["tool"] != name:
            continue
        try:
            payload = json.loads(call.get("output",""))
        except (TypeError, ValueError):
            continue
        if isinstance(payload,dict):
            yield from (x for x in payload.get("items",[]) if isinstance(x,dict))


def request_usage(record, key):
    values = [c.get("usage",{}).get(key) for c in record["model_calls"]]
    return all_known_total(values)


def normalize_quality(qid, labels):
    item = labels.get(qid,{})
    ret = {}
    for label in QUALITY:
        judgement = item.get(label)
        if judgement is not None and not (isinstance(judgement,dict)
                and strict_bool(judgement.get("value"))
                and isinstance(judgement.get("evidence"),str) and judgement["evidence"].strip()):
            raise ValueError(f"{qid} {label}: provide {{value: bool, evidence: nonempty str}}")
        ret[label] = judgement
    return ret


def assess_arm(capture, suite, labels=None):
    """Grade observed questions only. Pad missing frozen cases solely for scorer API."""
    metadata = capture.get("metadata",{})
    if metadata.get("mode") != "live" or not metadata.get("actual_model"):
        raise ValueError("A/B report requires a real model in both arms")
    records = capture["questions"]
    standard = {c["steps"][0]["input"]["id"]:c["steps"][0]["input"] for c in suite.questions.values()}
    allowed = set(standard) | {"N01"}
    if not set(records) <= allowed:
        raise ValueError(f"unexpected question IDs: {sorted(set(records)-allowed)}")
    frozen_view = {"segments":capture.get("segments",[]),"refs":capture.get("refs",registered_refs(suite)),
                   "boundaries":capture.get("boundaries",[{"turn":i,"calls":[],"generation_ms":None}
                                                        for i in range(10,101,10)]),
                   "questions":{qid:deepcopy(records.get(qid,MISSING)) for qid in standard}
                                | ({"N01":records["N01"]} if "N01" in records else {}),
                   "metadata":metadata}
    grades = {row["case_id"]:row for row in score_v2(frozen_view)}
    result={}
    for qid,q in records.items():
        selection=grades[qid+"-TOOLS"]
        calls=q["tool_calls"]
        hnames=[t["tool"] for t in calls if t["tool"] in {HISTORY, ORIGINAL}]
        retrieval=grades.get(qid)
        raw=grades.get(qid+"-L0")
        required=selection["expected"]["history_required"]
        results=list(source_items(calls,HISTORY))
        originals=list(source_items(calls,ORIGINAL))
        expected=set(retrieval["expected"]) if retrieval else set()
        extra_segments=sorted(set(retrieval["actual"])-expected) if retrieval else []
        missing_segments=sorted(expected-set(retrieval["actual"])) if retrieval else []
        data_observed = bool(q["model_calls"]) and not q.get("error")
        result[qid]={
            "question":standard.get(qid,{"question":"Non-history arithmetic control","category":"no_history"}),
            "answer":q["answer"],"error":q.get("error"),"finish_reason":q.get("finish_reason"),
            "tool_selection_pass":selection["status"]=="pass" if data_observed else None,
            "tool_process_pass":all(v for k,v in selection["actual"].items() if k!="answer_correct")
                if data_observed else None,
            "tool_checks":selection["actual"],"tool_selection_failure":selection["failure_reason"],
            "history_required":required,"history_called":HISTORY in hnames,"original_called":ORIGINAL in hnames,
            "missed_history": data_observed and required and HISTORY not in hnames,
            "unnecessary_history": data_observed and not required and bool(hnames),
            "over_search":data_observed and (not selection["actual"]["bounded"] or not selection["actual"]["no_duplicate_query"]),
            "tool_calls":calls,"history_calls":len(hnames),"all_tool_calls":len(calls),
            "web_search_calls":sum(t["tool"]=="web_search" for t in calls),
            "all_retrieval_calls":sum(t["tool"] in {HISTORY,ORIGINAL,"web_search","conversation_search","memory_search"}
                                      for t in calls),
            "l1":None if not retrieval else {"pass":retrieval["status"]=="pass" if data_observed else None,
                "gold_segments":retrieval["expected"],"actual_segments":retrieval["actual"],
                "missing_segments":missing_segments,"extra_segments":extra_segments,
                "segment_ids":selection["segment_ids"],"matches": [x.get("match") for x in results]},
            "l0":None if not raw else {"status":raw["status"] if data_observed else "unknown",
                "gold":raw["expected"],"verified":raw["actual"],"failure_reason":raw["failure_reason"],
                "message_ids":selection["message_ids"],"result_count":len(originals)},
            "answer_ok":selection["answer_ok"] if data_observed else None,
            "quality_audits":normalize_quality(qid,labels or {}),
            "final_context_tokens":selection["final_context_tokens"],
            "llm_calls":len(q["model_calls"]),"model_calls":q["model_calls"],"latency_ms":q["ms"],
            "input_tokens":request_usage(q,"input_tokens"),"output_tokens":request_usage(q,"output_tokens"),
            "thinking_tokens":request_usage(q,"thinking_tokens"),
            "cached_input_tokens":request_usage(q,"cached_input_tokens"),"actual_cost":request_usage(q,"cost"),
            "thinking_content_observed":q.get("thinking_content_observed"),
            "http":q.get("http"),
        }
    return result


def aggregate(rows):
    rs=list(rows.values())
    answered=[v for k,v in rows.items() if k!="N01"]
    l1=[(k,r["l1"]) for k,r in rows.items() if r["l1"] is not None and r["l1"]["pass"] is not None]
    l0=[r["l0"] for r in rs if r["l0"] is not None]
    quality={}
    for label in QUALITY:
        audited=[r["quality_audits"][label] for r in answered if r["quality_audits"][label] is not None]
        quality[label]={"count":sum(a["value"] for a in audited),"audited":len(audited),
                        "total":len(answered),"rate":ratio(sum(a["value"] for a in audited),len(audited))}
    strata={}
    for name,qs in {
        "exact_stock_code":("Q04","Q05","Q06","Q07","Q16","Q18","Q21","Q22","Q25"),
        "period":("Q01","Q02","Q04","Q05","Q06","Q07","Q11","Q12","Q16","Q18","Q21","Q25"),
        "alias_or_synonym":("Q09","Q10","Q11","Q15","Q17","Q19","Q20")}.items():
        selected=[r for k,r in rows.items() if k in qs]
        strata[name]={"retrieval":coverage([r["l1"]["pass"] if r["l1"] else None for r in selected]),
                      "answer":coverage([r["answer_ok"] for r in selected])}
    expected=[(k,n) for k,r in l1 for n in r["gold_segments"]]
    actual=[(k,n) for k,r in l1 for n in r["actual_segments"]]
    raw_counts=Counter(r["status"] for r in l0)
    raw_positive=Counter(r["status"] for r in l0 if "forbidden" not in r["gold"])
    raw_forbidden=Counter(r["status"] for r in l0 if "forbidden" in r["gold"])
    rates=metrics(expected,actual) if l1 else {k:None for k in ("precision","recall","f1","tp","fp","fn")}
    return {
        "attempted":len(rs), "tool_selection":coverage([r["tool_selection_pass"] for r in rs]),
        "tool_process_diagnostic":coverage([r["tool_process_pass"] for r in rs]),
        "missed_history":sum(r["missed_history"] for r in rs),"unnecessary_history":sum(r["unnecessary_history"] for r in rs),
        "over_search":sum(r["over_search"] for r in rs),
        "all_retrieval_over_four_diagnostic":{"cases":sum(r["all_retrieval_calls"]>4 for r in rs),
                                             "case_ids":[k for k,r in rows.items() if r["all_retrieval_calls"]>4]},
        "off_task_web_search":{"cases":sum(bool(r["web_search_calls"]) for r in rs),
                               "calls":sum(r["web_search_calls"] for r in rs),
                               "case_ids":[k for k,r in rows.items() if r["web_search_calls"]]},
        "tool_policy":coverage([r["tool_checks"]["search_policy"]
                                if r["tool_selection_pass"] is not None else None for r in rs]),
        "l1_exact":coverage([r["l1"]["pass"] for r in answered if r["l1"] is not None]),"l1":rates,
        "irrelevant_segment_rate":ratio(rates["fp"],len(actual)) if rates["fp"] is not None else None,
        "l0":{"pass":raw_counts["pass"],"fail":raw_counts["fail"],"unknown":raw_counts["unknown"],
              "rate":ratio(raw_counts["pass"],raw_counts["pass"]+raw_counts["fail"]),
              "exact_original_recall":ratio(raw_positive["pass"],raw_positive["pass"]+raw_positive["fail"]),
              "positive_counts":dict(raw_positive),"forbidden_counts":dict(raw_forbidden)},
        "final_answer":coverage([r["answer_ok"] for r in answered]),"quality_audits":quality,"strata":strata,
        "efficiency":{**{k:known_mean([r[k] for r in rs]) for k in
                        ("input_tokens","output_tokens","thinking_tokens","cached_input_tokens","history_calls","all_tool_calls",
                         "llm_calls","actual_cost")},
                       "latency_ms":distribution([r["latency_ms"] for r in rs]),
                       "final_context_tokens":distribution([r["final_context_tokens"] for r in rs]),
                       "total_cost":all_known_total([r["actual_cost"] for r in rs]),
                       "known_case_total_cost":sum(r["actual_cost"] for r in rs if r["actual_cost"] is not None)
                          if any(r["actual_cost"] is not None for r in rs) else None,
                       "billing_note":"Explicit numeric USD only; missing receipts are N/A, not zero."},
    }


def transition(off,on,key):
    paired=[(a[key],on[q][key]) for q,a in off.items() if q in on
            and strict_bool(a[key]) and strict_bool(on[q][key])]
    gains=sum(not a and b for a,b in paired)
    losses=sum(a and not b for a,b in paired)
    n=gains+losses
    sign_p=min(1.0,2*sum(comb(n,k) for k in range(min(gains,losses)+1))/2**n) if n else None
    return {"rated_pairs":len(paired),"gains":gains,"losses":losses,"paired_exact_two_sided_p":sign_p}


def comparisons(off,on):
    out={}
    for key in ("tool_selection_pass","tool_process_pass","answer_ok"):
        scope=set(off)&set(on)
        if key=="answer_ok":
            scope.discard("N01")
        a,b=({q:v[q] for q in sorted(scope)} for v in (off,on))
        out[key]={"transition":transition(a,b,key),
                  "improved":[q for q in a if a[q][key] is False and b[q][key] is True],
                  "worsened":[q for q in a if a[q][key] is True and b[q][key] is False]}
    return out


def focus_summary(off,on):
    output={}
    for qid in FOCUS:
        output[qid]={}
        for arm,attempts in (("off",off),("on",on)):
            rows=[r[qid] for r in attempts if qid in r]
            observations=[]
            for r in rows:
                observations.append({k:r[k] for k in ("tool_selection_pass","answer_ok","history_calls","latency_ms",
                                                      "input_tokens","output_tokens","thinking_tokens")})
            rated_extra=sum(qid in r and r[qid]["tool_selection_pass"] is not None for r in attempts[1:])
            stats={}
            for metric in ("history_calls","all_tool_calls","latency_ms","input_tokens","output_tokens","thinking_tokens"):
                values=[r[metric] for r in rows if r[metric] is not None]
                stats[metric]={"n":len(values),"mean":mean(values) if values else None,
                               "sample_sd":stdev(values) if len(values)>1 else None,
                               "min":min(values) if values else None,"max":max(values) if values else None}
            output[qid][arm]={"attempts_including_primary":len(rows),"extra_rated_repetitions":rated_extra,
                              "repeat_metrics":stats,
                              "meets_three_extra_rated_repetitions":rated_extra>=3,
                              "tool_selection":coverage([r["tool_selection_pass"] for r in rows]),
                              "answer":coverage([r["answer_ok"] for r in rows]),"observations":observations,
                              "tool_call_stddev":stdev(r["history_calls"] for r in rows) if len(rows)>=2 else None,
                              "tool_call_mean":mean(r["history_calls"] for r in rows) if rows else None}
        output[qid]["paired_extra_repetition_count"]=sum(qid in a and qid in b for a,b in zip(off[1:],on[1:]))
    return output


def verify_comparable(off,on):
    a,b=off["metadata"],on["metadata"]
    if a.get("actual_model") != b.get("actual_model"):
        raise ValueError("A/B model versions differ")
    for k in ("fixture_fingerprint","skill_fingerprint","prompt_fingerprint","gateway_fingerprint",
              "provider","frozen_gold_fingerprints"):
        if k in a or k in b:
            if not a.get(k) or a[k]!=b.get(k):
                raise ValueError("A/B mismatch: "+k)
    observed_a,observed_b=a.get("wire_response_models"),b.get("wire_response_models")
    if observed_a and observed_b and observed_a!=observed_b:
        raise ValueError("A/B gateway response model IDs differ")
    aa,bb=a.get("model_config",{}),b.get("model_config",{})
    if {k:v for k,v in aa.items() if k!="thinking"}!={k:v for k,v in bb.items() if k!="thinking"}:
        raise ValueError("A/B model configuration differs beyond Thinking")
    if aa.get("thinking") is not False or bb.get("thinking") is not True:
        raise ValueError("A/B configured Thinking flags invalid")


def build(off,on,repeats_off=(),repeats_on=(),audit=None):
    verify_comparable(off,on)
    suite=load_suite()
    a,b=(assess_arm(c,suite,(audit or {}).get(k)) for k,c in (("off",off),("on",on)))
    pairs={q:{"off":a[q],"on":b[q]} for q in a if q in b}
    full={f"Q{i:02d}" for i in range(1,27)} | {"N01"}
    complete=set(pairs)==full
    common=[q for q,pair in pairs.items() if all(v["tool_selection_pass"] is not None for v in pair.values())]
    if len(repeats_off)!=len(repeats_on):
        raise ValueError("A/B focus repeat groups must be paired")
    for ac,bc in zip(repeats_off,repeats_on):
        verify_comparable(ac,bc)
        verify_comparable(off,bc)
        verify_comparable(ac,on)
    ar=[a,*[assess_arm(c,suite) for c in repeats_off]]
    br=[b,*[assess_arm(c,suite) for c in repeats_on]]
    return {
        "metadata":{"off":off["metadata"],"on":on["metadata"]},
        "coverage":{"complete_primary_pairs":complete,"primary_pairs":len(pairs),
                    "primary_pairs_with_usable_results":len(common),
                    "primary_pairs_without_usable_results":sorted(set(pairs)-set(common)),
                    "missing_off":sorted(full-set(a)),"missing_on":sorted(full-set(b)),
                    "off_only":sorted(set(a)-set(b)),"on_only":sorted(set(b)-set(a)),
                    "focus_repeat_pairs_excluding_primary":len(repeats_off)},
        "arms":{"off":aggregate({q:a[q] for q in pairs}),"on":aggregate({q:b[q] for q in pairs})},
        "common_usable_arms":{"off":aggregate({q:a[q] for q in common}),
                              "on":aggregate({q:b[q] for q in common})},
        "comparisons":comparisons(a,b),
        "focus":focus_summary(ar,br),
        "pairs":pairs,
    }


def fmt(value, percent=False):
    if value is None:
        return "N/A"
    return f"{value:.2%}" if percent else f"{value:.2f}"


def markdown(report):
    a,b=(report["arms"][k] for k in ("off","on"))
    ar,br=(x["efficiency"] for x in (a,b))
    latency=lambda x,k:(x["latency_ms"] or {}).get(k)
    items=[
        ("Tool Selection Accuracy",a["tool_selection"]["rate"],b["tool_selection"]["rate"],True),
        ("Tool process only (diagnostic)",a["tool_process_diagnostic"]["rate"],b["tool_process_diagnostic"]["rate"],True),
        ("L1 Precision",a["l1"]["precision"],b["l1"]["precision"],True),
        ("L1 Recall",a["l1"]["recall"],b["l1"]["recall"],True),
        ("L1 F1",a["l1"]["f1"],b["l1"]["f1"],True),
        ("L0 exact recall (rated positive cases)",a["l0"]["exact_original_recall"],b["l0"]["exact_original_recall"],True),
        ("L0 frozen cohort score incl. abstention",a["l0"]["rate"],b["l0"]["rate"],True),
        ("Final Answer Accuracy",a["final_answer"]["rate"],b["final_answer"]["rate"],True),
        ("Should search but did not",a["missed_history"],b["missed_history"],False),
        ("Unnecessary history",a["unnecessary_history"],b["unnecessary_history"],False),
        ("Over-search",a["over_search"],b["over_search"],False),
        ("Mean input tokens",ar["input_tokens"]["value"],br["input_tokens"]["value"],False),
        ("Mean output tokens",ar["output_tokens"]["value"],br["output_tokens"]["value"],False),
        ("Mean Thinking tokens",ar["thinking_tokens"]["value"],br["thinking_tokens"]["value"],False),
        ("Mean cached input tokens",ar["cached_input_tokens"]["value"],br["cached_input_tokens"]["value"],False),
        ("More than 4 all retrieval calls (diagnostic)",a["all_retrieval_over_four_diagnostic"]["cases"],
                                                          b["all_retrieval_over_four_diagnostic"]["cases"],False),
        ("Off-task web_search cases",a["off_task_web_search"]["cases"],b["off_task_web_search"]["cases"],False),
        ("Off-task web_search calls",a["off_task_web_search"]["calls"],b["off_task_web_search"]["calls"],False),
        ("Mean history tool calls",ar["history_calls"]["value"],br["history_calls"]["value"],False),
        ("Mean ALL tool calls",ar["all_tool_calls"]["value"],br["all_tool_calls"]["value"],False),
        ("Mean LLM requests",ar["llm_calls"]["value"],br["llm_calls"]["value"],False),
        ("P50 latency (ms)",latency(ar,"p50"),latency(br,"p50"),False),
        ("P95 latency (ms)",latency(ar,"p95"),latency(br,"p95"),False),
        ("Mean actual cost",ar["actual_cost"]["value"],br["actual_cost"]["value"],False),
        ("Total actual cost",ar["total_cost"],br["total_cost"],False)]
    lines=["# Thinking ON/OFF A/B", "",
           "Primary paired coverage: "+str(report["coverage"]), "",
           "|Metric|Thinking OFF|Thinking ON|ON − OFF|","|---|---:|---:|---:|"]
    for name,x,y,pct in items:
        delta=None if x is None or y is None else y-x
        lines.append(f"|{name}|{fmt(x,pct)}|{fmt(y,pct)}|{fmt(delta,pct)}|")
    lines.extend(["","Rates exclude N/A; counts and coverage are in report.json. Primary pairs alone are used in the aggregate."
                     " Focus repetition shows within-question variation, not independent case count."
                     " Actual charges are N/A when the provider does not return an authoritative amount.",
                  "","## Paired outcome changes",str(report["comparisons"]),
                  "","## Focus cases"])
    for qid in FOCUS:
        pair=report["pairs"].get(qid)
        lines.append(f"\n### {qid}\n")
        if pair:
            for arm in ("off","on"):
                v=pair[arm]
                lines.append(f"- {arm}: answer_ok={v['answer_ok']}; L1 {v['l1']}; L0 {v['l0']}; "
                             f"trajectory {[(c['tool'],c.get('arguments')) for c in v['tool_calls']]}; "
                             f"answer {v['answer']}")
        for arm in ("off","on"):
            v=report["focus"][qid][arm]
            lines.append(f"- {arm} attempts={v['attempts_including_primary']}; answers={v['answer']}; tools={v['tool_selection']}; "
                         f"mean history calls={v['tool_call_mean']}, SD={v['tool_call_stddev']}; "
                         f"latency (ms) {v['repeat_metrics']['latency_ms']}")
    lines.extend(["","## Audit-only answer quality",
                  "Gold still drives the answer outcome. Omission, attribution, report-period confusion, and "
                  "unsupported-claim rates are not inferred from regex failures. Supply a separately reviewed "
                  "classification with evidence; unreviewed examples remain N/A.","",
                  str({"off":a["quality_audits"],"on":b["quality_audits"]}),""])
    return "\n".join(lines)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--off",type=Path,required=True)
    parser.add_argument("--on",type=Path,required=True)
    parser.add_argument("--repeat-off",type=Path,nargs="*",default=[])
    parser.add_argument("--repeat-on",type=Path,nargs="*",default=[])
    parser.add_argument("--audit",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    read=lambda p:json.loads(p.read_text("utf-8-sig"))
    r=build(read(args.off),read(args.on),list(map(read,args.repeat_off)),list(map(read,args.repeat_on)),
            read(args.audit) if args.audit else None)
    args.out.mkdir(parents=True,exist_ok=False)
    r["capture_hashes"]=[{"name":p.name,"sha256":sha256(p.read_bytes()).hexdigest()}
                         for p in (args.off,args.on,*args.repeat_off,*args.repeat_on)]
    (args.out/"report.json").write_text(json.dumps(r,ensure_ascii=False,indent=2)+"\n","utf-8")
    (args.out/"report.md").write_text(markdown(r),"utf-8")
    print(json.dumps(r["coverage"],ensure_ascii=False))


if __name__=="__main__":
    main()

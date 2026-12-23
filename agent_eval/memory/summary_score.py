"""Independent semantic and provenance measurements, sharing the core scorer."""
from collections import Counter, defaultdict
from math import ceil
import json
from pathlib import Path
import re
from statistics import median

from ..core import assess, result
from ..core.extensions import DomainPack
from .summary_cases import load_suite


def matches(pattern, text):
    return bool(re.search(pattern, text, re.I | re.S))


def compatible(refs, rule):
    return any(ref["turn"] in rule["turns"] and ("role" not in rule or rule["role"] == ref["role"])
               for ref in refs)


def fact(items, refs, expected):
    if "forbid" in expected:
        rule = expected["forbid"]
        bad = [i for i in items if i["kind"] == rule["kind"] and matches(rule["pattern"],i["text"])]
        return not bad, bad, "wrong attribution" if bad else None
    found = [i for i in items if matches(expected["pattern"],i["text"])]
    correct = [i for i in found if ("kind" not in expected or expected["kind"] == i["kind"])
               and compatible([refs[k] for k in i["source_message_ids"] if k in refs],expected)]
    reason = None if correct else ("wrong source or attribution" if found else "fact missing")
    return bool(correct), found, reason


def raw_hit(returned, injected, refs, rule):
    def matching(rows, *, original):
        hits = []
        for row in rows:
            key = str(row["id"])
            ref = refs.get(key)
            if not ref or not compatible([ref],rule) or row["role"] != ref["role"]:
                continue
            content, expected = row["content"], ref["content"]
            if (expected == content if original else content and content in expected) and matches(rule["pattern"],content):
                hits.append(key)
        return hits
    verified = matching(returned,original=True)
    shown = [k for k in matching(injected,original=False) if k in verified]
    return verified, shown


def metrics(expected, actual):
    both = len(set(expected) & set(actual))
    p = both/len(actual) if actual else float(not expected)
    r = both/len(expected) if expected else float(not actual)
    return {"tp":both,"fp":len(actual)-both,"fn":len(expected)-both,
            "precision":p,"recall":r,"f1":2*p*r/(p+r) if p+r else 0.0}


def evaluate(case, obs, spec):
    kind = case["metadata"]["group"]
    target, data = spec["expected"], obs["memory"]
    if kind in {"segment_quality","overview_quality","overview_rebuild"}:
        if "pattern" in target:
            ok, actual, reason = fact(data["items"],data["refs"],target)
        else:
            actual = data["measured"]
            ok = actual == target["value"]
            reason = None if ok else target["failure"]
    elif kind == "retrieval":
        actual = data["segments"]
        ok = set(target) == set(actual)
        reason = None if ok else "unexpected or missing segment"
    elif kind == "raw_recall":
        if "forbidden" in target:
            actual = data["raw_calls"]
            ok, reason = (not actual), ("unexpected raw fallback" if actual else None)
        elif not (data["raw_calls"] or target["required"]):
            return result(None,"no raw fallback on this question",[])
        else:
            returned = [row for call in data["raw_calls"] for row in call["returned"]]
            fetched, shown = raw_hit(returned,data["raw_injected"],data["refs"],target)
            actual = {"fetched":fetched,"injected":shown}
            ok, reason = bool(shown), ("wrong raw ID, text, or not injected" if not shown else None)
    elif kind == "token_efficiency":
        actual = data["tokens"]
        keys = target["required_metrics"]
        ok = all(isinstance(actual.get(k),int) and actual[k]>=0 for k in keys)
        reason = None if ok else "token data unavailable: " + ", ".join(k for k in keys if actual.get(k) is None)
        if not ok:
            return result(None,reason,actual)
    else:
        raise ValueError("unknown conversation summary cohort")
    return result(100 if ok else 0,reason or "matched",actual,details={"failure_reason":reason})


RUBRICS = Path(__file__).with_name("rubrics")


def rubric(name):
    return json.loads((RUBRICS/f"summary-{name}.json").read_text("utf8"))


def evaluate_answer(case, obs, spec):
    expected = spec["expected"]
    answer = obs["answer"]
    ok = all(matches(p,answer) for p in expected["required"]) and not any(
        matches(p,answer) for p in expected["forbidden"])
    return result(100 if ok else 0,"matched" if ok else "answer pattern mismatch",answer)


def answer_checks(suite, replay):
    """Report answers separately; answer quality cannot change process scores."""
    answers = {}
    registry = DomainPack("summary_answer",{"summary_answer":evaluate_answer}).registry()
    for arm in ("on","off"):
        observed = {(key,0):dict(input=c["steps"][0]["input"],
                                  answer=replay["questions"][c["steps"][0]["input"]["id"]][arm]["answer"])
                    for key,c in suite.questions.items()}
        report = assess(list(suite.questions.values()),observed,{},registry=registry,rubric=rubric("answer"))
        answers[arm] = {c["id"]:c["steps"][0]["checks"][0]["passed"] for c in report["cases"]}
    return answers


def assess_rows(observations, cases):
    observed = {(c["id"],0):dict(input=c["steps"][0]["input"],status="done",memory=r["intermediate_data"])
                for c,r in zip(cases,observations,strict=True)}
    pack = DomainPack("conversation_summary",{"summary":evaluate})
    scores = assess(cases,observed,{"threshold":100},registry=pack.registry(),rubric=rubric("process"))
    output = []
    for row, scored in zip(observations,scores["cases"],strict=True):
        check, = scored["steps"][0]["checks"]
        output.append({**row,"actual":check["evidence"],"score":check["score"],"status":scored["status"],
                       "failure_reason":None if scored["status"]=="pass" else check["reason"]})
    return output


def score(replay):
    suite = load_suite()
    cases = list(suite.ordered_checks())
    answer_accuracy = answer_checks(suite,replay)
    rows = []
    refs = replay["refs"]
    index = {r["segment_index"]:r for r in replay["segments"]}
    boundaries = {b["turn"]:b for b in replay["boundaries"]}
    token = replay["tokens"]

    def final_tokens(arm):
        return next((r["usage"]["input_tokens"] for r in reversed(arm["model_calls"])
                     if r["usage"]["input_tokens"] is not None),None)

    for case in cases:
        rows.append(measure(case,suite,replay,answer_accuracy,refs,index,boundaries,token,final_tokens))
    return assess_rows(rows,cases)


def measure(case,suite,replay,answer_accuracy,refs,index,boundaries,token,final_tokens):
    key, group = case["id"],case["metadata"]["group"]
    step, = case["steps"]
    inp = step["input"]
    target = step["expectations"]["process"]["summary"]

    def add(given, **evidence):
        return dict(case_id=key,group=group,input=given,expected=target,intermediate_data=evidence)

    if group == "segment_quality":
        segment = inp["segment"]
        row=index.get(segment,{})
        its=row.get("summary_json",{}).get("items",[])
        available = {str(x) for x in row.get("source_message_ids",[])}
        segment_refs = {k:v for k,v in refs.items() if k in available}
        if inp["check"]=="source":
            invalid = []
            for item in its:
                for k in item["source_message_ids"]:
                    source=segment_refs.get(k)
                    role={"user_statement":"user","assistant_analysis":"assistant"}.get(item["kind"])
                    if not source or role and role != source["role"] or item["kind"]=="tool_result":
                        invalid.append(k)
            return add(segment,measured=bool(its) and not invalid,invalid=invalid)
        return add(segment,items=its,refs=segment_refs)
    if group in {"overview_quality","overview_rebuild"}:
        turn = inp["boundary"]
        boundary = boundaries[turn]
        view = boundary["overview"]
        current = (view or {}).get("summary_json",{}).get("items",[])
        if group=="overview_quality":
            return add(turn,items=current,refs=refs)
        if inp["check"]=="version":
            present = set(boundary["authoritative_ids"])
            snapshot = boundary.get("l1_snapshot") or [index[n] for n in boundary["segments"] if n in index]
            all_refs = {k for r in snapshot for k in r["source_message_ids"]}
            normalized = [(x["kind"],re.sub(r"[\W_]+","",x["text"].casefold())) for x in current]
            vetted = {
                (x["kind"],x["category"],x["text"],tuple(x["source_message_ids"]))
                for r in snapshot for x in r["summary_json"]["items"]
            }
            all_items_ok = all((x["kind"],x["category"],x["text"],tuple(x["source_message_ids"])) in vetted for x in current)
            expected_segments = list(range(1,turn//10+1))
            return add(turn,measured=bool(view) and boundary["segments"]==expected_segments and set(map(str,all_refs))<=present
                  and len(normalized)==len(set(normalized)) and all_items_ok,
                  source_ids=len(all_refs),available_l0_ids=len(present),duplicate_items=len(normalized)-len(set(normalized)),
                  versions=(view or {}).get("source_segment_versions",[]))
        if inp["check"]=="supersession":
            old_as_current = [x["text"] for x in current if x["kind"]=="user_statement"
                and matches(r"增持|偏乐观",x["text"])
                and any(refs.get(k,{}).get("turn") in (21,29) for k in x["source_message_ids"])
                and not matches(r"旧|此前|曾|原先|暂缓|不开新仓|撤回",x["text"])]
            return add(turn,measured=old_as_current)
        return add(turn,items=current,refs={k:refs[k] for k in boundary["authoritative_ids"] if k in refs})
    if "question_case_id" not in inp:
        turn = inp["boundary"]
        return add(turn,tokens={k:token.get(k) for k in target["required_metrics"]},
                   generation_ms=boundaries[turn]["generation_ms"])

    reference = inp["question_case_id"]
    question, = suite.questions[reference]["steps"]
    q = question["input"]
    scope = {"question":q["question"],"category":q["category"]}
    pair = replay["questions"][q["id"]]
    on,off = pair["on"],pair["off"]
    if group=="retrieval":
        return add(scope,segments=on["segments"],**metrics(target,on["segments"]))
    if group=="raw_recall":
        return add(scope,raw_calls=on["raw_calls"],raw_injected=on["raw_injected"],
                   refs={k:v for k,v in refs.items()
                         if any(str(row["id"])==k for c in on["raw_calls"] for row in c["returned"])})
    counts = {"hint":token.get(q["id"]+"-hint"),"raw":token.get(q["id"]+"-raw"),
              "final_on":final_tokens(on),"final_off":final_tokens(off)}
    counts["delta"] = counts["final_on"]-counts["final_off"] if counts["final_on"] is not None and counts["final_off"] is not None else None
    return add(scope,tokens=counts,history_ms=on["history_ms"],history_ms_off=off["history_ms"],recall_ms=on.get("recall_ms"),
               answer_on=on["answer"],answer_off=off["answer"],passed_on=answer_accuracy["on"][reference],
               passed_off=answer_accuracy["off"][reference],answer_expected=question["expectations"]["answer"]["summary_answer"],
               error_on=on["error"],error_off=off["error"])


def regression_controls(rows,replay):
    """Known-bad counterexamples grade against the same independently written gold."""
    from copy import deepcopy

    by_id = {r["case_id"]:r for r in rows}
    variants = []
    def mutate(key, scenario, patch):
        row=deepcopy(by_id[key])
        row["case_id"] = "CONTROL-"+scenario
        patch(row["intermediate_data"])
        variants.append({k:row[k] for k in ("case_id","group","input","expected","intermediate_data")})

    mutate("L2-100-state2","lost-reversal",lambda d:d.update(items=[]))
    mutate("Q07-L0","wrong-period-amount",lambda d:d.update(
        raw_calls=[{"returned":[{"id":k,**r} for k,r in replay["refs"].items() if r["turn"]==22]}],
        raw_injected=[{"id":k,**r} for k,r in replay["refs"].items() if r["turn"]==22]))
    # In this fault scenario the L1 doesn't answer the question, so L0 is required.
    variants[-1]["expected"]["required"]=True
    mutate("Q19","unresolved-missed",lambda d:d.update(segments=[1]))
    mutate("Q03-L0","wrong-quote-id",lambda d:d.update(
        raw_calls=[{"returned":[{"id":k,**r} for k,r in replay["refs"].items() if r["turn"] in (1,2)]}],
        raw_injected=[{"id":k,**r} for k,r in replay["refs"].items() if r["turn"] in (1,2)]))
    mutate("Q10","alias-missed",lambda d:d.update(segments=[]))
    # Source-validation control is exercised in the worker, not reconstructed as gold.
    rejected = any(call.get("validation")=="InvalidSummary"
                   and "unsupported provenance" in call.get("failure_reason","")
                   for b in replay["boundaries"] for call in b["calls"])
    return [{"case_id":"CONTROL-source-id","kind":"actual_worker_observation",
             "detected":rejected if replay["metadata"]["mode"]=="mock" else None}] + [{
                 "case_id":r["case_id"],"kind":"grader_counterexample","detected":r["status"]=="fail",
                 "failure_reason":r["failure_reason"],
             } for r in assess_rows(variants, [
                 dict(id=v["case_id"], version="summary-eval-v1", domain="memory", mode="process_only",
                      metadata={"group":v["group"]}, steps=[dict(input=v["input"],
                          expectations={"process":{"summary":v["expected"]}})])
                 for v in variants
             ])]


def distribution(values):
    values = sorted(x for x in values if x is not None)
    return None if not values else {"n":len(values),"p50":median(values),"p95":values[ceil(len(values)*.95)-1]}


def summarize(rows,replay):
    groups = defaultdict(Counter)
    for row in rows:
        groups[row["group"]][row["status"]] += 1
    rr = [r for r in rows if r["group"]=="retrieval"]
    expected = [f"{r['case_id']}:{x}" for r in rr for x in r["expected"]]
    actual = [f"{r['case_id']}:{x}" for r in rr for x in (r["actual"] or [])]
    arms = [r["intermediate_data"] for r in rows if r["case_id"].startswith("Q") and r["group"]=="token_efficiency"]
    rebuilt = [r for r in rows if r["group"]=="overview_rebuild"]
    versions = {str(t):dict(Counter(r["status"] for r in rebuilt if r["input"]==t)) for t in range(10,101,10)}
    calls = [call for b in replay["boundaries"] for call in b["calls"]]
    return {"groups":dict(groups),"retrieval_micro":metrics(expected,actual),
            "regression_controls":regression_controls(rows,replay),
            "versions":versions,"summary_validation":dict(Counter(r.get("validation","unobserved") for r in calls)),
            "llm_summary_call_ms":distribution([r["ms"] for r in calls]),
            "history_on_ms":distribution([r["history_ms"] for r in arms]),
            "history_off_ms":distribution([r["history_ms_off"] for r in arms]),
            "recall_ms":distribution([r["recall_ms"] for r in arms]),
            "final_on_tokens":distribution([r["tokens"]["final_on"] for r in arms]),
            "final_off_tokens":distribution([r["tokens"]["final_off"] for r in arms]),
            "accuracy":{arm:dict(Counter(str(r["passed_"+arm]) for r in arms)) for arm in ("on","off")}}

"""Independent, deterministic discovery audit over real selector_eval Run artifacts.
No changes to the established Answer Eval verdict. The data metric validates
actual raw returned fields, label values, parameters and golden fixture value.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from decimal import Decimal, InvalidOperation
import re

ROOT=Path(__file__).resolve().parents[2]
CASES=ROOT/"agent_eval/cases/dynamic_akshare/selector_abc.jsonl"
DISCOVERY_CASES=CASES.with_name("tool_discovery_requirements.jsonl")
CATALOG=ROOT/"services/investment-data-platform/app/providers/catalog.json"


def equal(actual,expected):
    if isinstance(expected,str):
        return str(actual)==expected
    try:
        return actual is not None and Decimal(str(actual))==Decimal(str(expected))
    except (InvalidOperation,ValueError,TypeError):
        return False


def returned_fact(evidence,want):
    raw=evidence.get("source_raw_json")
    if not raw or evidence.get("source_interface")!=want["name"]:
        return None
    try:
        obj=json.loads(raw) if isinstance(raw,str) else raw
        data=obj["data"];rows=data["rows"]
    except (ValueError,KeyError,TypeError):
        return None
    for row in rows:
        if isinstance(row,list):
            row=dict(zip(data.get("columns",[]),row))
        if not isinstance(row,dict):
            continue
        if want["field"] in row and equal(row[want["field"]],want["value"]) and all(
                k in row and equal(row[k],v) for k,v in want["labels"].items()):
            return {k:row[k] for k in dict.fromkeys([*want["labels"],want["field"]])}
    return None


def generate_cases():
    catalog={r["name"]:r for r in json.loads(CATALOG.read_text("utf8"))["interfaces"]}
    rows=[json.loads(s) for s in CASES.read_text("utf8").splitlines() if s.strip()]
    return [{"id":r["id"],"question":r["question"],"needs":[
        {"need_id":f"{r['id']}-N{i+1}","metric":w["field"],"correct_interface":w["name"],
         "dataset_title":catalog[w["name"]]["description"].split("-")[-1],
         "acceptable_alternatives":[], "initial_expected":True,"runtime_allowed":True,
         "params":w["params"],"field":w["field"],"value":w["value"],"labels":w["labels"]}
        for i,w in enumerate(r["want"])]} for r in rows]


def cases():
    return [json.loads(s) for s in DISCOVERY_CASES.read_text("utf8").splitlines() if s.strip()]



def _agrees(event, audit):
    """Identity alone never overrides conflicting name, status or arguments."""
    return (event.get("tool"), event.get("status")) == (audit.get("tool"), audit.get("status")) and all(
        event.get(key) is None or audit.get(key) is None or event[key] == audit[key]
        for key in ("step", "tool_call_id", "args")
    )


def matched_audit_ends(timeline, audits):
    """Join explicit identities first; legacy IDs are reconstructed conservatively.

    The collector emits primary records in sequence order. For older exports,
    require a complete one-to-one alignment of that ordered stream (ignoring
    non-audited functions), consistent counts and any saved args. A lone
    name/status match in an incomplete or contradictory stream proves nothing.
    """
    ends = [(i, item) for i, item in enumerate(timeline) if item.get("event") == "tool_end"]
    matches, used, blocked = [], set(), set()
    for audit in audits:
        hits = [(i,e) for i,e in ends
                if any(audit.get(k) is not None and audit[k] == e.get(k)
                       for k in ("step","tool_call_id"))]
        if not hits:
            continue
        blocked.add(id(audit))
        if len(hits) == 1 and _agrees(hits[0][1], audit):
            i, event = hits[0]
            owners = [other for other in audits
                      if any(event.get(k) is not None and event[k] == other.get(k)
                             for k in ("step","tool_call_id"))]
            if len(owners) == 1:
                matches.append((i,audit))
                used.add(i)
    remaining = [a for a in audits if id(a) not in blocked]
    names = {a.get("tool") for a in remaining}
    legacy = [(i,e) for i,e in ends if i not in used and e.get("tool") in names
              and not any(e.get(k) is not None for k in ("step","tool_call_id"))]
    steps = [a.get("step") for a in remaining]
    if (len(legacy) == len(remaining) and all(type(x) is int for x in steps)
            and steps == sorted(set(steps))
            and all(_agrees(e,a) for (_,e),a in zip(legacy,remaining))):
        ordered = sorted(matches + [(i,a) for (i,_),a in zip(legacy,remaining)], key=lambda row: row[0])
        ordered_steps = [a.get("step") for _,a in ordered]
        if all(type(x) is int for x in ordered_steps) and ordered_steps == sorted(set(ordered_steps)):
            return ordered
    return sorted(matches, key=lambda row: row[0])


def _extension_starts(timeline, extensions):
    starts = [(i,t) for i,t in enumerate(timeline)
              if t.get("event") == "tool_start" and t.get("tool") == "discover_financial_tools"]
    result = {}
    legacy = not any(t.get("tool_call_id") is not None for _,t in starts) and not any(
        e.get("tool_call_id") is not None for e in extensions)
    for j,e in enumerate(extensions):
        call_id = e.get("tool_call_id")
        hits = [(i,t) for i,t in starts if call_id is not None and t.get("tool_call_id")==call_id]
        if (len(hits)==1 and sum(x.get("tool_call_id")==call_id for x in extensions)==1
                and hits[0][1].get("args",{}).get("query",e["query"])==e["query"]):
            result[j]=hits[0][0]
        elif legacy and len(starts)==len(extensions):
            i,t=starts[j]
            if t.get("args",{}).get("query",e["query"])==e["query"]:
                result[j]=i
    return result


def _verified_ids(fact, audit, want):
    """Use only this call's evidence which actually returned the gold fixture row."""
    valid = {str(row["evidence_id"]) for row in fact.get("matched_rows",[])
             if row.get("evidence_id") and isinstance(row.get("data"),dict)
             and want["field"] in row["data"] and equal(row["data"][want["field"]],want["value"])
             and all(k in row["data"] and equal(row["data"][k],v) for k,v in want["labels"].items())}
    valid &= {str(x) for x in fact.get("evidence_ids",[])}
    if "evidence_ids" in audit:
        return valid & {str(x) for x in audit.get("evidence_ids") or []}
    # Legacy artifacts lack a per-call evidence list. Only bind evidence
    # originally minted by the exact collector step; never infer reused IDs.
    step=audit.get("step")
    origin={e for e in valid if type(step) is int and re.fullmatch(r"E\d+-"+str(step),e)}
    return origin if len(origin)==1 else set()

def assess(run,spec):
    initial=(run.get("discovery_events") or [{}])[0]
    recalled={r["name"] for r in (run.get("selector") or {}).get("recall",[])}
    selected=set((run.get("selector") or {}).get("selected",[]))
    registered=set(initial.get("added",[]))
    offered={n for r in run["rounds"] for n in r["tool_names"]}
    calls=run.get("discovery_trace",[])
    extension=[e for e in calls if e["phase"]=="extension"]
    need_rows=[]
    for i,n in enumerate(spec["needs"]):
        acceptable={n["correct_interface"],*n["acceptable_alternatives"]}
        fact=(run.get("facts") or [])
        f=fact[i] if i<len(fact) else {}
        init=bool(acceptable&registered)
        targeted=[e for e in extension if any(t and t in e["query"] for t in
                    (n["correct_interface"],n["metric"],n.get("dataset_title")))]
        found=any(acceptable&{row["name"] for q in e["official_lookups"] for row in q["rows"]} for e in extension)
        targeted_found=any(acceptable&{row["name"] for q in e["official_lookups"] for row in q["rows"]} for e in targeted)
        extension_registered=any(acceptable&set(e.get("added",[])) for e in extension)
        need_rows.append({**n,"recalled":bool(acceptable&recalled),"jev_selected":bool(acceptable&selected),
                          "initial_registered":init,"runtime_targeted":not init and bool(targeted),
                          "runtime_targeted_found":not init and targeted_found,"runtime_found":not init and found,
                          "runtime_registered":not init and extension_registered,"ever_offered":bool(acceptable&offered),
                          "actual_success":bool(f.get("successful")),"data_satisfied":bool(f.get("data_satisfied")),
                          "evidence_ids":f.get("evidence_ids",[]),"matched_rows":f.get("matched_rows",[])})
    # Evaluate each runtime call against the *missing-at-the-time* schema.
    # A request for a failed already-active endpoint may be needed; when an
    # alternate interface isn't validated by the fixture, report unresolved
    # rather than asserting that the user's need was satisfied.
    ext_rows=[]
    # Map audit completions to emitted tool_end events without guessing from
    # an answer. Only a successful exact-scope audit and validated raw fixture
    # row can establish that fact was already available before discovery.
    from agent_eval.dynamic_tools.benchmark import selected_interface
    catalog={r["name"]:r for r in json.loads(CATALOG.read_text("utf8"))["interfaces"]}
    timeline=run.get("timeline",[])
    matched_ends=matched_audit_ends(timeline,run.get("audits",[]))
    starts=_extension_starts(timeline,extension)
    base_facts=run.get("facts") or []
    for j,e in enumerate(extension):
        before=set(e["active_before"]);added=set(e.get("added",[]))
        required={n["correct_interface"] for n in spec["needs"]}
        missing=required-before
        explicit=any(n in e["query"] for n in before)
        repeated=explicit and not added and not re.search(r"失败|不匹配|缺少|替代|错误|不全|failed|missing",e["query"],re.I)
        useful=bool(added&missing)
        satisfied_before=[]
        if j in starts:
            cutoff=starts[j]
            for n,fact in zip(need_rows,base_facts):
                if not n["data_satisfied"] or fact.get("name")!=n["correct_interface"]:continue
                defaults={p["name"]:p.get("default") for p in catalog[n["correct_interface"]]["parameters"] if p.get("default_known")}
                for i,audit in matched_ends:
                    name,params=selected_interface(audit)
                    ended_round=timeline[i].get("round")
                    started_round=timeline[cutoff].get("round")
                    same_round=ended_round is not None and started_round is not None and ended_round>=started_round
                    if (i<cutoff and not same_round and audit.get("status")=="ok"
                            and name==n["correct_interface"] and isinstance(params,dict)
                            and all(equal((defaults|params).get(k),v) for k,v in n["params"].items())
                            and _verified_ids(fact,audit,n)):
                        satisfied_before.append(n["need_id"]);break
        ext_rows.append({"query":e["query"],"missing_before":sorted(missing),"added":sorted(added),
                         "verified_needs_before":satisfied_before,
                         "repeat_active_exact":repeated,"required_gap_closed":useful,
                         "ineffective":not useful,
                         "confirmed_unnecessary":len(satisfied_before)==len(need_rows) and bool(need_rows)})
    return {"id":run["id"],"status":run["status"],"needs":need_rows,"runtime_calls":ext_rows}


def metrics(rows):
    n=[x for r in rows for x in r["needs"]]
    e=[x for r in rows for x in r["runtime_calls"]]
    missing=[x for x in n if not x["initial_registered"]]
    found=[x for x in missing if x["runtime_found"]]
    targeted=[x for x in missing if x["runtime_targeted"]]
    accepted=[x for x in n if x["jev_selected"]]
    # Report recall both over all actual initial gaps and among discovered
    # candidates; no-name results and timeouts remain in the denominator.
    def count(key,items):return sum(bool(x[key]) for x in items)
    return {"cases":len(rows),"needs":len(n),"initial_coverage":[count("initial_registered",n),len(n)],
            "top20_recall":[count("recalled",n),len(n)],"jev_recall":[count("jev_selected",n),len(n)],
            "runtime_found_all_gaps":[len(found),len(missing)],
            "runtime_targeted_recall":[count("runtime_targeted_found",targeted),len(targeted)],
            "initial_selected_registration":[count("initial_registered",accepted),len(accepted)],
            "runtime_registered_all_gaps":[count("runtime_registered",missing),len(missing)],
            "runtime_registration_success":[count("runtime_registered",found),len(found)],
            "data_satisfaction":[count("data_satisfied",n),len(n)],
            "repeat_active_exact":[count("repeat_active_exact",e),len(e)],
            "ineffective_discovery":[count("ineffective",e),len(e)],
            "confirmed_unnecessary":[count("confirmed_unnecessary",e),len(e)]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs",type=Path);p.add_argument("--out",type=Path);p.add_argument("--write-cases",action="store_true")
    a=p.parse_args()
    if a.write_cases:
        DISCOVERY_CASES.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in generate_cases()),"utf8")
    if a.runs:
        specs={r["id"]:r for r in cases()}
        rows=[assess(r,specs[r["id"]]) for s in a.runs.read_text("utf8").splitlines() if (r:=json.loads(s))]
        result={"metrics":metrics(rows),"cases":rows}
        if a.out:a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
        print(json.dumps(result["metrics"],ensure_ascii=False))

if __name__=="__main__":main()

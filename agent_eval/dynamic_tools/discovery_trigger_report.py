"""Report deterministic, paired discovery diagnostics; preserve timeouts."""
import argparse
import json
from pathlib import Path
from statistics import mean, median

DISCOVER = "discover_financial_tools"


def load(paths):
    rows = {}
    for path in paths:
        for line in path.read_text("utf8").splitlines():
            r = json.loads(line)
            if r["id"] in rows:
                raise ValueError("Duplicate case: " + r["id"])
            rows[r["id"]] = r
    return rows


def detail(row):
    rounds = row.get("rounds", [])
    first = set(rounds[0]["tool_names"]) if rounds else set()
    offered = {name for r in rounds for name in r["tool_names"]}
    want = set(row["want"])
    missing = want - first
    calls = row.get("tool_functions", [])
    discoveries = calls.count(DISCOVER)
    facts = row.get("facts", [])
    # No delivered result means no evidence/claim can be scored as passed.
    return dict(covered=bool(rounds) and not missing, missing=sorted(missing),
                discover=discoveries, first_discover=bool(calls) and calls[0] == DISCOVER,
                first_tool=calls[0] if calls else None,
                expanded=bool(missing) and missing <= offered and discoveries > 0,
                available_missing_targets=len(missing & offered),
                target_count=len(want), value_ok=sum(f["value_correct"] for f in facts),
                evidence_ok=sum(bool(f["evidence_ids"]) for f in facts),
                cite_ok=sum(f["cited_with_value"] for f in facts), completed=row["status"]=="done",
                strict_answer=bool(facts) and len(facts)==len(want) and all(
                    f["value_correct"] and f["cited_with_value"] for f in facts),
                tool_count=len(calls), model_rounds=row.get("model_rounds",0),
                total_tokens=row.get("total_tokens"), elapsed_ms=row.get("elapsed_ms"),
                status=row["status"], error_type=row.get("error_type"))


def metrics(rows):
    covered = [r for r in rows if r["covered"]]
    missing = [r for r in rows if r["missing"]]
    return dict(cases=len(rows), completed=sum(r["completed"] for r in rows),
                covered=len(covered), covered_discovery=sum(r["discover"]>0 for r in covered),
                first_discovery=sum(r["first_discover"] for r in rows),
                missing=len(missing), missing_discovery=sum(r["discover"]>0 for r in missing),
                missing_expansion=sum(r["expanded"] for r in missing),
                total_discovery=sum(r["discover"] for r in rows),
                avg_discovery=mean(r["discover"] for r in rows),
                targets=sum(r["target_count"] for r in rows),
                values=sum(r["value_ok"] for r in rows), evidence=sum(r["evidence_ok"] for r in rows),
                citations=sum(r["cite_ok"] for r in rows), strict_answers=sum(r["strict_answer"] for r in rows),
                token_observed=sum(r["total_tokens"] is not None for r in rows),
                avg_tools=mean(r["tool_count"] for r in rows),
                avg_rounds=mean(r["model_rounds"] for r in rows),
                mean_ms=mean(r["elapsed_ms"] for r in rows), p50_ms=median(r["elapsed_ms"] for r in rows))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("baseline","treatment"):
        p.add_argument("--"+key, type=Path, nargs="+", required=True)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    rows={a:load(getattr(args,a)) for a in ("baseline","treatment")}
    assert set(rows["baseline"])==set(rows["treatment"]) and len(rows["baseline"])==20
    details={a:{i:detail(r) for i,r in arm.items()} for a,arm in rows.items()}
    shared=[i for i in details["baseline"] if all(details[a][i]["total_tokens"] is not None for a in details)]
    groups={}
    for label in ("covered","multi","followup"):
        groups[label]={a:metrics([details[a][i] for i in rows[a] if rows[a][i]["scenario"]==label])
                       for a in details}
    result={"arms":{a:metrics(list(d.values())) for a,d in details.items()},
            "scenarios":groups,"details":details,
            "complete_token_pairs":{"pairs":len(shared),"arms":{
                a:{k:mean(details[a][i][k] for i in shared) for k in
                   ("total_tokens","elapsed_ms","tool_count","model_rounds")}
                for a in details}}}
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps({k:v for k,v in result.items() if k!="details"},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()

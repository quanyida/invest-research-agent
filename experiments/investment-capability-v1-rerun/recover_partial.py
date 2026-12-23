"""Assemble flushed native rows after an explicitly interrupted quota-blocked run."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT/"agent_eval/answer/cases/investment_capability_v1.jsonl"


def read_rows(path):
    return [(json.loads(line),line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def merge(out:Path):
    protocol=json.loads((out/"protocol.json").read_text("utf-8"))
    if protocol["gold_sha256"]!=digest(CASES):
        raise ValueError("case source changed after collection")
    ids=[case.get("case_id",case.get("id")) for case,_ in read_rows(CASES)]
    if len(ids)!=48 or len(set(ids))!=48:
        raise ValueError("expected 48 unique native benchmark cases")
    target=out/"live"
    target.mkdir()
    summary={}
    hashes=[]
    for arm in ("agent","baseline"):
        cases={}
        observed={}
        classifications={}
        parts=[]
        for i in range(protocol["shards"]):
            orig=out/f"shard-{i+1}"/arm
            paths={n:orig/n for n in ("cases.jsonl","observations.jsonl")}
            rows=read_rows(paths["cases.jsonl"])
            source=read_rows(paths["observations.jsonl"])
            order=[item["id"] for item,line in rows]
            delivered=[row["case"] for row,line in source]
            if delivered!=order[:len(delivered)] or any(row["step"]!=0 for row,line in source):
                raise ValueError("aborted shard does not have contiguous single-step flush order")
            for j,(case,line) in enumerate(rows):
                cid=case["id"]
                if cid in cases:
                    raise ValueError("duplicate case")
                cases[cid]=line
                if j<len(source):
                    row,raw=source[j]
                    classifications[cid]="observed"
                    observed[cid]=raw
                else:
                    # The first unflushed case may already have a provider request in flight.
                    status=("unobserved_at_quota_stop" if j==len(source) else "not_run_source_unavailable")
                    classifications[cid]=status
                    observed[cid]=json.dumps(dict(case=cid,step=0,input=case["steps"][0]["input"],
                        status=status, error_code=("TAVILY_PLAN_LIMIT_432_UNFLUSHED" if j==len(source)
                                                 else "TAVILY_PLAN_LIMIT_432_SKIP")),
                        ensure_ascii=False)
            parts.append({"shard":i+1,"observed":len(source),"files":{name:digest(p) for name,p in paths.items()}})
        if cases.keys()!=set(ids):
            raise ValueError("native case snapshots do not cover the locked scope")
        dest=target/arm
        dest.mkdir()
        for name,table in (("cases.jsonl",cases),("observations.jsonl",observed)):
            (dest/name).write_text("".join(table[cid]+"\n" for cid in ids),encoding="utf-8")
        run=dict(id=uuid4().hex,schema=1,created=str(datetime.now(timezone.utc)),
                 python=sys.version.split()[0],revision=protocol["revision"],dirty=False,source="api",
                 pack="investment",eval="answer",capture_outcome="interrupted_by_tavily_plan_limit",
                 source_shards=parts,files={name:digest(dest/name) for name in ("cases.jsonl","observations.jsonl")})
        (dest/"run.json").write_text(json.dumps(run,ensure_ascii=False)+"\n",encoding="utf-8")
        summary[arm]={"counts":dict(Counter(classifications.values())),"classification_by_case":classifications}
        hashes.append(run["files"]["cases.jsonl"])
    if hashes[0]!=hashes[1]:
        raise ValueError("arm case snapshots differ")
    (out/"capture-stop.json").write_text(json.dumps({"reason":"Tavily plan usage refusal (HTTP 432)",
        "unobserved_at_quota_stop":"First unflushed case of a sequential shard; may have started before cancellation; no answer/usage evidence.",
        "not_run_source_unavailable":"Appears after the first unflushed case in a sequential shard; not started.",
        "arms":summary},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({a:v["counts"] for a,v in summary.items()},ensure_ascii=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    merge(parser.parse_args().out)

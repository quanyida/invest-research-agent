"""Preserve exact complete Group A observations from one interrupted v2 run.

Diagnostic only. This utility does not launch services, create a native run
manifest, provide release evidence, or inspect credential files.
"""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from agent_eval.__main__ import read
from agent_eval.answer.capability import CASES, RUBRIC
from agent_eval.answer.capability_review import retrieval

IDS = tuple(f"IC-A{i:02}" for i in range(1,17))
ARMS = ("agent", "baseline")
MODEL = "deepseek/deepseek-v4.1-flash-1214"


def sha(x):
    return sha256(x).hexdigest()


def read_lines(path, key):
    rows = {}
    for line in path.read_bytes().splitlines(keepends=True):
        item = json.loads(line)
        cid = item[key]
        if cid in rows or not line.endswith(b"\n"):
            raise ValueError(f"duplicate or torn JSONL record: {path.name}/{cid}")
        rows[cid] = (item,line)
    return rows


def collect(source):
    protocol = json.loads((source/"protocol.json").read_bytes())
    if (protocol.get("live_collection_complete") is True
        or protocol.get("shared_calc") is not True
        or protocol.get("collection_kind") != "real_live"
        or protocol.get("locked",{}).get("LLM_MODEL") != MODEL
        or protocol.get("gold_sha256") != sha(CASES.read_bytes())
        or protocol.get("rubric_sha256") != sha(RUBRIC.read_bytes())):
        raise ValueError("input is not the expected incomplete v2 cohort with exact frozen case/rubric assets")
    all_cases = {r["id"]:r for r in read(CASES)}
    observed = {}
    for arm in ARMS:
        cases, observations, groups, origins = {}, {}, Counter(), []
        for shard in range(1,protocol["shards"]+1):
            folder = source/f"shard-{shard}"/arm
            case_path, obs_path = folder/"cases.jsonl", folder/"observations.jsonl"
            x,y = read_lines(case_path,"id"),read_lines(obs_path,"case")
            if cases.keys() & x.keys() or observations.keys() & y.keys() or not y.keys() <= x.keys():
                raise ValueError("shard ownership or uniqueness violation")
            cases.update(x)
            observations.update(y)
            origins.append(dict(shard=shard, cases_sha256=sha(case_path.read_bytes()),
                                observations_sha256=sha(obs_path.read_bytes())))
        if set(cases) != set(all_cases) or any(cases[k][0] != all_cases[k] for k in cases):
            raise ValueError(f"native normalized cases do not match {arm}")
        for k in observations:
            groups[k[3]]+=1
        for cid in IDS:
            r,line = observations[cid]
            c = cases[cid][0]
            if (r["status"] != "done" or r["step"] != 0 or r["input"] != c["steps"][0]["input"]
                or not r.get("answer") or r["research"]["answer"] != r["answer"]
                or not r.get("llm_calls") or retrieval(r,"A") != "fixed"
                or r["tool_calls"]):
                raise ValueError(f"not a clean exact Group A observation: {arm}/{cid}")
        raw = {name: b"".join(rows[k][1] for k in IDS)
               for name, rows in (("cases.jsonl",cases),("observations.jsonl",observations))}
        observed[arm] = (raw,dict(origins=origins, received=dict(groups), preserved=list(IDS),
                                 excluded_BC=groups["B"]+groups["C"],
                                 preserved_sha256={n:sha(b) for n,b in raw.items()}))
    return observed,dict(format="diagnostic_clean_A_preservation_v1",release_gate_eligible=False,
        reason="Interrupted Tavily quota cohort; never a native full-suite run or independent replicate.",
        source_revision=protocol["revision"],source_experiment=protocol["experiment_run"],
        source_protocol_sha256=sha((source/"protocol.json").read_bytes()),
        guidance="On quota restoration, start two entirely fresh runs for release; no B/C data reused.")


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path)
    args=p.parse_args()
    observed, manifest = collect(args.source)
    manifest["arms"]={a: meta for a,(_, meta) in observed.items()}
    if args.out:
        args.out.mkdir(parents=True,exist_ok=False)
        for a,(files,_) in observed.items():
            folder=args.out/a
            folder.mkdir()
            for filename,data in files.items():
                pth=folder/filename
                pth.write_bytes(data)
                if sha(pth.read_bytes()) != manifest["arms"][a]["preserved_sha256"][filename]:
                    raise OSError("post-publication byte hash mismatch")
        (args.out/"preservation.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n","utf8")
    print(json.dumps(manifest,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

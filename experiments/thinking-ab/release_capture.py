"""Preserve paired execution evidence without publishing fetched third-party bodies."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

NAMES = ("run-manifest.json","offline-l1.json","http-runs.jsonl")
WIRES = ("gateway-off.jsonl","gateway-on.jsonl")
FIXTURE_TOOLS = {"search_conversation_history","search_conversation_messages","Skill","skill"}


def label(r):
    return r.get("arm"),r.get("case_id"),r.get("repetition")


def compact(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def sanitize(rows):
    names={}
    for row in rows:
        for call in row.get("tool_calls", ()):
            ident=call.get("id")
            if ident:
                names[label(row)+(ident,)]=call.get("tool")
    for row in rows:
        for result in row.get("tool_results", ()):
            name=names.get(label(row)+(result.get("tool_call_id"),))
            if name not in FIXTURE_TOOLS:
                raw=compact(result.get("output")).encode("utf8")
                result["output"]=compact({"non_fixture_output":"body withheld","tool":name,
                                           "original_bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()})
    return rows


def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--input",type=Path,required=True)
    args.add_argument("--out",type=Path,required=True)
    cfg=args.parse_args()
    cfg.out.mkdir(parents=True,exist_ok=False)
    for name in NAMES:
        shutil.copyfile(cfg.input/name,cfg.out/name)
    for name in WIRES:
        rows=[json.loads(x) for x in (cfg.input/name).read_text("utf8").splitlines() if x.strip()]
        data="".join(compact(r)+"\n" for r in sanitize(rows))
        (cfg.out/name).write_text(data,"utf8")


if __name__=="__main__":
    main()

"""Independent Long-term Memory Eval entry point."""
from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json

from ..__main__ import clean
from .paths import LONG_TERM, ROOT


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def write(path,value):
    with path.open("x",encoding="utf-8") as stream:
        json.dump(clean(value),stream,ensure_ascii=False,default=str,indent=2,allow_nan=False)
        stream.write("\n")


def legacy_report(out, recordings):
    from .review import replay
    from .cases import load_cases, probes
    manifest = read(LONG_TERM/"manifest.json")
    for name,row in manifest.items():
        path = LONG_TERM/name
        if sha256(path.read_bytes().replace(b"\r\n",b"\n")).hexdigest() != row["sha256"]:
            raise ValueError("frozen long-term dataset changed: "+name)
    main = load_cases(LONG_TERM/"main/cases.jsonl")
    probe_count = sum(len(probes(c)) for c in main)
    if (len(main), probe_count) != (45, 49):
        raise ValueError("unexpected coverage in Main")
    # The nine historical specialties never had a unified executable suite in
    # main. Keep their definitions and archived evidence, not invented results.
    archive = ROOT/"记忆服务测试结果/fixes-retest-2026-12-14-01"
    current = ROOT/"记忆服务测试结果/current-2026-12-14-01"
    specialty = read(archive/"special_results.json")
    specialty["T07"] = read(archive/"t07_result.json")
    specialty["T08"] = read(archive/"t08_results.json")
    if set(specialty) != {f"T{x:02}" for x in range(1,10)}:
        raise ValueError("missing archived specialty")
    out.mkdir()
    # Do not include raw historical user/tenant details in this new report.
    specialties = {k:{"source":"historical_only","archived_verdict":v.get("verdict",v.get("status")),
                     "rerun":False} for k,v in sorted(specialty.items())}
    result = {"eval":"long_term_memory","main":{"cases":len(main),"probes":probe_count,
              "frozen_sha256":manifest["main/cases.jsonl"]["sha256"]},
              "trace":{"cases":manifest["trace/cases.jsonl"]["rows"]},
              "smoke":{"natural":manifest["special/memory.jsonl"]["rows"],"seeded":manifest["special/seeded.jsonl"]["rows"]},
              "special":specialties,
              "archived_sources":[archive.relative_to(ROOT).as_posix(),current.relative_to(ROOT).as_posix()],
              "source":"frozen_v3_replay" if recordings else "inventory_and_archived_specialty"}
    if recordings:
        replay(recordings,out/"scores")
        result["scores"]={}
        for version in (1,2):
            r=read(out/"scores"/f"v{version}.json")
            result["scores"][f"v{version}"]={k:r[k] for k in ("passed","failed","unknown","coverage","rated","expected")}
    write(out/"report.json",result)
    lines=["# Long-term Memory Eval","",f"45 例 / 49 探针；9 项历史专项；Trace 独立。",
           f"来源：{result['source']}。历史专项未在线重跑。"]
    for key,value in result.get("scores",{}).items():
        lines.append(f"- {key}: {value['passed']} 通过，{value['failed']} 失败，{value['unknown']} 未知；覆盖 {value['coverage']:.1%}。")
    (out/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return result


def main(argv=None):
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("all", "long-term"), default="all")
    parser.add_argument("--out", type=Path, required=True, help="New report directory")
    parser.add_argument("--long-term-replay", type=Path, nargs="+", metavar="RECORDINGS")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True,exist_ok=False)
    digest={"generated":datetime.now(timezone.utc),"reports":{}}
    if args.suite in ("all","long-term"):
        legacy_report(args.out/"long-term",args.long_term_replay)
        digest["reports"]["long-term"]="long-term/report.json"
    write(args.out/"index.json",digest)
    print(args.out)
    return 0


if __name__=="__main__":
    raise SystemExit(main())

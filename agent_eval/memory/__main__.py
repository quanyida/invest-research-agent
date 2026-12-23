"""Independent Memory Eval entry points; never mix the two suites' scores."""
from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json

from ..__main__ import clean
from .paths import LONG_TERM, ROOT, SUMMARY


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


def summary_report(out,collected):
    from .summary_score import score,summarize
    out.mkdir()
    v2=collected.get("protocol")=="conversation-history-v2"
    if v2:
        from .history_score import score_v2,summarize_v2
        rows=score_v2(collected)
        report=summarize_v2(rows,collected)
    else:
        rows=score(collected)
        report=summarize(rows,collected)
    report.update(eval="conversation_summary",metadata=collected["metadata"],
                  fixture_hashes={p.relative_to(SUMMARY).as_posix():sha256(p.read_bytes()).hexdigest()
                    for p in sorted(SUMMARY.rglob("*.jsonl"))},
                  total_cases=len(rows))
    write(out/"report.json",report)
    write(out/"collection.json",collected)
    with (out/"cases.jsonl").open("x",encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(clean(row),default=str,ensure_ascii=False,allow_nan=False)+"\n")
    t=report["retrieval_micro"]
    lines=["# Conversation Summary Eval","",
           f"模式：{report['metadata']['mode']}；真实模型：{report['metadata']['actual_model'] or '未调用'}。",
           f"共 {len(rows)} 项检查。分段 Precision {t['precision']:.1%} / Recall {t['recall']:.1%} / F1 {t['f1']:.1%}。",
           "", "| 类别 | 通过 | 失败 | 未知 |","|---|---:|---:|---:|"]
    for group,c in report["groups"].items():
        lines.append(f"| {group} | {c.get('pass',0)} | {c.get('fail',0)} | {c.get('unknown',0)} |")
    if v2:
        lines += ["", "## V2 Agent Tool Selection", str(report["answer_accuracy"]),
                  "L2 cohorts are retired (N/A, not passes). See per-case tool traces in cases.jsonl."]
    else:
        lines += ["", "## Final A/B Answers", str(report["accuracy"]), "", "## Overview Rebuild"]
        for version,counts in report["versions"].items():
            lines.append(f"- Turn {version}: {dict(counts)}")
    lines += ["","## 失败与未知项",""]
    for row in rows:
        if row["status"]!="pass":
            lines.append(f"- {row['case_id']}：{row['failure_reason']}")
    (out/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return report


def main(argv=None):
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--suite",choices=("all","long-term","conversation-summary"),default="all")
    parser.add_argument("--mode",choices=("mock","live"),default="mock",help="Conversation Summary mode only")
    parser.add_argument("--out",type=Path,required=True,help="New report directory")
    parser.add_argument("--pg-bin",type=Path,help="PostgreSQL initdb/pg_ctl directory (otherwise PATH)")
    parser.add_argument("--env-file",type=Path,help="Read only LLM settings for real model calls")
    parser.add_argument("--long-term-replay",type=Path,nargs="+",metavar="RECORDINGS")
    parser.add_argument("--summary-replay",type=Path,help="Rescore a previously captured collection without more calls")
    parser.add_argument("--strict",action="store_true",help="exit 1 on scored failures in the summary suite")
    args=parser.parse_args(argv)
    if args.suite=="long-term" and args.summary_replay:
        parser.error("--summary-replay requires Conversation Summary")
    args.out.mkdir(parents=True,exist_ok=False)
    digest={"generated":datetime.now(timezone.utc),"reports":{}}
    if args.suite in ("all","long-term"):
        legacy_report(args.out/"long-term",args.long_term_replay)
        digest["reports"]["long-term"]="long-term/report.json"
    failed=False
    if args.suite in ("all","conversation-summary"):
        from .summary_collect import collect
        data=read(args.summary_replay) if args.summary_replay else collect(args.mode,args.pg_bin,args.env_file)
        report=summary_report(args.out/"conversation-summary",data)
        digest["reports"]["conversation-summary"]="conversation-summary/report.json"
        digest["summary_mode"]=report["metadata"]["mode"]
        failed=any(g.get("fail",0) for g in report["groups"].values())
        print("Conversation Summary",report["metadata"]["mode"],report["groups"])
    write(args.out/"index.json",digest)
    print(args.out)
    return int(args.strict and failed)


if __name__=="__main__":
    raise SystemExit(main())

"""Audit the fixed REQ-EVAL-014 cohort. Never change formal verdicts."""
import argparse
from collections import Counter
import csv
from functools import partial
import json
from pathlib import Path
import sys

from ..core import assess, model_judge
from ..__main__ import read, save
from ..core.report import RESULT_METADATA
from .reference import citation_ids
from .investment import ROOT, invoke
from .investment_report import summarize

NOTES = ROOT / "cases/investment_v2_audit.tsv"
LABELS = {"业务", "数据", "评分"}


def signals(obs, cutoff):
    research = obs["research"]
    evidence = research.get("evidence", [])
    cited = {int(ref.split("-")[1]) for ref in citation_ids(obs.get("answer") or "")}
    late = [e["seq"] for e in evidence if e["seq"] in cited
            and str(e.get("source_published_at") or "")[:10] > cutoff]
    return dict(tools=(obs.get("usage") or {}).get("tool_calls"),
                records=len(evidence),
                limited=sum("call failed, status: 429" in str(e.get("raw_excerpt")) for e in evidence),
                late=late, answer_quality=obs.get("answer_quality") or "unknown")


def notes_for(ids, path=NOTES):
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    notes = {r["id"]: r for r in rows}
    if len(notes) != len(rows) or set(notes) != set(ids):
        raise ValueError("missing, duplicate or extra review")
    for row in rows:
        secondary = set() if row["次因"] == "无" else set(row["次因"].split("、"))
        if (row["主因"] not in LABELS or secondary - LABELS or row["主因"] in secondary
                or not row["复核依据"] or not row["建议验证"]):
            raise ValueError("invalid review: " + row["id"])
    return notes


def verify(root):
    final = root / "v24"
    archived, = read(final / "summary.json")
    legacy = all("degraded" in scene for scene in archived["scenes"].values())
    summary = summarize(root / "full", final, legacy_quality=legacy)
    if summary != archived or summary["counts"] != {
            "fail": 52, "unknown": 8, "pass": 40}:
        raise ValueError("unexpected REQ-EVAL-014 baseline")
    selected = {}
    for scene in summary["scenes"]:
        folder = final / scene
        report, = read(folder / "score/report.json")
        cases = read(folder / "run/cases.jsonl")
        rows = read(folder / "run/observations.jsonl")
        obs = {(r["case"], r["step"]): r for r in rows}
        order = [(c["id"], i) for c in cases for i in range(len(c["steps"]))]
        if order != [(r["case"], r["step"]) for r in rows]:
            raise ValueError("incomplete or reordered observations")
        cache, = read(folder / "verdicts.json")
        replay = assess(cases, obs, report["profile"], {"judge": model_judge(cache)},
                        rubric=report["rubric"])
        if "evaluation_statuses" not in report:
            # REQ-EVAL-014 predates result metadata. Keep every original field in the comparison.
            for case in replay["cases"]:
                for step in case["steps"]:
                    for check in step["checks"]:
                        for key in RESULT_METADATA:
                            del check[key]
        if replay["cases"] != report["cases"] or replay["cases"] != read(folder / "score/results.jsonl"):
            raise ValueError("verdict replay mismatch: " + scene)
        for case in replay["cases"]:
            if case["status"] != "pass":
                step = case["steps"][-1]
                check, = step["checks"]
                selected[case["id"]] = case, check, obs[case["id"], step["index"]]
    return selected


def audit(root, out, diagnose=False):
    data = verify(root)
    notes = notes_for(data)
    out.mkdir(parents=True)
    records = []
    if diagnose:
        sys.path.insert(0, str(ROOT.parent.parent / "services/agent-service"))
        judge = model_judge({}, partial(invoke, diagnostic=True))
    for cid, note in notes.items():
        case, check, obs = data[cid]
        spec = check["config"]
        record = dict(note, status=case["status"], score=case["score"], hard=check.get("hard", []),
                      reason=check["reason"], **signals(obs, spec["expected"]["cutoff"]))
        records.append(record)
        if diagnose and case["status"] == "unknown":
            verdict = judge(obs["research"], dict(spec, version="diagnostic-015"))
            save(out / (cid + ".json"), dict(id=cid, verdict=verdict))
    counts = {status: dict(Counter(r["主因"] for r in records if r["status"] == status))
              for status in ("fail", "unknown")}
    summary = dict(primary=counts, no_tool=sum(r["tools"] == 0 for r in records),
                   limited_cases=sum(bool(r["limited"]) for r in records),
                   limited_records=sum(r["limited"] for r in records),
                   late_cases=[r["id"] for r in records if r["late"]],
                   answer_quality=Counter(r["answer_quality"] for r in records))
    save(out / "audit.jsonl", *records)
    save(out / "summary.json", summary)
    lines = ["# REQ-EVAL-015 · 逐题复核", "",
             "下表保留原判。工具调用取末轮 usage，限流按返回 429 的记录数统计，晚引为超过研究截止日的引用序号。",
             "", "| 用例 | 原判 | 主因 | 次因 | 工具调用 | 证据记录 | 限流 | 晚引 | 复核依据 | 建议验证 |",
             "|---|---|---|---|---:|---:|---:|---|---|---|"]
    for r in records:
        lines.append("| " + " | ".join(str(r[k]) for k in (
            "id", "status", "主因", "次因", "tools", "records", "limited", "late", "复核依据", "建议验证")) + " |")
    (out / "audit.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--diagnose", action="store_true", help="online judge only for unknowns")
    args = parser.parse_args()
    audit(args.root, args.out, args.diagnose)

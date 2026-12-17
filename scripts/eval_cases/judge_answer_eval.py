"""Claim-level hybrid evaluation of REQ-EVAL-005 frozen records."""
import argparse
import json
from pathlib import Path
from statistics import mean

from .run_answer_eval import WEIGHTS, read_rows
from agent_eval.judge import compute, digest, evaluate, judge, prepare, review_batch


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--only")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--judge", action="store_true")
    mode.add_argument("--reviews", type=Path)
    args = parser.parse_args(argv)
    rows = read_rows(args.frozen)
    if args.only:
        keys = [k.strip() for k in args.only.split(",")]
        if len(set(keys)) != len(keys) or set(keys) - rows.keys():
            parser.error("题号重复或不存在")
        rows = {k: rows[k] for k in keys}
    args.out.mkdir(parents=True, exist_ok=False)
    path = args.reviews or args.out / "reviews.jsonl"
    if args.judge:
        review_batch(rows.values(), path)
    records = read_rows(path) if path.stat().st_size else {}
    results = []
    for key in sorted(rows):
        result = evaluate(rows[key], records.get(key))
        result["question"] = rows[key]["question"]
        result["run_id"] = rows[key].get("run_id")
        results.append(result)
    scored = [r for r in results if r["dimensions"]]
    summary = dict(total=len(results), scored=len(scored), passed=sum(r["passed"] for r in results),
                   mean_score=round(mean(r["score"] for r in scored), 2) if scored else None,
                   dimensions={k: round(mean(r["dimensions"][k] for r in scored), 2)
                               for k in WEIGHTS} if scored else {})
    report = dict(summary=summary, weights=WEIGHTS, results=results)
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    lines = ["# Answer Eval · 冻结证据一致性", "",
             f"共 {len(results)} 题，可评分 {len(scored)} 题，通过 {summary['passed']} 题。"
             f"可评分均分 {summary['mean_score'] if scored else 'N/A'}。", "",
             "事实分反映与提供材料的一致性。未评分题计入总题数，均分只覆盖可评分题。", "",
             "|题号|得分|" + "|".join(WEIGHTS) + "|结果|", "|---|" + "---:|" * 7 + "---|"]
    for r in results:
        status = "通过" if r["passed"] else "、".join(r["gates"]) or "分数未达标"
        score = r["score"] if r["dimensions"] else "—"
        dims = "|".join(str(r["dimensions"].get(k, "—")) for k in WEIGHTS)
        lines.append(f"|{r['id']}|{score}|{dims}|{status}|")
    for r in scored:
        lines.extend(["", f"## {r['id']}", "", r["question"], "", r["rationale"], ""])
        for c in r["claims"]:
            label = "、".join(c["errors"]) or "通过"
            lines.append(f"- {label} · {c['text']} · {','.join(c['resolved_refs'])} · {c['reason']}")
    (args.out / "report.md").write_text("\n".join(lines) + "\n", "utf8")
    print(lines[2])
    return int(summary["passed"] != len(results))


if __name__ == "__main__":
    raise SystemExit(main())

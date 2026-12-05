"""按 LongMemEval 官方口径（recall_all / ndcg_any）计算检索指标。

用法：
    python calc_official_metrics.py --jsonl <明细.jsonl> [--out <汇总.json>]

官方口径与评测脚本内 recall@k 的区别：
    recall@k      —— 命中比例（2 个 gold 中命中 1 个记 0.5）
    recall_all@k  —— 全部 gold 都进 top-k 才记 1，否则 0
    ndcg_any@k    —— 取最优命中排名 r，记 1/log2(r+1)；无命中记 0

注意：@1 的 recall_all 对多 gold 题结构性为 0（一个位置放不下两个），
引用时应以 @5 / @10 为准。
"""

import argparse
import json
import math
from collections import Counter, defaultdict


def rank_of(row, gid):
    v = row.get("ranks", {}).get(gid)
    return v if isinstance(v, int) else None


def recall_all(row, k):
    gold = row.get("gold") or []
    if not gold:
        return None
    ok = all((rank_of(row, g) is not None and rank_of(row, g) <= k) for g in gold)
    return 1.0 if ok else 0.0


def ndcg_any(row, k):
    hits = [rank_of(row, g) for g in row.get("gold") or []]
    hits = [h for h in hits if h is not None]
    if not hits:
        return 0.0
    best = min(hits)
    if best > k:
        return 0.0
    return 1.0 / math.log2(best + 1)


def aggregate(rows):
    out = {"n": len(rows)}
    for k in (1, 5, 10):
        vals = [v for v in (recall_all(r, k) for r in rows) if v is not None]
        out[f"recall_all@{k}"] = round(sum(vals) / len(vals), 4) if vals else None
        out[f"ndcg_any@{k}"] = round(sum(ndcg_any(r, k) for r in rows) / len(rows), 4)
    out["recall_mean@1"] = round(sum(r.get("recall@1", 0) for r in rows) / len(rows), 4)
    out["recall_mean@5"] = round(sum(r.get("recall@5", 0) for r in rows) / len(rows), 4)
    out["recall_mean@10"] = round(sum(r.get("recall@10", 0) for r in rows) / len(rows), 4)
    out["any@1"] = round(sum(r.get("any@1", 0) for r in rows) / len(rows), 4)
    out["any@5"] = round(sum(r.get("any@5", 0) for r in rows) / len(rows), 4)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jsonl", default=r"F:\个人知识库\projects\投研Agent\.eval_data\lme_eval_chunk60_k10.jsonl")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.jsonl, encoding="utf-8") if l.strip()]
    gold_dist = Counter(len(r.get("gold") or []) for r in rows)
    multi = [r for r in rows if len(r.get("gold") or []) > 1]

    result = {
        "jsonl": args.jsonl,
        "n": len(rows),
        "abstention_excluded": sum(1 for r in rows if r["question_id"].endswith("_abs")),
        "gold_count_distribution": dict(sorted(gold_dist.items())),
        "multi_gold_questions": len(multi),
        "multi_gold_ratio": round(len(multi) / len(rows), 4),
        "overall": aggregate(rows),
        "by_type": {},
    }

    by = defaultdict(list)
    for r in rows:
        by[r["question_type"]].append(r)
    for t in sorted(by):
        result["by_type"][t] = aggregate(by[t])

    # 多 gold 题里“只命中一部分”的数量（解释两套口径的差距）
    partial = {}
    for k in (5, 10):
        partial[f"@{k}"] = sum(
            1 for r in multi
            if any((rank_of(r, g) is not None and rank_of(r, g) <= k) for g in r["gold"])
            and not all((rank_of(r, g) is not None and rank_of(r, g) <= k) for g in r["gold"])
        )
    result["multi_gold_partial_hits"] = partial

    print(f"题数 {result['n']}  多gold题 {len(multi)} ({result['multi_gold_ratio']:.1%})")
    hdr = f"{'':28s} {'n':>4s} {'r_all@1':>8s} {'r_all@5':>8s} {'r_all@10':>9s} {'ndcg@1':>8s} {'ndcg@5':>8s} {'ndcg@10':>8s}"
    print(hdr)
    for name, d in [("OVERALL", result["overall"])] + list(result["by_type"].items()):
        print(f"{name:28s} {d['n']:4d} {d['recall_all@1']:8.4f} {d['recall_all@5']:8.4f} "
              f"{d['recall_all@10']:9.4f} {d['ndcg_any@1']:8.4f} {d['ndcg_any@5']:8.4f} {d['ndcg_any@10']:8.4f}")
    print("多gold只命中部分:", result["multi_gold_partial_hits"])

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print("已写入:", args.out)


if __name__ == "__main__":
    main()

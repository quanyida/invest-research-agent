"""记忆检索离线评估：Recall@5 / Recall@10 / MRR。

用法（仓库根目录）：

    .venv/Scripts/python.exe scripts/eval_memory_retrieval.py --conversation <id> --cases <json>

    # PowerShell
    .\\.venv\\Scripts\\python.exe scripts\\eval_memory_retrieval.py `
        --conversation c1b918fa-3224-4c43-98c5-40a80a9dedba `
        --cases scripts\\eval_cases\\memory_retrieval_sample.json

评测集格式（JSON 数组）：

    [
      {"query": "毛利率口径", "expected": ["毛利率", "40.74"]},
      {"query": "研发费用率", "expected": ["研发费用率"]}
    ]

判定规则：某条结果正文包含 `expected` 中**任意一个**关键词即算命中；
`expected` 为空表示该问题应当无命中（只统计空结果率，不进 Recall）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
for extra in (
    ROOT,
    ROOT / "services" / "agent-service",
    ROOT / "services" / "api-service",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))


def recall_at_k(ranked: Sequence[str], expected: Sequence[str], k: int) -> float:
    """命中的期望关键词数 / 期望关键词总数，只看前 k 条。"""
    if not expected:
        return 0.0
    window = "\n".join(ranked[:k])
    hits = sum(1 for keyword in expected if keyword and keyword in window)
    return hits / len(expected)


def reciprocal_rank(ranked: Sequence[str], expected: Sequence[str]) -> float:
    if not expected:
        return 0.0
    for index, content in enumerate(ranked, start=1):
        if any(keyword and keyword in content for keyword in expected):
            return 1.0 / index
    return 0.0


def evaluate(
    cases: Iterable[dict[str, Any]],
    ranker: Any,
) -> dict[str, Any]:
    """``ranker(query) -> list[str]``：返回按相关度排序的正文列表。"""
    rows: list[dict[str, Any]] = []
    for case in cases:
        query = str(case.get("query") or "")
        expected = [str(item) for item in case.get("expected") or []]
        ranked = list(ranker(query) or [])
        rows.append(
            {
                "query": query,
                "expected": expected,
                "returned": len(ranked),
                "recall@5": round(recall_at_k(ranked, expected, 5), 4),
                "recall@10": round(recall_at_k(ranked, expected, 10), 4),
                "mrr": round(reciprocal_rank(ranked, expected), 4),
                "empty": not ranked,
            }
        )
    scored = [row for row in rows if row["expected"]]
    summary = {
        "cases": len(rows),
        "scored_cases": len(scored),
        "recall@5": round(
            sum(row["recall@5"] for row in scored) / len(scored), 4
        )
        if scored
        else 0.0,
        "recall@10": round(
            sum(row["recall@10"] for row in scored) / len(scored), 4
        )
        if scored
        else 0.0,
        "mrr": round(sum(row["mrr"] for row in scored) / len(scored), 4)
        if scored
        else 0.0,
        "empty_rate": round(
            sum(1 for row in rows if row["empty"]) / len(rows), 4
        )
        if rows
        else 0.0,
    }
    return {"summary": summary, "rows": rows}


def _live_ranker(conversation_id: str, top_k: int) -> Any:
    from agent_service.infrastructure.database.session import agent_tenant_scope
    from agent_service.memory.retrieval import retrieve_memories
    from packages.env import ROOT as repo_root  # noqa: F401

    import os

    tenant = os.environ.get("EVAL_TENANT_ID") or input("tenant_id: ").strip()
    user = os.environ.get("EVAL_USER_ID") or input("user_id: ").strip()

    def ranker(query: str) -> list[str]:
        with agent_tenant_scope(tenant, user) as db:
            result = retrieve_memories(
                db,
                conversation_id=conversation_id,
                query=query,
                tenant_id=tenant,
                user_id=user,
                source_types="all",
                top_k=top_k,
            )
        return [memory.content for memory in result.memories]

    return ranker


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="记忆检索 Recall/MRR 评估")
    parser.add_argument("--conversation", required=True, help="会话 ID")
    parser.add_argument("--cases", required=True, help="评测集 JSON 路径")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--out", default="", help="结果输出 JSON 路径")
    args = parser.parse_args(argv)

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    report = evaluate(cases, _live_ranker(args.conversation, args.top_k))

    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    for row in report["rows"]:
        print(
            f"- {row['query']}: R@5={row['recall@5']} "
            f"R@10={row['recall@10']} MRR={row['mrr']} returned={row['returned']}"
        )
    if args.out:
        Path(args.out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

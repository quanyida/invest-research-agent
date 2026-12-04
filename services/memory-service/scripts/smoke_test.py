# -*- coding: utf-8 -*-
"""冒烟测试：写入 4 条中文记忆，再按语义检索，验证召回与去重。"""
from __future__ import annotations

import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8765"
UID = "smoke-user-001"

MEMORIES = [
    ("profile", "用户的交易风格是左侧交易，不追高，习惯在回调时分批建仓"),
    ("profile", "用户当前持有 MXL，成本价 28 美元，仓位约占组合的 12%"),
    ("viewpoint", "用户判断 NVDA 在 2026Q4 会因为 CPO 光模块放量超预期，看好到 210 美元"),
    ("fact", "2026 年 11 月美联储降息 25 个基点，联邦基金利率降到 3.75%"),
]

QUERIES = [
    "我平时的交易习惯是什么",
    "英伟达后面还能涨吗",
    "MXL 我的成本是多少",
    "最近美联储利率怎么变的",
]


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=60)

    health = client.get("/health").json()
    print(f"[health] {health}\n")

    print("[add]")
    ids = []
    for kind, content in MEMORIES:
        t0 = time.time()
        r = client.post("/memories", json={
            "user_id": UID, "content": content, "kind": kind,
        })
        r.raise_for_status()
        d = r.json()
        ids.append(d["id"])
        print(f"  {kind:10} {time.time()-t0:5.2f}s  deduped={d['deduped']}  {content[:28]}")

    print("\n[dedupe] 重复写入第一条")
    r = client.post("/memories", json={
        "user_id": UID, "content": MEMORIES[0][1], "kind": "profile",
    }).json()
    print(f"  deduped={r['deduped']}  score={r.get('score')}")

    print("\n[search]")
    for q in QUERIES:
        r = client.post("/search", json={
            "user_id": UID, "query": q, "top_k": 3,
        })
        r.raise_for_status()
        d = r.json()
        print(f"\n  Q: {q}")
        for h in d["hits"]:
            print(f"    {h['score']:.4f}  [{h['kind']}] {h['content'][:40]}")

    print("\n[delete] 删掉第一条")
    r = client.delete(f"/memories/{ids[0]}", params={"user_id": UID})
    print(f"  {r.status_code} {r.json()}")

    print("\n[search 验证删除生效]")
    r = client.post("/search", json={
        "user_id": UID, "query": "我的交易习惯", "top_k": 3,
    }).json()
    print(f"  剩余命中 {r['count']} 条")

    print("\n[隔离] 另一个 user_id 查同一个 query")
    r = client.post("/search", json={
        "user_id": "smoke-user-002", "query": "我的交易习惯", "top_k": 3,
    }).json()
    print(f"  命中 {r['count']} 条（应为 0）")

    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

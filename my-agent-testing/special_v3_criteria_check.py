"""专项验证：/v3/context 历史筛选条件指代召回修复。

覆盖交接文档：指代变体、向量兜底、负向不串、跨用户/跨租户隔离、预算档位。
用独立合成用户写入一条 investment_preference，测完清理。
"""
from __future__ import annotations

import json
import uuid

import httpx

BASE = "http://127.0.0.1:8765"
TENANT = "s01-criteria-check-" + uuid.uuid4().hex[:8]
USER = "s01-user-" + uuid.uuid4().hex[:8]
OTHER_USER = "s01-other-" + uuid.uuid4().hex[:8]
OTHER_TENANT = "s01-other-t-" + uuid.uuid4().hex[:8]
CRITERIA = "用户明确将三项财务指标作为核心选股标准：营收增速转正、毛利率同比回升、海外收入占比超过30%"
SRC_REQ = str(uuid.uuid4())

client = httpx.Client(base_url=BASE, timeout=40,
                      headers={"NO_PROXY": "127.0.0.1,localhost"})
results: list[dict] = []


def write(user: str, tenant: str, content: str, mtype: str = "investment_preference",
          src_kind: str = "user_explicit", src_req: str | None = SRC_REQ) -> str | None:
    r = client.post("/v3/memories", json={
        "user_id": user, "tenant_id": tenant, "memory_type": mtype,
        "subject": "投资画像", "content": content, "confidence": 1.0,
        "source_kind": src_kind, "source_request": src_req,
        "event_key": "criteria-check-" + uuid.uuid4().hex,
    })
    if r.status_code != 200:
        print("WRITE FAIL", r.status_code, r.text[:200])
        return None
    return r.json().get("id")


def ctx(query: str, *, user: str = USER, tenant: str = TENANT, budget: int = 1800,
        task_type: str = "chat") -> dict:
    r = client.post("/v3/context", json={
        "user_id": user, "tenant_id": tenant, "query": query,
        "budget": budget, "task_type": task_type,
    })
    r.raise_for_status()
    return r.json()


def has_criteria(text: str) -> bool:
    return "营收增速" in text and "毛利率" in text and "海外收入" in text


def record(name: str, ok: bool, evidence: str) -> None:
    results.append({"item": name, "result": "通过" if ok else "不通过", "evidence": evidence})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {evidence}")


def main() -> None:
    mid = write(USER, TENANT, CRITERIA)
    record("写入三条件投资偏好", bool(mid), f"id={mid} source_request={SRC_REQ}")
    if not mid:
        return

    # 1) 指代变体 + 向量兜底：这些 query 无任何原条件词，向量召回命中不了，只能靠独立兜底通道
    for name, q in [
        ("正向-这个逻辑", "前面我们讨论的个股还有哪些符合这个逻辑"),
        ("正向-这些条件", "这些条件还有哪些股票符合"),
        ("正向-那套标准", "按上次那套标准筛选"),
    ]:
        d = ctx(q)
        t = d["text"]
        src = SRC_REQ in t
        record(name, has_criteria(t) and src,
               f"chars={d['chars']} 三条件={has_criteria(t)} source_request可回读={src}")

    # 向量兜底：query 无任何原条件词（向量相似度必然低），独立 SQL 通道仍能召回。
    # 用带名词的指代触发 criteria_reference，验证不依赖 query 向量命中。
    d = ctx("前面讨论的个股里按这个逻辑挑")
    t = d["text"]
    record("向量兜底-无原词指代", has_criteria(t) and SRC_REQ in t,
           f"chars={d['chars']} 三条件={has_criteria(t)} source_request可回读={SRC_REQ in t}（query无营收/毛利率等原词）")

    # 2) 负向：筛选偏好不能充当持仓成本/财报值/股票观点
    for name, q in [
        ("负向-持仓成本", "我的持仓成本是多少"),
        ("负向-财报值", "中际旭创 2026Q3 毛利率"),
        ("负向-买股意图", "我想买五粮液吗"),
    ]:
        d = ctx(q)
        t = d["text"]
        record(name, not has_criteria(t),
               f"chars={d['chars']} 三条件未串入={not has_criteria(t)}")

    # 3) 隔离：跨用户、跨租户不可见
    d = ctx("前面我们讨论的个股还有哪些符合这个逻辑", user=OTHER_USER, tenant=TENANT)
    record("跨用户隔离", not has_criteria(d["text"]), f"chars={d['chars']} 三条件不可见={not has_criteria(d['text'])}")
    d = ctx("前面我们讨论的个股还有哪些符合这个逻辑", user=USER, tenant=OTHER_TENANT)
    record("跨租户隔离", not has_criteria(d["text"]), f"chars={d['chars']} 三条件不可见={not has_criteria(d['text'])}")

    # 4) 预算档位：来源完整、不截断挤入
    for b in (200, 400, 800, 1800):
        d = ctx("前面我们讨论的个股还有哪些符合这个逻辑", budget=b)
        t = d["text"]
        src_ok = (SRC_REQ in t) if has_criteria(t) else True
        record(f"预算={b}", src_ok,
               f"chars={d['chars']} 三条件={has_criteria(t)} source完整={src_ok}")

    # 清理
    r = client.delete(f"/v3/memories/{mid}", params={"user_id": USER, "tenant_id": TENANT})
    record("清理合成记忆", r.status_code == 200, f"delete={r.status_code}")

    out = "my-agent-testing/runs/s01-fixed-retest-20261215/专项验证.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"tenant": TENANT, "user": USER, "criteria": CRITERIA,
                   "source_request": SRC_REQ, "results": results}, f, ensure_ascii=False, indent=2)
    print(f"\n结果写入 {out}")


if __name__ == "__main__":
    main()

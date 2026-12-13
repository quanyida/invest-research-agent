# -*- coding: utf-8 -*-
"""跑 docs/记忆服务-测试标准-v1.md 定义的评测集。

链路：turns 逐轮 → worth_extracting → extract_memories(真实 LLM) → POST /memories
      → 比对 action → POST /search 打探针 → 算分。

用法（仓库根目录，服务需已在 8765 起）：
    .venv\\Scripts\\python.exe scripts\\eval_cases\\run_memory_eval.py
    .venv\\Scripts\\python.exe scripts\\eval_cases\\run_memory_eval.py --reset   # 先清本集数据
    .venv\\Scripts\\python.exe scripts\\eval_cases\\run_memory_eval.py --only S3,S4

产物：
    scripts/eval_cases/out/memory_eval_run_<ts>.jsonl   逐用例明细
    scripts/eval_cases/out/memory_eval_summary_<ts>.json 汇总与评分
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "services" / "agent-service", ROOT / "services" / "memory-service"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx  # noqa: E402

BASE = "http://127.0.0.1:8765"
CASES = Path(__file__).with_name("memory_eval_cases_v1.jsonl")
OUTDIR = Path(__file__).with_name("out")


# ---------------- 基础工具 ----------------

def load_cases(only: set[str] | None) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    if only:
        rows = [r for r in rows if r["scenario"] in only]
    return rows


def answer_for(turns: list[dict], idx: int) -> str:
    """user 轮的 answer：取紧邻的下一条 assistant，没有就给空。"""
    if idx + 1 < len(turns) and turns[idx + 1]["role"] == "assistant":
        return turns[idx + 1]["content"]
    return ""


def meta_of(item: dict) -> dict:
    return item.get("metadata") or {}


def entity_of(item: dict) -> str:
    meta = meta_of(item)
    for key in ("ticker", "entity", "theme", "symbol"):
        if meta.get(key):
            return str(meta[key]).strip().upper()
    return ""


def gold_entity(gold: dict) -> str:
    for key in ("ticker", "entity", "theme"):
        if gold.get(key):
            return str(gold[key]).strip().upper()
    return ""


def content_hits(content: str, needles: Iterable[str]) -> bool:
    content = content or ""
    return any(n and n in content for n in needles)


def matches(gold: dict, actual: dict) -> bool:
    """gold 与一条实际写入是否同一条记忆。"""
    if gold["kind"] != actual.get("kind"):
        return False
    g_ent, a_ent = gold_entity(gold), entity_of(actual)
    if g_ent and g_ent != a_ent:
        return False
    needles = gold.get("must_have") or []
    if needles and not content_hits(actual.get("content", ""), needles):
        return False
    if not needles and g_ent and g_ent != a_ent:
        return False
    if gold["kind"] == "viewpoint":
        meta = meta_of(actual)
        if gold.get("dimension") and str(meta.get("dimension", "")) != gold["dimension"]:
            return False
        if gold.get("sentiment") and str(meta.get("sentiment", "")).lower() != gold["sentiment"]:
            return False
    if gold.get("report_period"):
        meta = meta_of(actual)
        period = meta.get("report_period") or meta.get("period")
        if str(period or "") != gold["report_period"]:
            return False
    return True


def greedy_match(golds: list[dict], actuals: list[dict]) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """返回 (命中对, 未命中的 gold 下标, 未命中的 actual 下标)。"""
    used_a: set[int] = set()
    pairs: list[tuple[int, int]] = []
    miss_g: list[int] = []
    for gi, gold in enumerate(golds):
        hit = -1
        for ai, actual in enumerate(actuals):
            if ai in used_a:
                continue
            if matches(gold, actual):
                hit = ai
                break
        if hit >= 0:
            used_a.add(hit)
            pairs.append((gi, hit))
        else:
            miss_g.append(gi)
    miss_a = [i for i in range(len(actuals)) if i not in used_a]
    return pairs, miss_g, miss_a


# ---------------- 单用例执行 ----------------

async def extract_with_backoff(llm: Any, question: str, answer: str, *, max_items: int = 3,
                               attempts: int = 6) -> tuple[list[dict], str | None]:
    """自己调 LLM 抽取，而不是走 extract_memories。

    原因：extract_memories 内部 max_attempts=1，一撞 429 就返回空列表，
    调用方无法区分「真的没有记忆」和「被限流了」。评测必须区分，
    否则召回率会被限流污染成假数据。
    """
    from agent_service.agents.memory_extractor import build_messages, parse_extraction

    messages = build_messages(question, answer)
    last_err: str | None = None
    for attempt in range(attempts):
        try:
            result = await asyncio.to_thread(
                llm.complete, messages,
                purpose="memory_extract", max_tokens=1500,
                temperature=0.0, timeout=60.0, max_attempts=1,
            )
            return parse_extraction(str(getattr(result, "content", "") or ""), max_items=max_items), None
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            last_err = text[:160]
            if "RATE" in text.upper() or "429" in text or "限流" in text:
                wait = min(90, 12 * (attempt + 1))
                print(f"[限流退避 {wait}s] ", end="", flush=True)
                await asyncio.sleep(wait)
                continue
            return [], last_err
    return [], last_err


async def post(client: httpx.AsyncClient, path: str, body: dict, retries: int = 4) -> dict:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            resp = await client.post(path, json=body)
            if resp.status_code == 429:
                await asyncio.sleep(2.0 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            last = exc
            await asyncio.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{path} 失败: {last}")


async def run_case(client: httpx.AsyncClient, case: dict, llm: Any, gate_fn) -> dict:
    turns = case["turns"]
    record: dict[str, Any] = {
        "case_id": case["case_id"], "scenario": case["scenario"],
        "gate": [], "extracted": [], "written": [], "write_errors": [],
        "probes": [],
    }

    for i, turn in enumerate(turns):
        if turn["role"] != "user":
            continue
        q = turn["content"]
        a = answer_for(turns, i)

        passed_gate = bool(gate_fn(q))
        record["gate"].append({"turn": i, "passed": passed_gate, "q": q[:60]})
        if not passed_gate:
            continue

        items, err = await extract_with_backoff(llm, q, a, max_items=3)
        if err:
            record["write_errors"].append({"turn": i, "stage": "extract", "error": err})

        for item in items:
            record["extracted"].append({"turn": i, **item})
            body = {
                "user_id": case["user_id"],
                "content": item["content"],
                "kind": item["kind"],
                "importance": item.get("importance", 0.5),
                "source": item.get("source", "user_explicit"),
                "metadata": {k: v for k, v in meta_of(item).items() if v not in (None, "")},
            }
            if meta_of(item).get("dimension"):
                body["dimension"] = meta_of(item)["dimension"]
            try:
                res = await post(client, "/memories", body)
                record["written"].append({
                    "turn": i, "action": res.get("action"), "id": res.get("id"),
                    "content": item["content"][:80],
                    "kind": item["kind"], "metadata": meta_of(item),
                })
            except Exception as exc:  # noqa: BLE001
                record["write_errors"].append({"turn": i, "stage": "write", "error": str(exc)[:200]})

    for probe in case["probes"]:
        try:
            res = await post(client, "/search", {
                "user_id": case["user_id"], "query": probe["query"],
                "top_k": int(probe["top_k"]), "hybrid": True,
            })
            contents = [h.get("content", "") for h in res.get("hits", [])]
            hit_ok = (not probe.get("must_have")) or content_hits("\n".join(contents), probe["must_have"])
            absent_ok = not content_hits("\n".join(contents), probe.get("must_absent") or [])
            record["probes"].append({
                "query": probe["query"], "n_hits": len(contents),
                "hit_ok": bool(hit_ok), "absent_ok": bool(absent_ok),
                "expect_absent": bool(probe.get("must_absent")),
                "pass": bool(hit_ok and absent_ok),
                "top_contents": [c[:60] for c in contents[:3]],
            })
        except Exception as exc:  # noqa: BLE001
            record["probes"].append({"query": probe["query"], "pass": False, "error": str(exc)[:200]})

    record["gold"] = case["gold"]
    return record


# ---------------- 计分 ----------------

def score(records: list[dict], cases: dict[str, dict]) -> dict[str, Any]:
    gold_writes_total = 0
    gold_writes_hit = 0
    actual_total = 0
    actual_matched = 0
    kind_ok = 0
    kind_judged = 0
    entity_ok = 0
    entity_judged = 0

    action_total = 0
    action_ok = 0
    supersede_gold = 0
    supersede_ok = 0
    false_supersede = 0
    insert_check = 0

    version_checks = 0
    version_ok = 0
    probe_total = 0
    probe_pass = 0
    empty_probes = 0
    empty_pass = 0

    gate_total = 0
    gate_positive = 0
    gate_positive_hit = 0

    for rec in records:
        case = cases[rec["case_id"]]
        gold = rec["gold"]
        gw = gold["expected_writes"]
        actuals = [w for w in rec["written"] if w.get("action") in ("insert", "supersede")]

        gold_writes_total += len(gw)
        actual_total += len(actuals)

        pairs, miss_g, miss_a = greedy_match(gw, actuals)
        gold_writes_hit += len(pairs)
        actual_matched += len(pairs)

        # 宽松判 kind / 实体（靠 content 共现，不要求 kind 相同）
        for gi, ai in pairs:
            kind_judged += 1
            if gw[gi]["kind"] == actuals[ai]["kind"]:
                kind_ok += 1
            g_ent = gold_entity(gw[gi])
            if g_ent:
                entity_judged += 1
                if g_ent == entity_of(actuals[ai]):
                    entity_ok += 1

        # action 对齐
        g_actions = {a["turn"]: a for a in gold["expected_actions"]}
        for turn, ga in g_actions.items():
            action_total += 1
            got = [w["action"] for w in rec["written"] if w["turn"] == turn]
            expect = ga["action"]
            if expect in got:
                action_ok += 1
            if expect == "supersede":
                supersede_gold += 1
                if "supersede" in got:
                    supersede_ok += 1
            if expect == "insert" and "supersede" in got:
                false_supersede += 1
            if expect in ("insert", "dedupe"):
                insert_check += 1

        # 版本可见性：只统计「明确要求旧版本不得出现」的探针
        for p in rec["probes"]:
            probe_total += 1
            if p.get("pass"):
                probe_pass += 1
            if p.get("expect_absent"):
                version_checks += 1
                if p.get("absent_ok"):
                    version_ok += 1
            if p.get("n_hits") == 0:
                empty_probes += 1
                empty_pass += 1

        # 规则过滤精度：放行轮里有 gold write 的比例
        for g in rec["gate"]:
            if g["passed"]:
                gate_total += 1
                has_gold = any(w["turn"] == g["turn"] for w in gw)
                if has_gold:
                    gate_positive_hit += 1
                if has_gold or gold["expected_drops"]:
                    gate_positive += 1

    def ratio(a: int, b: int) -> float:
        return round(a / b, 4) if b else 0.0

    m = {
        "L1-1_precision": ratio(actual_matched, actual_total),
        "L1-2_recall": ratio(gold_writes_hit, gold_writes_total),
        "L1-5_kind_acc": ratio(kind_ok, kind_judged),
        "L1-8_entity_acc": ratio(entity_ok, entity_judged),
        "gate_precision": ratio(gate_positive_hit, gate_total),
        "L2_action_acc": ratio(action_ok, action_total),
        "L2_supersede_recall": ratio(supersede_ok, supersede_gold),
        "L2_false_supersede": ratio(false_supersede, insert_check),
        "L3_probe_pass": ratio(probe_pass, probe_total),
        "L3_version_probe_pass": ratio(version_ok, version_checks) if version_checks else None,
        "den": {
            "actual": actual_total, "gold": gold_writes_total,
            "kind": kind_judged, "entity": entity_judged,
            "gate": gate_total, "action": action_total,
            "supersede": supersede_gold, "insert_check": insert_check,
            "probe": probe_total, "version": version_checks,
        },
        "counts": {
            "cases": len(records),
            "gold_writes": gold_writes_total,
            "actual_writes": actual_total,
            "matched": gold_writes_hit,
            "probes": probe_total,
            "probes_pass": probe_pass,
            "actions_checked": action_total,
            "empty_results": empty_probes,
        },
    }
    return m


def grade(m: dict) -> tuple[float, dict[str, float], dict[str, bool]]:
    """100 分制：L1 35 + L2 35 + L3 30。分母为 0 的项标记「不适用」，按其余项归一。"""
    den = m["den"]
    ver = m["L3_version_probe_pass"]
    items = [
        ("L1-1 抽取精确率", 10, 10 * min(1.0, m["L1-1_precision"] / 0.90), den["actual"] > 0),
        ("L1-2 抽取召回率", 10, 10 * min(1.0, m["L1-2_recall"] / 0.80), den["gold"] > 0),
        ("L1-5 类型判定", 5, 5 * m["L1-5_kind_acc"], den["kind"] > 0),
        ("L1-8 实体归一", 5, 5 * m["L1-8_entity_acc"], den["entity"] > 0),
        ("规则过滤精度", 5, 5 * min(1.0, m["gate_precision"] / 0.70), den["gate"] > 0),
        ("L2 action 准确", 15, 15 * m["L2_action_acc"], den["action"] > 0),
        ("L2 supersede 召回", 10, 10 * min(1.0, m["L2_supersede_recall"] / 0.90),
         den["supersede"] > 0),
        ("L2 误覆盖控制", 10, 10 * max(0.0, 1 - m["L2_false_supersede"] / 0.10),
         den["insert_check"] > 0),
        ("L3 探针通过", 20, 20 * m["L3_probe_pass"], den["probe"] > 0),
        ("L3 版本可见性", 10, 10 * (ver if ver is not None else 0.0), den["version"] > 0),
    ]
    got = sum(v for _, _, v, ok in items if ok)
    maxp = sum(w for _, w, _, ok in items if ok)
    total = round(got * 100 / maxp, 1) if maxp else 0.0
    parts = {k: (round(v, 1) if ok else -1.0) for k, _, v, ok in items}
    return total, parts, {k: ok for k, _, _, ok in items}


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="先删除本集所有 eval- 数据")
    parser.add_argument("--only", default="", help="只跑指定场景，如 S3,S4")
    parser.add_argument("--dry", action="store_true", help="只跑规则过滤，不调 LLM 不写库")
    args = parser.parse_args(argv)

    only = {s.strip() for s in args.only.split(",") if s.strip()} or None
    cases = load_cases(only)
    by_id = {c["case_id"]: c for c in cases}

    OUTDIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    detail_path = OUTDIR / f"memory_eval_run_{ts}.jsonl"
    summary_path = OUTDIR / f"memory_eval_summary_{ts}.json"

    from agent_service.agents.memory_extractor import worth_extracting
    from agent_service.infrastructure.llm.client import get_llm_client

    llm = get_llm_client()

    async with httpx.AsyncClient(base_url=BASE, timeout=httpx.Timeout(60.0)) as client:
        health = (await client.get("/health")).json()
        print(f"服务: {health}")

        if args.reset:
            import psycopg
            dsn = None
            for line in (ROOT / "services" / "memory-service" / ".env").read_text(
                encoding="utf-8"
            ).splitlines():
                if line.startswith("MEMSVC_DATABASE_URL="):
                    dsn = line.split("=", 1)[1].strip()
            if not dsn:
                raise RuntimeError("找不到 MEMSVC_DATABASE_URL")
            conn = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
            async with conn.cursor() as cur:
                await cur.execute("DELETE FROM memories WHERE user_id LIKE 'eval-%'")
                print(f"已清理 eval- 旧数据 {cur.rowcount} 行")
            await conn.close()

        records = []
        t0 = time.monotonic()
        for idx, case in enumerate(cases, start=1):
            print(f"[{idx}/{len(cases)}] {case['case_id']} …", end="", flush=True)
            rec = await run_case(client, case, llm, worth_extracting)
            records.append(rec)
            with detail_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n_act = len([w for w in rec["written"] if w["action"] in ("insert", "supersede")])
            n_probe = sum(1 for p in rec["probes"] if p.get("pass"))
            print(f" 写入 {n_act} / 探针 {n_probe}/{len(rec['probes'])}")
            await asyncio.sleep(2.0)  # 避开 RPM（embedding 与 LLM 共用同一 key 配额）
            if idx % 8 == 0:
                print("  —— 批次间隔 40s ——", flush=True)
                await asyncio.sleep(40)

    elapsed = time.monotonic() - t0
    m = score(records, by_id)
    total, parts, applicable = grade(m)

    summary = {
        "run_at": ts, "elapsed_seconds": round(elapsed, 1),
        "services": health, "cases": len(records),
        "metrics": m, "score": total, "breakdown": parts,
        "applicable": applicable,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 56)
    print(f"总分: {total} / 100    用时 {elapsed:.0f}s")
    print("=" * 56)
    for k, v in m.items():
        if k not in ("counts", "den"):
            print(f"  {k:<26} {v}")
    print(f"  counts: {m['counts']}")
    print("-" * 56)
    for k, v in parts.items():
        mark = "" if applicable[k] else "  (不适用)"
        print(f"  {k:<18} {v if v >= 0 else '—'}{mark}")
    print(f"\n明细: {detail_path}")
    print(f"汇总: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

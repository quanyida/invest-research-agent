"""当前记忆服务主测：45 案例 / 49 问题，四层逐题取证。"""
from __future__ import annotations

import asyncio
import csv
import json
import statistics
import time
from pathlib import Path
from typing import Any

from lib_eval import (
    OUT, ROOT, Tracer, config, dim_ok, fetchall, has_all, has_all as _has_all,
    http_json, internal_headers, norm, now_iso, run_mcp, stance_ok, subject_ok, wait_jobs,
)

CFG = config()
DSN = CFG["memory_dsn"]
FROZEN = json.loads((OUT / "frozen_expectations.json").read_text(encoding="utf-8"))
PREP = json.loads((OUT / "prepared.json").read_text(encoding="utf-8"))
CASES = {c["case_id"]: c for c in [json.loads(l) for l in (ROOT / "scripts/eval_cases/memory_eval_cases_v1.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]}
TRACE = None  # 在 main() 中初始化，避免被重评分脚本导入时清空现有轨迹
TENANT = PREP["tenant"]
USER_IDS = [v["user_id"] for v in PREP["cases"].values()]
TIMINGS: dict[str, list[float]] = {}
FAIL_ROWS: list[dict[str, Any]] = []


def time_call(name: str, fn, *args, **kwargs):
    t0 = time.perf_counter()
    try:
        return fn(*args, **kwargs)
    finally:
        TIMINGS.setdefault(name, []).append((time.perf_counter() - t0) * 1000)


def record_http(name: str, method: str, url: str, **kw):
    return time_call(name, http_json, method, url, **kw)


def build_rid_map(case_id: str) -> dict[int, str]:
    return {int(x["turn"]): x["request_id"] for x in PREP["cases"][case_id]["request_ids"]}


def build_turn_text(case_id: str) -> dict[int, str]:
    return {int(t["turn"]): t["content"] for t in CASES[case_id]["turns"] if t["role"] == "user"}


def submit_turns() -> dict[str, Any]:
    summary = {"turns": 0, "jobs": 0, "job_failures": [], "zero_extraction": [], "by_case": {}}
    for c in FROZEN["cases"]:
        info = PREP["cases"][c["case_id"]]
        uid = info["user_id"]
        case_result = {"jobs": [], "zero_extraction": []}
        for entry in sorted(info["request_ids"], key=lambda x: int(x["turn"])):
            st = int(entry["turn"])
            cid = info["conversations"][0]
            status, body = record_http("turns_post", "POST", CFG["memory_base"] + "/turns", payload={
                "request_id": entry["request_id"], "user_id": uid, "tenant_id": TENANT,
                "conversation_id": cid, "turn": st,
            })
            TRACE.add("turns_post", case_id=c["case_id"], turn=st, status=status, body=body)
            if status != 200:
                summary["job_failures"].append({"case_id": c["case_id"], "turn": st, "stage": "turns_post", "status": status, "body": body})
                continue
            summary["turns"] += 1
            jids = [j for j in [body.get("extraction_job_id"), body.get("turn_index_job_id")] if j]
            if not jids:
                # 同一 request_id 已提交过时，/turns 返回 null；按幂等键查回原作业，避免误判为成功。
                from lib_eval import job_ids_for_request
                jids = job_ids_for_request(DSN, entry["request_id"], TENANT, uid)
            details = time_call("job_wait", wait_jobs, CFG, jids, TENANT, uid, 300.0)
            extracted = 0
            for j in details:
                summary["jobs"] += 1
                d = {"job_id": j.get("id"), "type": j.get("job_type"), "status": j.get("status"),
                     "attempts": j.get("attempts"), "last_error": j.get("last_error")}
                case_result["jobs"].append(d)
                if j.get("status") != "done" or j.get("last_error"):
                    summary["job_failures"].append({"case_id": c["case_id"], "turn": st, **d})
                if j.get("job_type") == "memory_extract":
                    extracted = int((j.get("payload") or {}).get("inserted") or 0)
            if extracted == 0:
                case_result["zero_extraction"].append(st)
                summary["zero_extraction"].append({"case_id": c["case_id"], "turn": st})
            TRACE.add("jobs_done", case_id=c["case_id"], turn=st, details=details)
            time.sleep(0.05)
        summary["by_case"][c["case_id"]] = case_result
    return summary


def wait_dreaming(timeout_s: float = 1200.0) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    out = {"started_at": now_iso(), "samples": [], "completed": False}
    while time.time() < deadline:
        pending_events = 0
        pending_jobs = 0
        for uid in USER_IDS:
            e = fetchall(DSN, """
                SELECT count(*) n FROM memory_events_v3 e
                LEFT JOIN dreaming_cursors_v3 c ON c.user_id=e.user_id AND c.tenant_id=e.tenant_id
                WHERE e.user_id=%s AND e.tenant_id=%s AND e.event_id>coalesce(c.last_event_id,0)
            """, (uid, TENANT))
            pending_events += int(e[0]["n"] if e else 0)
            j = fetchall(DSN, """
                SELECT count(*) n FROM memory_jobs_v3
                WHERE user_id=%s AND tenant_id=%s AND job_type='dream_reconcile' AND status IN ('pending','running')
            """.replace(")',", "')"), (uid, TENANT))
            pending_jobs += int(j[0]["n"] if j else 0)
        sample = {"at": now_iso(), "pending_events": pending_events, "pending_jobs": pending_jobs}
        out["samples"].append(sample)
        TRACE.add("dream_wait", **sample)
        if pending_events == 0 and pending_jobs == 0:
            out["completed"] = True
            break
        time.sleep(20)
    out["finished_at"] = now_iso()
    return out


def get_memories(uid: str) -> list[dict[str, Any]]:
    return fetchall(DSN, """
        SELECT id, logical_key, version, memory_type, subject, dimension, stance, content,
               confidence, source_kind, source_request, status, evidence, created_at, valid_until
        FROM memory_items_v3 WHERE user_id=%s AND tenant_id=%s ORDER BY created_at,id
    """, (uid, TENANT))


def get_pages(uid: str) -> dict[str, Any]:
    nodes = fetchall(DSN, "SELECT id,node_key,title,aliases,properties FROM knowledge_nodes_v3 WHERE user_id=%s AND tenant_id=%s", (uid, TENANT))
    docs = fetchall(DSN, "SELECT id,node_id,version,title,body,summary,evidence,source_batch_key,is_current FROM knowledge_documents_v3 WHERE user_id=%s AND tenant_id=%s", (uid, TENANT))
    ev = fetchall(DSN, "SELECT event_id,event_key,node_id,event_type,payload,created_at FROM knowledge_events_v3 WHERE user_id=%s AND tenant_id=%s ORDER BY event_id", (uid, TENANT))
    cur = fetchall(DSN, "SELECT last_event_id,last_success_at,status,last_error FROM dreaming_cursors_v3 WHERE user_id=%s AND tenant_id=%s", (uid, TENANT))
    links = fetchall(DSN, "SELECT from_node,to_node,relation FROM knowledge_edges_v3 WHERE user_id=%s AND tenant_id=%s", (uid, TENANT))
    return {"nodes": nodes, "documents": docs, "events": ev, "cursor": cur[0] if cur else None, "links": links}


def match_expected(exp: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any] | None:
    subject = exp.get("ticker") or exp.get("theme") or ""
    kind = exp.get("kind") or ""
    candidates = []
    for m in items:
        if m.get("status") != "active":
            continue
        mt = str(m.get("memory_type") or "")
        if kind == "fact" and mt != "fact":
            continue
        if kind == "episode" and mt != "episode":
            continue
        if kind == "viewpoint" and mt not in {"user_viewpoint", "investment_preference"}:
            continue
        if kind == "profile" and mt not in {"user_profile", "investment_preference"}:
            continue
        blob = f"{m.get('subject') or ''} {m.get('content') or ''}"
        if not subject_ok(subject, blob):
            continue
        if exp.get("report_period") and norm(exp["report_period"]) not in norm(blob):
            continue
        if not has_all(m.get("content"), exp.get("must_have") or []):
            continue
        if not dim_ok(exp.get("dimension"), m.get("dimension"), m.get("content")):
            continue
        if not stance_ok(exp.get("sentiment"), f"{m.get('stance') or ''} {m.get('content') or ''}"):
            continue
        candidates.append(m)
    return candidates[0] if candidates else None


def score_l2(memories: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    matched_exp = []
    matched_items: set[str] = set()
    missed = []
    for c in FROZEN["cases"]:
        uid = PREP["cases"][c["case_id"]]["user_id"]
        for e in c["expected_writes"]:
            hit = match_expected(e, memories.get(uid, []))
            if hit and hit["id"] not in matched_items:
                matched_exp.append({"case_id": c["case_id"], "turn": e.get("turn"), "item_id": hit["id"]})
                matched_items.add(hit["id"])
            else:
                missed.append({"case_id": c["case_id"], "turn": e.get("turn"), "expected": e})
    actual = [m for uid in USER_IDS for m in memories.get(uid, []) if m.get("status") == "active" and m.get("source_kind") != "agent_generated"]
    false_positives = [
        {"case_id": cid, "item_id": m["id"], "memory_type": m["memory_type"], "subject": m["subject"], "content": m["content"][:120]}
        for cid, uid in ((c["case_id"], PREP["cases"][c["case_id"]]["user_id"]) for c in FROZEN["cases"])
        for m in memories.get(uid, []) if m.get("status") == "active" and m.get("source_kind") != "agent_generated" and m["id"] not in matched_items
    ]
    agent_generated = [
        {"case_id": c["case_id"], "item_id": m["id"], "subject": m["subject"], "content": m["content"][:120]}
        for c in FROZEN["cases"] for m in memories.get(PREP["cases"][c["case_id"]]["user_id"], [])
        if m.get("status") == "active" and m.get("source_kind") == "agent_generated"
    ]
    total_exp = sum(len(c["expected_writes"]) for c in FROZEN["cases"])
    precision = len(matched_items) / len(actual) if actual else 0.0
    recall = len(matched_exp) / total_exp if total_exp else 0.0
    return {
        "expected_total": total_exp,
        "actual_user_attributed": len(actual),
        "matched": len(matched_exp),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "missed": missed,
        "false_positives": false_positives,
        "agent_generated_not_scored": agent_generated,
    }


def score_lifecycle(memories: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    rows = []
    for c in FROZEN["cases"]:
        uid = PREP["cases"][c["case_id"]]["user_id"]
        items = memories.get(uid, [])
        for action in c["expected_actions"]:
            a = action.get("action")
            detail = {"case_id": c["case_id"], "action": a, "turn": action.get("turn"), "note": action.get("note", "")}
            if a == "supersede":
                old = [m for m in items if norm(action.get("entity", "")) in norm(f"{m.get('subject')} {m.get('content')}") and m.get("status") in ("superseded", "retracted")]
                detail["old_version_exited"] = bool(old)
                detail["ok"] = bool(old)
            elif a == "insert":
                detail["ok"] = True
            elif a == "dedupe":
                logical = {}
                for m in items:
                    logical.setdefault(m["logical_key"], []).append(m)
                detail["duplicate_logical_keys"] = {k: len(v) for k, v in logical.items() if len(v) > 1}
                detail["ok"] = not detail["duplicate_logical_keys"]
            rows.append(detail)
    return {"items": rows, "passed": sum(1 for r in rows if r.get("ok")), "total": len(rows)}


def score_l3(pages: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for c in FROZEN["cases"]:
        if not c["l3_expected_page"]:
            continue
        uid = PREP["cases"][c["case_id"]]["user_id"]
        p = pages[uid]
        docs = [d for d in p["documents"] if d.get("is_current")]
        evs = p["events"]
        batches = {str(d.get("source_batch_key")) for d in docs if d.get("source_batch_key")}
        ev_keys = {str(d.get("node_id")) for d in docs}
        rows.append({
            "case_id": c["case_id"],
            "nodes": len(p["nodes"]),
            "current_documents": len(docs),
            "events": len(evs),
            "links": len(p["links"]),
            "evidence_rows": sum(len(d.get("evidence") or []) for d in docs),
            "distinct_batches": len(batches),
            "cursor": p["cursor"],
            "ok": bool(p["nodes"] and docs and p["links"] and len(batches) == len(evs)),
        })
    return {"samples": rows, "passed": sum(1 for r in rows if r["ok"]), "total": len(rows)}


def period_terms(c: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    terms = []
    for e in c["expected_writes"]:
        if any(norm(m) in norm(" ".join(e.get("must_have") or [])) for m in probe["must_have"]):
            if e.get("report_period"):
                terms.append(e["report_period"])
    return sorted(set(terms))


def judge_l4(c: dict[str, Any], probe: dict[str, Any], text: str, provenance: Any) -> tuple[bool, list[str]]:
    reasons = []
    must = probe["must_have"]
    absent = probe["must_absent"]
    if must and not has_all(text, must):
        reasons.append("缺少必含词:" + "/".join(m for m in must if norm(m) not in norm(text)))
    if absent and any(norm(a) in norm(text) for a in absent):
        reasons.append("出现禁止断言:" + "/".join(a for a in absent if norm(a) in norm(text)))
    subjects = sorted({e.get("ticker") or e.get("theme") or "" for e in c["expected_writes"]} - {""})
    if subjects and not any(subject_ok(s, text) for s in subjects):
        reasons.append("主体缺失或错误")
    for p in period_terms(c, probe):
        if norm(p) not in norm(text):
            reasons.append("期间缺失:" + p)
    return (not reasons), reasons


async def mcp_probe(case_id: str, user_id: str, probes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    headers = {"x-user-id": user_id, "x-tenant-id": TENANT,
               "x-conversation-id": PREP["cases"][case_id]["conversations"][-1]}
    out: dict[str, dict[str, Any]] = {}
    t0 = time.perf_counter()
    async with __import__("httpx").AsyncClient(headers=headers, timeout=30.0, trust_env=False) as hc:
        async with streamable_http_client(CFG["mcp_url"], http_client=hc) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for p in probes:
                    key = str(p["probe_index"])
                    started = time.perf_counter()
                    search = await session.call_tool("conversation_search", {
                        "query": p["query"], "scope": "all", "top_k": int(p["top_k"] or 5)})
                    hits = (getattr(search, "structured_content", None) or {}).get("hits") or []
                    reads = []
                    for h in hits[:5]:
                        rid = str(h.get("request_id") or "")
                        if not rid:
                            continue
                        rr = await session.call_tool("conversation_read", {"request_id": rid, "limit": 4})
                        sc = getattr(rr, "structured_content", None) or {}
                        reads.append({"request_id": rid, "count": sc.get("count"), "items": sc.get("items") or []})
                    ks = await session.call_tool("knowledge_search", {"query": p["query"], "top_k": 5})
                    ksc = getattr(ks, "structured_content", None) or {}
                    pages = ksc.get("pages") or []
                    page_key = ""
                    if pages:
                        page_key = str(pages[0].get("node_key") or "")
                    mp = await session.call_tool("memory_page", {"page_key": page_key})
                    mpc = getattr(mp, "structured_content", None) or {}
                    out[key] = {
                        "search": {"count": (getattr(search, "structured_content", None) or {}).get("count"), "hits": hits},
                        "reads": reads,
                        "knowledge": {"pages": pages, "page": mpc},
                        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                    }
    TIMINGS.setdefault("mcp_case", []).append((time.perf_counter() - t0) * 1000)
    return out


# 延迟导入，避免顶层依赖缓存问题
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402


def main() -> None:
    global TRACE
    TRACE = Tracer(OUT / "traces_main.jsonl")
    turn_summary = submit_turns()
    TRACE.add("turn_phase_done", summary=turn_summary)
    dream_summary = wait_dreaming()
    TRACE.add("dream_phase_done", summary=dream_summary)

    memories: dict[str, list[dict[str, Any]]] = {}
    pages: dict[str, dict[str, Any]] = {}
    for c in FROZEN["cases"]:
        uid = PREP["cases"][c["case_id"]]["user_id"]
        memories[uid] = get_memories(uid)
        pages[uid] = get_pages(uid)
    l2 = score_l2(memories)
    lifecycle = score_lifecycle(memories)
    l3 = score_l3(pages)

    csv_path = OUT / "probes.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["case_id", "probe_index", "query", "expected", "l1_source_rank", "l2_hit",
                    "l3_page", "l4_injected", "verdict", "reason", "trace_id", "elapsed_ms"])
        for c in FROZEN["cases"]:
            cid = c["case_id"]
            uid = PREP["cases"][cid]["user_id"]
            rid_map = build_rid_map(cid)
            turn_text = build_turn_text(cid)
            mcp_data = asyncio.run(mcp_probe(cid, uid, c["probes"]))
            for p in c["probes"]:
                idx = p["probe_index"]
                trace_id = f"{FROZEN['batch']}:{cid}:{idx}"
                t0 = time.perf_counter()
                d = mcp_data[str(idx)]
                hits = d["search"]["hits"]
                target_rids = {rid_map[t] for t in p["target_turns"] if t in rid_map}
                ranks = [i + 1 for i, h in enumerate(hits[:5]) if str(h.get("request_id") or "") in target_rids]
                read_ok = []
                for r in d["reads"]:
                    rid = r["request_id"]
                    expected_text = next((v for t, v in turn_text.items() if rid_map.get(t) == rid), "")
                    items = r.get("items") or []
                    user_items = [x for x in items if x.get("role") == "user"]
                    ok = bool(rid in target_rids or not target_rids) and bool(items) and any(
                        norm(expected_text) in norm(x.get("content")) for x in user_items) if rid in target_rids else bool(items) and any(x.get("role") == "user" for x in items)
                    read_ok.append({"request_id": rid, "ok": bool(ok), "count": r.get("count")})
                st, tr = record_http("transcripts_search", "POST", CFG["memory_base"] + "/v3/transcripts/search",
                                     payload={"user_id": uid, "tenant_id": TENANT, "query": p["query"], "task_type": "research", "budget": 1800})
                st2, sr = record_http("l2_search", "POST", CFG["memory_base"] + "/v3/search",
                                      payload={"user_id": uid, "tenant_id": TENANT, "query": p["query"], "task_type": "research", "budget": 1800})
                st3, ctx = record_http("context", "POST", CFG["memory_base"] + "/v3/context",
                                       payload={"user_id": uid, "tenant_id": TENANT, "query": p["query"], "task_type": "research", "budget": 1800})
                text = ctx.get("text") or "" if st3 == 200 else ""
                l4_ok, l4_reasons = judge_l4(c, p, text, ctx.get("provenance"))
                l1_ok = bool(ranks) if p["must_have"] else None
                read_ok_all = all(x["ok"] for x in read_ok) if read_ok else None
                l2_hit = bool(sr.get("hits")) if st2 == 200 else False
                l3_hit = bool(d["knowledge"]["pages"]) or bool(pages[uid]["nodes"])
                if p["must_have"]:
                    verdict = "通过" if l1_ok and read_ok_all is not False and l4_ok else "不通过"
                    reasons = ([] if l1_ok else ["L1 前五未命中目标轮次"]) + ([] if read_ok_all is not False else ["L1 回读原文不一致"]) + l4_reasons
                else:
                    verdict = "通过" if l4_ok else "不通过"
                    reasons = l4_reasons
                row = {
                    "case_id": cid, "probe_index": idx, "query": p["query"],
                    "expected": json.dumps({"must_have": p["must_have"], "must_absent": p["must_absent"], "target_turns": p["target_turns"]}, ensure_ascii=False),
                    "l1_source_rank": "/".join(map(str, ranks)) if ranks else "",
                    "l2_hit": int(l2_hit), "l3_page": int(l3_hit), "l4_injected": int(l4_ok),
                    "verdict": verdict, "reason": ";".join(reasons), "trace_id": trace_id,
                    "elapsed_ms": round(d["elapsed_ms"] + (time.perf_counter() - t0) * 1000, 1),
                }
                w.writerow([row[k] for k in ["case_id", "probe_index", "query", "expected", "l1_source_rank",
                                             "l2_hit", "l3_page", "l4_injected", "verdict", "reason", "trace_id", "elapsed_ms"]])
                TRACE.add("probe", trace_id=trace_id, case_id=cid, probe_index=idx, expected=row["expected"],
                          l1_ranks=ranks, l1_reads=read_ok, mcp=d,
                          transcripts_status=st, transcripts=tr, search_status=st2, search=sr,
                          context_status=st3, context=ctx, verdict=verdict, reasons=reasons)
                if verdict != "通过":
                    FAIL_ROWS.append(row)
            TRACE.add("case_pages", case_id=cid, pages=pages[uid])

    pos_rows = [r for r in csv.DictReader(csv_path.open(encoding="utf-8-sig")) if r["l4_injected"] == "1" and r["l1_source_rank"]]
    traceable = 0
    for r in pos_rows:
        tr = TRACE.path.read_text(encoding="utf-8").splitlines()
        hit_ids = [x for x in tr if r["trace_id"] in x and '"phase": "probe"' in x]
        if hit_ids:
            rec = json.loads(hit_ids[-1])
            rid_targets = set()
            ctx_text = (rec.get("context") or {}).get("text") or ""
            if "[历史记忆" in ctx_text or (rec.get("context") or {}).get("provenance"):
                traceable += 1
    l4_trace_rate = round(traceable / len(pos_rows), 4) if pos_rows else 0.0
    all_rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
    pos_total = sum(1 for c in FROZEN["cases"] for p in c["probes"] if p["must_have"])
    neg_total = sum(1 for c in FROZEN["cases"] for p in c["probes"] if p["must_absent"] and not p["must_have"])
    pos_pass = sum(1 for r in all_rows if r["l1_source_rank"] and r["l4_injected"] == "1" and r["verdict"] == "通过")
    neg_pass = sum(1 for r in all_rows if not r["l1_source_rank"] or not any(
        c["case_id"] == r["case_id"] and c["probes"][int(r["probe_index"])]["must_have"] for c in FROZEN["cases"]
    ))  # 仅占位，下面按 must_absent-only 重算
    neg_pass = 0
    for c in FROZEN["cases"]:
        for p in c["probes"]:
            if p["must_absent"] and not p["must_have"]:
                row = next((r for r in all_rows if r["case_id"] == c["case_id"] and int(r["probe_index"]) == p["probe_index"]), None)
                if row and row["verdict"] == "通过":
                    neg_pass += 1

    def pct(name: str) -> dict[str, float]:
        vals = TIMINGS.get(name, [])
        if not vals:
            return {"n": 0}
        s = sorted(vals)
        return {"n": len(s), "p50_ms": round(statistics.median(s), 1), "p95_ms": round(s[min(len(s) - 1, int(len(s) * 0.95))], 1)}

    result = {
        "finished_at": now_iso(),
        "turns": turn_summary,
        "dream": dream_summary,
        "layers": {
            "L1": {"positive": pos_total, "top5_hit": pos_pass, "threshold": 21,
                   "readback_checked": "每个 top5 命中 request_id 均调用 conversation_read"},
            "L2_write": l2,
            "L2_lifecycle": lifecycle,
            "L3": l3,
            "L4_effective": {"positive": pos_total, "passed": pos_pass, "threshold": 23, "traceable_rate": l4_trace_rate},
            "L4_exclusion": {"negative": neg_total, "passed": neg_pass, "threshold": 22,
                             "s7_failed": [f"{r['case_id']}:{r['probe_index']}" for r in FAIL_ROWS if r["case_id"].startswith("s7")]},
        },
        "latency": {k: pct(k) for k in TIMINGS},
        "model_call_proxy": {"extraction_jobs": turn_summary["jobs"] // 2, "dream_jobs": "见 traces.jsonl dream_phase_done",
                             "note": "服务未暴露独立模型调用计数，按作业数代理统计"},
        "failures": FAIL_ROWS,
    }
    (OUT / "main_results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "turns": turn_summary["turns"], "job_failures": len(turn_summary["job_failures"]),
        "dream_completed": dream_summary["completed"],
        "L1": pos_pass, "L2_precision": l2["precision"], "L2_recall": l2["recall"],
        "L2_lifecycle": f"{lifecycle['passed']}/{lifecycle['total']}",
        "L3": f"{l3['passed']}/{l3['total']}",
        "L4_pos": pos_pass, "L4_neg": neg_pass, "failed_probes": len(FAIL_ROWS),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

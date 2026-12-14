"""T07：真实时钟下的静默窗口、扫描周期与 2/2/1 批量消费。

不手动入队。写入 5 条独立 L2 事件后，观察 1800 秒内不自动整理，
到期后一个 300 秒扫描周期内入队，并核对游标只前进一次到末事件。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

from lib_eval import OUT, config, fetchall, http_json, now_iso, uid_for, rid_for

CFG = config()
TENANT = uid_for("current-eval/t07/tenant")
USER = uid_for("current-eval/t07/user")
DSN = CFG["memory_dsn"]
BATCH = 5
QUIET = 1800
SCAN = 300


def jobs() -> list[dict]:
    return fetchall(DSN, """
        SELECT id, job_type, status, attempts, last_error, idempotency_key, payload, created_at, updated_at
        FROM memory_jobs_v3 WHERE user_id=%s AND tenant_id=%s AND job_type='dream_reconcile'
        ORDER BY id
    """, (USER, TENANT))


def cursor() -> dict | None:
    return fetchall(DSN, """
        SELECT last_event_id,last_run_at,last_success_at,status,last_error,updated_at
        FROM dreaming_cursors_v3 WHERE user_id=%s AND tenant_id=%s
    """, (USER, TENANT)) or None


def events() -> list[dict]:
    return fetchall(DSN, """
        SELECT event_id,event_key,event_type,created_at FROM memory_events_v3
        WHERE user_id=%s AND tenant_id=%s ORDER BY event_id
    """, (USER, TENANT))


def pages() -> list[dict]:
    return fetchall(DSN, """
        SELECT node_id, event_key, event_type, created_at FROM knowledge_events_v3
        WHERE user_id=%s AND tenant_id=%s ORDER BY id
    """, (USER, TENANT))


def main() -> None:
    result: dict = {
        "test": "T07", "started_at": now_iso(), "tenant": TENANT, "user": USER,
        "quiet_seconds": QUIET, "scan_seconds": SCAN, "batch_size": BATCH,
        "observations": [], "manual_enqueue": False,
        "verdict": "证据不足",
    }
    existing = fetchall(DSN, "SELECT count(*) AS n FROM memory_events_v3 WHERE user_id=%s AND tenant_id=%s", (USER, TENANT))
    if existing and existing[0]["n"]:
        raise SystemExit("T07 测试用户已有事件，拒绝复用；请检查 UUID 命名")
    # 5 条独立事件，通过服务 API 写入，不直接改库。
    for i in range(BATCH):
        status, body = http_json("POST", CFG["memory_base"] + "/v3/memories", payload={
            "user_id": USER, "tenant_id": TENANT,
            "memory_type": "fact", "subject": "T07静默探针",
            "content": f"T07_PROBE_EVENT_{i+1}_STANDALONE_FACT",
            "confidence": 0.9, "source_kind": "user_explicit",
            "event_key": rid_for(f"t07-{i+1}", "t07-event"),
            "dimension": "probe", "stance": "neutral",
        })
        result.setdefault("writes", []).append({"i": i + 1, "status": status, "id": (body or {}).get("id")})
        if status != 200:
            raise SystemExit(f"T07 写入第 {i+1} 条失败: {status} {body}")
        time.sleep(2)
    evs = events()
    if len(evs) != BATCH:
        raise SystemExit(f"T07 期望 {BATCH} 条事件，实际 {len(evs)}")
    last = evs[-1]
    last_ts = last["created_at"]
    if isinstance(last_ts, str):
        last_ts = datetime.fromisoformat(last_ts.replace("Z", "+00:00"))
    t0 = last_ts.timestamp()
    result["last_event_id"] = last["event_id"]
    result["last_event_at"] = last_ts.isoformat()
    result["cursor_initial"] = cursor()
    result["jobs_initial"] = len(jobs())

    # 1800 秒静默窗口：每 60 秒观察，任何入队/游标推进都记为违规。
    while time.time() - t0 < QUIET - 5:
        j = jobs()
        c = cursor()
        if j or (c and str(c.get("last_event_id") or "0") != "0"):
            result["early_enqueue"] = True
            result["observations"].append({"at": now_iso(), "phase": "quiet", "jobs": len(j), "cursor": c})
            break
        if int(time.time() - t0) % 300 < 60:
            result["observations"].append({"at": now_iso(), "phase": "quiet", "elapsed": int(time.time() - t0), "jobs": 0, "cursor": c})
        time.sleep(60)
    result["early_enqueue"] = result.get("early_enqueue", False)

    # 到期后一个扫描周期内等待自动入队。
    first_job = None
    deadline = t0 + QUIET + SCAN + 30
    while time.time() < deadline:
        j = jobs()
        if j:
            first_job = j[0]
            result["first_job_at"] = now_iso()
            result["first_job_elapsed"] = int(time.time() - t0)
            result["job_count_at_first"] = len(j)
            break
        time.sleep(15)

    if not first_job:
        result["verdict"] = "不通过"
        result["reason"] = "静默窗口到期后 300 秒扫描周期内未观察到自动入队"
        (OUT / "t07_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    # 等待本用户全部 dream 作业完成，记录批次与游标。
    deadline = time.time() + 900
    while time.time() < deadline:
        j = jobs()
        active = [x for x in j if x["status"] in ("pending", "running")]
        if not active:
            break
        time.sleep(5)
    result["jobs_final"] = jobs()
    result["cursor_final"] = cursor()
    result["events_final"] = [e["event_id"] for e in events()]
    result["pages_final"] = pages()
    result["elapsed_total"] = int(time.time() - t0)
    final_cursor = (result["cursor_final"] or {}).get("last_event_id")
    ok_quiet = not result["early_enqueue"]
    ok_scan = result["first_job_elapsed"] <= QUIET + SCAN
    ok_cursor = str(final_cursor) == str(last["event_id"])
    ok_jobs = len(result["jobs_final"]) >= 3
    result["verdict"] = "通过" if all([ok_quiet, ok_scan, ok_cursor, ok_jobs]) else "不通过"
    result["checks"] = {
        "quiet_window_no_auto": ok_quiet,
        "enqueue_within_scan_cycle": ok_scan,
        "cursor_at_last_event": ok_cursor,
        "at_least_three_batches_2_2_1": ok_jobs,
    }
    (OUT / "t07_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()

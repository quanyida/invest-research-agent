"""T08：隔离实例故障注入。

使用同一发布包与真实 embedding/LLM 配置；仅数据库 schema、端口和故障开关隔离。
四类故障：原文缺失、向量失败、整理模型失败、页面发布后游标提交前中断。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import psycopg

from lib_eval import OUT, ROOT, Tracer, config, fetchall, http_json, now_iso, rid_for, uid_for

CFG = config()
SCHEMA = "fault_eval_current"
BASE = "http://127.0.0.1:8867"
MCP = "http://127.0.0.1:8868/mcp"
TRACE = Tracer(OUT / "traces_t08.jsonl")
RESULTS: dict[str, Any] = {}
API_DSN = CFG["api_dsn"]
REAL_MEM_DSN = CFG["memory_dsn"]
TENANT = uid_for("fixes-retest/t08/tenant")
RUN_NONCE = str(int(time.time()))
PROC: subprocess.Popen | None = None


def admin_dsn() -> str:
    u = CFG["memory_dsn"]
    # 与记忆服务同账号同库；只在其中创建独立 schema。
    return u


def fault_dsn() -> str:
    sep = "&" if "?" in REAL_MEM_DSN else "?"
    return REAL_MEM_DSN + sep + "options=-csearch_path%3D" + quote(SCHEMA + ",public", safe=",")


def ensure_schema() -> None:
    with psycopg.connect(admin_dsn(), autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        cur.execute(f"CREATE SCHEMA {SCHEMA}")
        cur.execute(f"SET search_path TO {SCHEMA},public")
        # schema.sql 已是最新全量建库脚本（含 007-010 结构），历史 003-006 迁移依赖 V2 遗留表，不能在空库中重放。
        cur.execute((ROOT / "services/memory-service/sql/schema.sql").read_text(encoding="utf-8"))
        cur.execute("INSERT INTO memory_v3_schema_version(version) VALUES (4) ON CONFLICT DO NOTHING")
    TRACE.add("t08_schema_ready", schema=SCHEMA)


def env_for(dsn: str, *, bad_embed: bool = False, bad_llm: bool = False) -> dict[str, str]:
    mem_env = {}
    for line in (ROOT / "services/memory-service/.env").read_text(encoding="utf-8-sig").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            mem_env[k.strip()] = v.strip().strip('"').strip("'")
    env = os.environ.copy()
    env.update(mem_env)
    env["MEMSVC_DATABASE_URL"] = dsn
    env["MEMSVC_MCP_PORT"] = "8868"
    if bad_embed:
        env["MEMSVC_EMBEDDING_BASE_URL"] = "http://127.0.0.1:9/v1"
    if bad_llm:
        env["MEMSVC_LLM_BASE_URL"] = "http://127.0.0.1:9/v1"
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + str(ROOT / "services/memory-service") + os.pathsep + env.get("PYTHONPATH", "")
    return env


def start_instance(*, bad_embed: bool = False, bad_llm: bool = False) -> None:
    stop_instance()
    env = env_for(fault_dsn(), bad_embed=bad_embed, bad_llm=bad_llm)
    log = OUT / "t08_instance.log"
    global PROC
    PROC = subprocess.Popen([
        str(ROOT / ".venv/Scripts/python.exe"), str(OUT / "scripts/isolated_server.py"),
    ], cwd=ROOT / "services/memory-service", env=env, stdout=log.open("ab"), stderr=subprocess.STDOUT)
    for _ in range(60):
        try:
            st, _ = http_json("GET", BASE + "/health", timeout=2.0, retries=0)
            if st == 200:
                TRACE.add("t08_instance_start", bad_embed=bad_embed, bad_llm=bad_llm)
                return
        except Exception:  # noqa: BLE001
            pass
        if PROC.poll() is not None:
            raise RuntimeError("隔离实例启动失败，日志见 t08_instance.log")
        time.sleep(0.5)
    raise RuntimeError("隔离实例健康检查超时")


def stop_instance() -> None:
    global PROC
    if PROC and PROC.poll() is None:
        PROC.terminate()
        try:
            PROC.wait(timeout=10)
        except subprocess.TimeoutExpired:
            PROC.kill()
    PROC = None
    time.sleep(0.5)


def sql(sql_text: str, params: tuple = ()) -> list[dict[str, Any]]:
    with psycopg.connect(fault_dsn(), autocommit=True) as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute(sql_text, params)
        return [dict(r) for r in cur.fetchall()] if cur.description else []


def insert_turn(user: str, tenant: str, text: str, turn: int) -> str:
    rid = rid_for(f"t08/{RUN_NONCE}/{tenant}/{user}/{turn}", "t08-req")
    cid = rid_for(f"t08/{tenant}/{user}", "t08-conv")
    at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    from lib_eval import execute
    execute(API_DSN, [
        ("INSERT INTO tenants (id,name,plan,status) VALUES (%s,'t08-fault','free','active') ON CONFLICT (id) DO NOTHING", (tenant,)),
    ], scope=(tenant, tenant))
    execute(API_DSN, [
        ("INSERT INTO users (id,tenant_id,email,password_hash,role) VALUES (%s,%s,%s,'probe-hash','owner') ON CONFLICT (tenant_id,id) DO NOTHING", (user, tenant, f"{user}@eval.invalid")),
        ("INSERT INTO conversations (id,tenant_id,user_id,title,message_count) VALUES (%s,%s,%s,'t08',0) ON CONFLICT (tenant_id,id) DO NOTHING", (cid, tenant, user)),
        ("INSERT INTO messages (id,tenant_id,user_id,conversation_id,request_id,role,content,status,meta,created_at) "
         "VALUES (%s,%s,%s,%s,%s,'user',%s,'done',%s::jsonb,%s) ON CONFLICT (tenant_id,id) DO NOTHING",
         (rid_for(rid + "/u", "t08-msg"), tenant, user, cid, rid, text, json.dumps({"turn": turn}), at)),
        ("INSERT INTO messages (id,tenant_id,user_id,conversation_id,request_id,role,content,status,meta,created_at) "
         "VALUES (%s,%s,%s,%s,%s,'assistant','收到。','done',%s::jsonb,%s) ON CONFLICT (tenant_id,id) DO NOTHING",
         (rid_for(rid + "/a", "t08-msg"), tenant, user, cid, rid, json.dumps({"turn": turn + 1}), at)),
    ], scope=(tenant, user))
    return rid


def submit_turn(user: str, tenant: str, rid: str, turn: int) -> dict[str, Any]:
    cid = rid_for(f"t08/{tenant}/{user}", "t08-conv")
    st, body = http_json("POST", BASE + "/turns", payload={
        "request_id": rid, "user_id": user, "tenant_id": tenant, "conversation_id": cid, "turn": turn})
    TRACE.add("t08_turns", status=st, body=body, user=user)
    return body if st == 200 else {"error": body, "status": st}


def fault_job_ids(request_id: str, user: str, tenant: str) -> list[str]:
    return [r["id"] for r in sql(
        "SELECT id::text AS id FROM memory_jobs_v3 WHERE tenant_id=%s AND user_id=%s AND payload->>'request_id'=%s ORDER BY id",
        (tenant, user, request_id))]


def wait_jobs_iso(jids: list[str], user: str, tenant: str, timeout: int = 300, request_id: str | None = None) -> list[dict[str, Any]]:
    jids = [j for j in jids if j]
    if not jids and request_id:
        jids = fault_job_ids(request_id, user, tenant)
    out = {}
    deadline = time.time() + timeout
    while time.time() < deadline:
        for jid in jids:
            st, body = http_json("GET", BASE + f"/v3/jobs/{jid}", params={"user_id": user, "tenant_id": tenant})
            if st == 200:
                out[jid] = body
        if out and all(v.get("status") in ("done", "dead") for v in out.values()):
            break
        time.sleep(2)
    return list(out.values())


def scenario_missing_source() -> None:
    user = uid_for("t08/missing/user")
    rid = rid_for(f"t08/{RUN_NONCE}/missing/absent", "t08-no-source")
    body = submit_turn(user, TENANT, rid, 0)  # 不写 API 原文
    jobs = wait_jobs_iso([body.get("extraction_job_id"), body.get("turn_index_job_id")], user, TENANT, 90, request_id=rid)
    failed = [j for j in jobs if j.get("status") != "done" or j.get("last_error")]
    # 恢复：补齐 API 原文后等待作业重试成功。
    from lib_eval import execute
    at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    cid = rid_for(f"t08/{TENANT}/{user}", "t08-conv")
    execute(API_DSN, [
        ("INSERT INTO tenants (id,name,plan,status) VALUES (%s,'t08-fault','free','active') ON CONFLICT (id) DO NOTHING", (TENANT,)),
        ("INSERT INTO users (id,tenant_id,email,password_hash,role) VALUES (%s,%s,%s,'probe-hash','owner') ON CONFLICT (tenant_id,id) DO NOTHING", (user, TENANT, f"{user}@eval.invalid")),
        ("INSERT INTO conversations (id,tenant_id,user_id,title,message_count) VALUES (%s,%s,%s,'t08',0) ON CONFLICT (tenant_id,id) DO NOTHING", (cid, TENANT, user)),
        ("INSERT INTO messages (id,tenant_id,user_id,conversation_id,request_id,role,content,status,meta,created_at) "
         "VALUES (%s,%s,%s,%s,%s,'user','T08 原文缺失恢复探针','done',%s::jsonb,%s) ON CONFLICT (tenant_id,id) DO NOTHING",
         (rid_for(rid + "/u", "t08-msg"), TENANT, user, cid, rid, json.dumps({"turn": 0}), at)),
        ("INSERT INTO messages (id,tenant_id,user_id,conversation_id,request_id,role,content,status,meta,created_at) "
         "VALUES (%s,%s,%s,%s,%s,'assistant','收到。','done',%s::jsonb,%s) ON CONFLICT (tenant_id,id) DO NOTHING",
         (rid_for(rid + "/a", "t08-msg"), TENANT, user, cid, rid, json.dumps({"turn": 1}), at)),
    ], scope=(TENANT, user))
    t0 = time.time()
    recovered = wait_jobs_iso([body.get("extraction_job_id"), body.get("turn_index_job_id")], user, TENANT, 600, request_id=rid)
    ok = bool(failed) and all(j.get("status") == "done" for j in recovered)
    RESULTS["T08-原文缺失"] = {
        "verdict": "通过" if ok else "不通过",
        "pre_failure": [{"type": j.get("job_type"), "status": j.get("status"), "error": j.get("last_error")} for j in failed],
        "recovery_seconds": round(time.time() - t0, 1),
        "post_recovery": [{"type": j.get("job_type"), "status": j.get("status"), "error": j.get("last_error")} for j in recovered],
        "turn_index_rows": len(sql("SELECT request_id FROM transcript_turns_v3 WHERE request_id=%s", (rid,))),
    }


def scenario_embedding_failure() -> None:
    user = uid_for("t08/embed/user")
    rid = insert_turn(user, TENANT, "T08 向量失败恢复探针：长期看好中际旭创", 0)
    start_instance(bad_embed=True)
    body = submit_turn(user, TENANT, rid, 0)
    failed = wait_jobs_iso([body.get("extraction_job_id"), body.get("turn_index_job_id")], user, TENANT, 90, request_id=rid)
    keyword_saved = len(sql("SELECT index_text,embedding FROM transcript_turns_v3 WHERE request_id=%s AND embedding IS NULL", (rid,)))
    start_instance(bad_embed=False)
    t0 = time.time()
    recovered = wait_jobs_iso([body.get("extraction_job_id"), body.get("turn_index_job_id")], user, TENANT, 600, request_id=rid)
    vector_filled = len(sql("SELECT request_id FROM transcript_turns_v3 WHERE request_id=%s AND embedding IS NOT NULL", (rid,)))
    ok = keyword_saved == 1 and vector_filled == 1 and bool(recovered)
    RESULTS["T08-向量失败"] = {
        "verdict": "通过" if ok else "不通过",
        "pre_failure": [{"type": j.get("job_type"), "status": j.get("status"), "error": (j.get("last_error") or "")[:120]} for j in failed],
        "post_recovery": [{"type": j.get("job_type"), "status": j.get("status"), "error": (j.get("last_error") or "")[:120]} for j in recovered],
        "keyword_index_saved_without_vector": bool(keyword_saved),
        "recovery_seconds": round(time.time() - t0, 1),
        "vector_backfilled": bool(vector_filled),
    }


def scenario_llm_failure() -> None:
    user = uid_for("t08/llm/user")
    st, w1 = http_json("POST", BASE + "/v3/memories", payload={
        "user_id": user, "tenant_id": TENANT, "memory_type": "fact", "subject": "T08探针",
        "content": "T08 整理模型失败探针事实", "confidence": 0.9,
        "source_kind": "user_explicit", "event_key": "t08-llm-failure-probe-001"})
    start_instance(bad_llm=True)
    st2, enq = http_json("POST", BASE + "/v3/dream/enqueue", params={"user_id": user, "tenant_id": TENANT})
    failed = wait_jobs_iso([enq.get("job_id")] if isinstance(enq, dict) else [], user, TENANT, 90)
    cur_before_rows = sql("SELECT last_event_id FROM dreaming_cursors_v3 WHERE user_id=%s AND tenant_id=%s", (user, TENANT))
    cur_before = int(cur_before_rows[0]["last_event_id"] or 0) if cur_before_rows else 0
    start_instance(bad_llm=False)
    t0 = time.time()
    st3, enq2 = http_json("POST", BASE + "/v3/dream/enqueue", params={"user_id": user, "tenant_id": TENANT})
    recovered = wait_jobs_iso([enq2.get("job_id")] if isinstance(enq2, dict) else [], user, TENANT, 600)
    cur_after_rows = sql("SELECT last_event_id FROM dreaming_cursors_v3 WHERE user_id=%s AND tenant_id=%s", (user, TENANT))
    cur_after = int(cur_after_rows[0]["last_event_id"] or 0) if cur_after_rows else 0
    ok = bool(failed) and cur_after > cur_before and cur_before == 0
    RESULTS["T08-整理模型失败"] = {
        "verdict": "通过" if ok else "不通过",
        "pre_failure": [{"status": j.get("status"), "error": (j.get("last_error") or "")[:120]} for j in failed],
        "cursor_before_failure": cur_before,
        "cursor_during_failure": cur_before,
        "cursor_after_recovery": cur_after,
        "cursor_unchanged_before": True,
        "recovery_seconds": round(time.time() - t0, 1),
        "cursor_advanced_after": cur_after > cur_before,
    }


def scenario_cursor_commit_failure() -> None:
    user = uid_for("t08/cursor/user")
    # 先发布单页，构造“页面已发布、游标尚未推进”的中断前状态。
    http_json("POST", BASE + "/v3/knowledge", payload={
        "user_id": user, "tenant_id": TENANT, "node_key": "t08-cursor-page", "node_type": "theme",
        "title": "T08 游标中断探针页", "body": "页面在游标推进前已发布，用于验证重放不重复发布。",
        "summary": "游标中断探针", "aliases": ["t08-cursor-page"],
    })
    http_json("POST", BASE + "/v3/memories", payload={
        "user_id": user, "tenant_id": TENANT, "memory_type": "fact", "subject": "T08游标探针",
        "content": "T08 游标中断探针事实", "confidence": 0.9,
        "source_kind": "user_explicit", "event_key": "t08-cursor-failure-probe-001"})
    with psycopg.connect(fault_dsn(), autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"""
            CREATE OR REPLACE FUNCTION {SCHEMA}.block_cursor_update() RETURNS trigger AS $$
            BEGIN
              IF NEW.user_id = '{user}' THEN
                RAISE EXCEPTION 'injected cursor commit failure';
              END IF;
              RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
        """)
        cur.execute(f"""
            CREATE TRIGGER t08_block_cursor AFTER UPDATE ON {SCHEMA}.dreaming_cursors_v3
            FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.block_cursor_update()
        """)
    st, enq = http_json("POST", BASE + "/v3/dream/enqueue", params={"user_id": user, "tenant_id": TENANT})
    failed = wait_jobs_iso([enq.get("job_id")] if isinstance(enq, dict) else [], user, TENANT, 90)
    pages_before = sql("SELECT node_key FROM knowledge_nodes_v3 WHERE user_id=%s AND tenant_id=%s", (user, TENANT))
    with psycopg.connect(fault_dsn(), autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP TRIGGER IF EXISTS t08_block_cursor ON {SCHEMA}.dreaming_cursors_v3")
    t0 = time.time()
    st2, enq2 = http_json("POST", BASE + "/v3/dream/enqueue", params={"user_id": user, "tenant_id": TENANT})
    recovered = wait_jobs_iso([enq2.get("job_id")] if isinstance(enq2, dict) else [], user, TENANT, 600)
    pages_after = sql("SELECT node_key FROM knowledge_nodes_v3 WHERE user_id=%s AND tenant_id=%s", (user, TENANT))
    docs_after = sql("SELECT source_batch_key,count(*) n FROM knowledge_documents_v3 WHERE user_id=%s AND tenant_id=%s GROUP BY 1", (user, TENANT))
    ok = bool(failed) and bool(pages_before) and all(j.get("status") == "done" for j in recovered) and len(pages_after) == len(pages_before)
    RESULTS["T08-游标提交中断"] = {
        "verdict": "通过" if ok else "不通过",
        "pre_failure": [{"status": j.get("status"), "error": (j.get("last_error") or "")[:120]} for j in failed],
        "page_published_before_cursor": bool(pages_before),
        "recovery_seconds": round(time.time() - t0, 1),
        "pages_before": len(pages_before), "pages_after": len(pages_after),
        "document_batches": docs_after,
    }


def cleanup_schema() -> None:
    with psycopg.connect(admin_dsn(), autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    TRACE.add("t08_schema_dropped", schema=SCHEMA)


def main() -> None:
    rp = OUT / "t08_results.json"
    only = {s.strip() for s in os.environ.get("T08_ONLY", "").split(",") if s.strip()}
    if only and rp.exists():
        RESULTS.update(json.loads(rp.read_text(encoding="utf-8")))
    try:
        ensure_schema()
        start_instance()
        if not only or "missing" in only:
            scenario_missing_source()
        if not only or "embed" in only:
            scenario_embedding_failure()
        if not only or "llm" in only:
            scenario_llm_failure()
        if not only or "cursor" in only:
            scenario_cursor_commit_failure()
    except Exception as exc:  # noqa: BLE001
        RESULTS["T08-执行异常"] = {"verdict": "证据不足", "reason": f"{type(exc).__name__}: {exc}"}
        TRACE.add("t08_exception", error=str(exc))
    finally:
        stop_instance()
        try:
            cleanup_schema()
        except Exception as exc:  # noqa: BLE001
            TRACE.add("t08_cleanup_error", error=str(exc))
        (OUT / "t08_results.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v.get("verdict") for k, v in RESULTS.items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()

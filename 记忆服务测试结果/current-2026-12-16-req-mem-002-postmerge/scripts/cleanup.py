"""清理本批验收写入的所有合成数据；报告与轨迹保留。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import psycopg

from lib_eval import OUT, ROOT, config, fetchall, load_env, now_iso, uid_for

CFG = config()
TENANTS = [
    uid_for("fixes-retest-2026-12-14-01/tenant"),
    uid_for("fixes-retest-2026-12-14-01/tenant2"),
    uid_for("fixes-retest/t07/tenant"),
    uid_for("fixes-retest/t08/tenant"),
]
_auth_tenants = OUT / "t06_api_tenants.json"
if _auth_tenants.exists():
    TENANTS += [t for t in json.loads(_auth_tenants.read_text(encoding="utf-8")) if t]
TENANTS = list(dict.fromkeys(TENANTS))


def admin_api_dsn() -> str:
    env_dsn = os.environ.get("API_DATABASE_URL") or load_env(ROOT / ".env.example").get("API_DATABASE_URL")
    if env_dsn:
        return env_dsn.replace("postgresql+psycopg://", "postgresql://")
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    user = re.search(r"POSTGRES_USER:\s*(\S+)", text).group(1)
    raw = re.search(r"POSTGRES_PASSWORD:\s*\$\{([^}:]+)(?::-([^}]*))?\}", text)
    local_env = load_env(ROOT / ".env")
    pwd = os.environ.get("POSTGRES_ADMIN_PASSWORD") or local_env.get("POSTGRES_ADMIN_PASSWORD")
    pwd = pwd or (raw.group(2) if raw and raw.group(2) else "")
    if not pwd:
        raise RuntimeError("POSTGRES_ADMIN_PASSWORD 未配置：请从本地环境提供，避免把口令写入评测脚本")
    return f"postgresql://{user}:{pwd}@127.0.0.1:55432/invest_api"


def cleanup_api() -> dict[str, int]:
    out = {}
    with psycopg.connect(admin_api_dsn(), autocommit=True) as conn, conn.cursor() as cur:
        for t in TENANTS:
            for table, col in [("messages", "tenant_id"), ("conversations", "tenant_id"), ("users", "tenant_id"), ("tenants", "id")]:
                cur.execute(f"DELETE FROM {table} WHERE {col}=%s", (t,))
                out.setdefault(table, 0)
                out[table] += cur.rowcount
    return out


def cleanup_memory() -> dict[str, int]:
    out = {}
    with psycopg.connect(CFG["memory_dsn"], autocommit=True) as conn, conn.cursor() as cur:
        for t in TENANTS:
            cur.execute("DELETE FROM knowledge_evidence_v3 WHERE document_id IN (SELECT id FROM knowledge_documents_v3 WHERE tenant_id=%s)", (t,))
            out["knowledge_evidence_v3"] = out.get("knowledge_evidence_v3", 0) + cur.rowcount
            for table in ["knowledge_events_v3", "knowledge_edges_v3", "knowledge_documents_v3", "knowledge_nodes_v3",
                          "memory_events_v3", "memory_items_v3", "transcript_turns_v3", "memory_jobs_v3", "dreaming_cursors_v3"]:
                cur.execute(f"DELETE FROM {table} WHERE tenant_id=%s", (t,))
                out[table] = out.get(table, 0) + cur.rowcount
    return out


def verify() -> dict[str, list[int]]:
    api = {}
    with psycopg.connect(admin_api_dsn(), autocommit=True) as conn, conn.cursor() as cur:
        for table, col in [("messages", "tenant_id"), ("conversations", "tenant_id"), ("users", "tenant_id"), ("tenants", "id")]:
            cur.execute(f"SELECT count(*) FROM {table} WHERE {col} = ANY(%s::uuid[])", (TENANTS,))
            api[table] = cur.fetchone()[0]
    mem = {}
    with psycopg.connect(CFG["memory_dsn"], autocommit=True) as conn, conn.cursor() as cur:
        for table in ["memory_items_v3", "memory_events_v3", "transcript_turns_v3", "knowledge_nodes_v3",
                      "knowledge_documents_v3", "knowledge_events_v3", "memory_jobs_v3", "dreaming_cursors_v3"]:
            cur.execute(f"SELECT count(*) FROM {table} WHERE tenant_id = ANY(%s::text[])", (TENANTS,))
            mem[table] = cur.fetchone()[0]
    return {"api": api, "memory": mem}


def main() -> None:
    verify_only = "--verify-only" in sys.argv
    before = verify()
    deleted = {"api": {}, "memory": {}}
    if not verify_only:
        deleted = {"api": cleanup_api(), "memory": cleanup_memory()}
    after = verify()
    (OUT / "cleanup_result.json").write_text(json.dumps({
        "finished_at": now_iso(), "tenants": TENANTS, "before": before,
        "deleted": deleted, "after": after,
        "clean": all(v == 0 for v in after["api"].values()) and all(v == 0 for v in after["memory"].values()),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"before": before, "deleted": deleted, "after": after}, ensure_ascii=False))


if __name__ == "__main__":
    main()

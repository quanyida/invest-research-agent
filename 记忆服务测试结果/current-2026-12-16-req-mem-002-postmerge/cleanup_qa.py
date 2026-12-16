"""清理本次 QA 写入的 C 层冻结题集用户与 D 层 E2E 用户，并核对残留。"""
import json
import os
from pathlib import Path

import psycopg

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]


def dsn(key, env_file, prefix):
    if os.environ.get(key):
        return os.environ[key].replace("postgresql+psycopg://", "postgresql://")
    for line in (ROOT / env_file).read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith(key + "="):
            return line.strip().split("=", 1)[1].strip().strip("'\"").replace(
                "postgresql+psycopg://", "postgresql://"
            )
    raise RuntimeError("缺少 " + key)


MEM_DSN = dsn("MEMSVC_DATABASE_URL", "services/memory-service/.env", "memory")
API_DSN = dsn("API_DATABASE_URL", ".env", "invest_api")

prep = json.loads((OUT / "prepared.json").read_text(encoding="utf-8"))
c_tenant = prep["tenant"]
c_users = [v["user_id"] for v in prep["cases"].values()]
d = json.loads((OUT / "d_layer_results.json").read_text(encoding="utf-8"))
d_users = [x["user_id"] for x in d["details"]]
d_tenants = [x["tenant_id"] for x in d["details"]]
users = c_users + d_users
tenants = list(dict.fromkeys([c_tenant] + d_tenants))

with psycopg.connect(MEM_DSN, connect_timeout=10, autocommit=True) as conn:
    with conn.cursor() as cur:
        for u in users:
            cur.execute("DELETE FROM knowledge_evidence_v3 WHERE document_id IN "
                        "(SELECT id FROM knowledge_documents_v3 WHERE user_id=%s)", (u,))
            for table in ["knowledge_events_v3", "knowledge_edges_v3", "knowledge_documents_v3",
                          "knowledge_nodes_v3", "memory_events_v3", "memory_jobs_v3", "memory_items_v3"]:
                try:
                    cur.execute("DELETE FROM " + table + " WHERE user_id=%s", (u,))
                except Exception:
                    conn.rollback()
        cur.execute("SELECT count(*) FROM memory_items_v3 WHERE user_id = ANY(%s::text[])", (users,))
        residual_mem = cur.fetchone()[0]

with psycopg.connect(API_DSN, connect_timeout=10, autocommit=True) as conn:
    with conn.cursor() as cur:
        for u in users:
            for table in ["messages", "conversations", "user_memory_events", "sessions",
                          "user_investment_profiles", "usage_daily", "feedback"]:
                cur.execute("DELETE FROM " + table + " WHERE user_id=%s", (u,))
            cur.execute("DELETE FROM users WHERE id=%s", (u,))
        for t in tenants:
            cur.execute("DELETE FROM tenants WHERE id=%s", (t,))
        cur.execute("SELECT count(*) FROM users WHERE id = ANY(%s::uuid[])", ([u for u in users],))
        residual_api = cur.fetchone()[0]

print(json.dumps({"users": len(users), "tenants": len(tenants),
                  "residual_memory_items": residual_mem, "residual_api_users": residual_api},
                 ensure_ascii=False))

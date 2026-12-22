"""Request-scoped L4 traces and committed extraction results."""
import asyncio
from contextlib import asynccontextmanager
import json
from uuid import UUID

from ..adapters import api
from . import trace


@asynccontextmanager
async def monitor(principal):
    parent = trace.scope(principal["tenant_id"], principal["user_id"])
    parent.mkdir(parents=True, exist_ok=True)
    try:
        yield
        await finish(principal)
    finally:
        if parent.exists() and not any(parent.iterdir()):
            parent.rmdir()


def extraction(conn, row):
    scope = (row["tenant_id"], row["user_id"], str(row["request_id"]), str(row["conversation_id"]))
    job = conn.execute("""
        SELECT status FROM memory_jobs_v3 WHERE tenant_id=%s AND user_id=%s
        AND payload->>'request_id'=%s AND payload->>'conversation_id'=%s
        AND job_type='memory_extract'
    """, scope).fetchone()
    if not job or job[0] != "done":
        return dict(job=job[0] if job else "missing")
    items = conn.execute("""
        SELECT id, memory_type, content, subject, dimension,
               EXISTS (SELECT 1 FROM memory_events_v3 e
                       WHERE e.tenant_id=m.tenant_id AND e.user_id=m.user_id
                         AND e.event_type='superseded' AND e.payload->>'by'=m.id::text)
        FROM memory_items_v3 m WHERE tenant_id=%s AND user_id=%s AND source_request=%s
        AND conversation_id=%s ORDER BY created_at,id
    """, scope).fetchall()
    return dict(job="done", writes=[
        dict(id=str(key), kind=kind, content=content, subject=subject, dimension=dim,
             action="supersede" if previous else "insert")
        for key, kind, content, subject, dim, previous in items])


def read_trace(row):
    folder = trace.scope(row["tenant_id"], row["user_id"]) / str(UUID(str(row["request_id"])))
    result = {}
    for kind in ("recall", "assembly", "injection", "memory_search"):
        records = []
        for path in sorted(folder.glob(kind + "-*.json")):
            records.append(json.loads(path.read_text(encoding="utf8")))
            path.unlink()
        if records:
            if len(records) > 1:
                result.setdefault("history", {})[kind] = records
            result["context" if kind == "injection" else kind] = records[-1]
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
    return result


async def finish(row):
    import psycopg
    data = row["trace"] = read_trace(row)
    try:
        with api.local_memory_db() as conn:
            for attempt in range(61):
                state = extraction(conn, row)
                if state["job"] in ("done", "dead") or (attempt >= 8 and state["job"] == "missing"):
                    break
                if attempt < 60:
                    await asyncio.sleep(.5)
            data.update(state)
    except (psycopg.Error, OSError, ValueError, StopIteration):
        data["job"] = "unavailable"

import json
from pathlib import Path
import secrets
from uuid import UUID, uuid4

API = "http://127.0.0.1:8000/api/v1/"


def local_agent_db():
    return _local_db(".env", "AGENT_DATABASE_URL", "invest_agent")


def local_memory_db():
    return _local_db("services/memory-service/.env", "MEMSVC_DATABASE_URL", "memory")


def _local_db(path, key, database):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    env = (Path(__file__).resolve().parents[2] / path).read_text(encoding="utf-8-sig")
    url = next(line.split("=", 1)[1].strip().strip("'\"") for line in env.splitlines()
               if line.startswith(key + "="))
    params = conninfo_to_dict(url.replace("postgresql+psycopg://", "postgresql://", 1))
    if (params.get("host"), params.get("port"), params.get("dbname")) != (
            "127.0.0.1", "55434", database):
        raise ValueError(f"仅允许本地 55434/{database}")
    return psycopg.connect(
        host="127.0.0.1", hostaddr="127.0.0.1", port=55434, dbname=database,
        user=params["user"], password=params["password"], connect_timeout=3, autocommit=True,
        options="-c default_transaction_read_only=on -c timezone=Asia/Shanghai -c statement_timeout=5000",
    )


def set_scope(conn, record):
    scope = tuple(str(UUID(record[key])) for key in ("tenant_id", "user_id"))
    conn.execute("SELECT set_config('app.tenant_id', %s, true), set_config('app.user_id', %s, true)", scope)


async def register(client, row):
    auth = await client.post("auth/register", json={
        "email": f"answer-eval-{uuid4().hex}@example.invalid",
        "password": secrets.token_urlsafe(32), "tenant_name": "Answer Eval",
    })
    principal = auth.raise_for_status().json()
    row.update(tenant_id=principal["tenant"]["id"], user_id=principal["user"]["id"])


async def stream_chat(client, row, body, drain, *, capture_memory=False):
    async with client.stream("POST", "chat", json=body) as response:
        response.raise_for_status()
        event = ""
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            if capture_memory and event in ("memory_context", "memory_write") and line.startswith("data:"):
                row[event] = json.loads(line[5:])
            if line.startswith("data:") and event in ("meta", "run_detached", "done", "error"):
                data = json.loads(line[5:])
                if event == "done" and isinstance(data.get("answer"), str):
                    row["delivered_answer"] = data["answer"]
                if data.get("message_id"):
                    for key in ("message_id", "request_id", "conversation_id"):
                        if data.get(key):
                            row[key] = str(UUID(data[key]))
                    if drain:
                        continue
                    return
                if event == "error":
                    row["error_code"] = data.get("code", "stream_error")
                    break
    if not row.get("message_id"):
        raise ValueError("missing_message_id")


def snapshot(conn, row):
    with conn.transaction():
        set_scope(conn, row)
        scope = (row["tenant_id"], row["user_id"], row["message_id"])
        run = conn.execute("""
            SELECT c.id AS run_id, c.request_id, c.conversation_id, c.turn, c.question,
                   c.status AS run_status, c.attempt, c.error_code AS run_error,
                   r.status, r.answer, r.usage, r.error_code,
                   r.meta->>'answer_quality' AS answer_quality, r.meta->'quality_issues' AS quality_issues,
                   r.meta->'verify' AS verification, r.meta->>'engine' AS engine
            FROM chat_runs c LEFT JOIN run_results r ON r.run_id=c.id AND r.tenant_id=c.tenant_id
              AND r.user_id=c.user_id AND r.message_id=c.message_id AND r.conversation_id=c.conversation_id
            WHERE c.tenant_id=%s AND c.user_id=%s AND c.message_id=%s AND c.run_type='chat'
            ORDER BY c.created_at DESC LIMIT 1
        """, scope).fetchone()
        if (not run or run["question"] != row["question"]
                or any(key in row and str(run[key]) != str(row[key])
                       for key in ("run_id", "request_id", "conversation_id"))):
            raise ValueError("run_mismatch")
        row.update(run_id=str(run["run_id"]), run_status=run["run_status"])
        if run["run_status"] in ("queued", "running") or (
                not run["status"] and run["run_status"] == "done"):
            return False
        run["status"] = run["status"] or run["run_status"]
        for table, order in (("evidence", "seq"), ("tool_calls", "created_at,id"), ("llm_calls", "created_at,id")):
            query = f"SELECT * FROM {table} WHERE tenant_id=%s AND user_id=%s AND message_id=%s"
            params = scope
            if table != "evidence":
                query += " AND request_id=%s"
                params += (run["request_id"],)
            run[table] = conn.execute(query + " ORDER BY " + order, params).fetchall()
        row.update(run)
        return True

"""Collect real local chat turns, or rebuild Answer Eval inputs from frozen records."""
import argparse
import asyncio
import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import psycopg
from psycopg.rows import dict_row

from packages.contracts import RunCreateRequest
from packages.env import ROOT, load_dotenv
from .run_answer_eval import HERE, REF, flatten_facts, local_agent_db, read_rows, set_scope

API = "http://127.0.0.1:8000/api/v1/"
DEFAULT_CASES = HERE / "answer_live_v1.jsonl"


async def submit(client, row, *, drain=False):
    if "conversation_id" not in row:
        await register(client, row)
    body = {"message": row["question"], "client_request_id": row["client_request_id"]}
    if "conversation_id" in row:
        body["conversation_id"] = row["conversation_id"]
    await stream_chat(client, row, body, drain)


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


async def submit_agent(client, row):
    load_dotenv(ROOT / ".env")
    payload = RunCreateRequest(
        tenant_id=uuid4(), user_id=uuid4(), conversation_id=uuid4(), message_id=uuid4(),
        request_id=uuid4(), creation_reason="new_turn", question=row["question"],
        turn=1, client_request_id=row["client_request_id"],
    ).model_dump(mode="json")
    row.update(payload)
    headers = {"X-Tenant-Id": row["tenant_id"], "X-User-Id": row["user_id"],
               "Idempotency-Key": row["request_id"],
               "X-Internal-Token": os.getenv("AGENT_INTERNAL_TOKEN", "dev-internal-token")}
    response = await client.post("http://127.0.0.1:8001/internal/v1/chat-runs", headers=headers, json=payload)
    if response.raise_for_status().json()["message_id"] != row["message_id"]:
        raise ValueError("message_mismatch")


def snapshot(conn, row):
    with conn.transaction():
        set_scope(conn, row)
        scope = (row["tenant_id"], row["user_id"], row["message_id"])
        run = conn.execute("""
            SELECT c.id AS run_id, c.request_id, c.conversation_id, c.turn, c.question,
                   c.status AS run_status, c.attempt, c.error_code AS run_error,
                   r.status, r.answer, r.usage, r.error_code,
                   r.meta->>'degraded_reason' AS degraded_reason, r.meta->>'engine' AS engine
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
                not run["status"] and run["run_status"] in ("done", "degraded")):
            return False
        # A completed queue job can still carry a degraded answer.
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


async def collect(case, timeout, mode):
    start = time.monotonic()
    row = dict(mode=mode, id=case["id"], question=case["question"], client_request_id=str(uuid4()),
               started_at=datetime.now(timezone.utc).isoformat(), status="error")
    try:
        async with asyncio.timeout(timeout):
            with local_agent_db() as conn:
                conn.row_factory = dict_row
                async with httpx.AsyncClient(base_url=API, trust_env=False, timeout=timeout) as client:
                    if case.get("context"):
                        first = dict(question=case["context"], client_request_id=str(uuid4()))
                        # Let the API finalize the first message before submitting its follow-up.
                        await submit(client, first, drain=True)
                        while not snapshot(conn, first):
                            await asyncio.sleep(1)
                        row["previous"] = first
                        if first["status"] != "done" or not first.get("answer"):
                            raise ValueError("context_failed")
                        for key in ("tenant_id", "user_id", "conversation_id"):
                            row[key] = str(first[key])
                    await (submit_agent if mode == "agent" else submit)(client, row)
                    if "previous" in row and row["conversation_id"] != str(first["conversation_id"]):
                        raise ValueError("run_mismatch")
                while not snapshot(conn, row):
                    await asyncio.sleep(1)
    except (TimeoutError, httpx.TimeoutException):
        row.update(status="timeout", error_code="deadline_exceeded")
    except httpx.HTTPStatusError as exc:
        endpoint = exc.request.url.path.rsplit("/", 1)[-1]
        row["error_code"] = f"{endpoint}_http_{exc.response.status_code}"
    except (httpx.HTTPError, psycopg.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
        row.setdefault("error_code", str(exc) if type(exc) is ValueError and str(exc) in
                       {"missing_message_id", "run_mismatch", "message_mismatch", "context_failed"}
                       else type(exc).__name__)
    row["wall_ms"] = round((time.monotonic() - start) * 1000)
    return row


def encode(row):
    return json.dumps(row, ensure_ascii=False, default=str) + "\n"


async def capture(cases, out, timeout, mode):
    limit = asyncio.Semaphore(2)

    async def one(case):
        async with limit:
            return await collect(case, timeout, mode)

    with (out / "frozen.jsonl").open("x", encoding="utf8") as file:
        for task in asyncio.as_completed([one(c) for c in cases]):
            row = await task
            file.write(encode(row))
            file.flush()
            print(row["id"], row["status"], row.get("error_code"), row["wall_ms"], flush=True)


def answer_record(row):
    evidence = row["evidence"]
    facts = flatten_facts(
        (e["seq"], e["tool"] or e["upstream_tool"], e["facts"], e["data_as_of"],
         e["source_published_at"], e["period_end"]) for e in evidence if e["facts"]
    )
    raw = [{"citation_id": f"E{row['turn']}-{e['seq']}", "raw_excerpt": e["raw_excerpt"],
            "truncated": e.get("truncated"), "source_title": e.get("source_title"),
            "source_url": e.get("source_url"), "tool": e["tool"] or e.get("upstream_tool")}
           for e in evidence]
    return dict(id=row["id"], run_id=row["run_id"], question=row["question"], answer=row["answer"],
                turn=row["turn"], facts=facts, evidence=raw)


def export(rows, out):
    answers, runs, summary = [], [], []
    for row in sorted(rows, key=lambda x: x["id"]):
        ok = row["status"] == "done" and bool((row.get("answer") or "").strip())
        if ok:
            answers.append(answer_record(row))
            runs.append({k: row[k] for k in ("id", "run_id", "tenant_id", "user_id")})
        evidence = row.get("evidence", [])
        usage = row.get("usage") or {}
        citations = REF.findall(row.get("answer") or "")
        available = {f"E{row['turn']}-{e['seq']}" for e in evidence}
        available.update(f.get("fact_id") for e in evidence for f in e["facts"] or [])
        summary.append(dict(
            citations=len(citations), unresolved=sorted(set(citations) - available),
            id=row["id"], mode=row["mode"], status=row["status"], captured=ok,
            error=row.get("error_code") or row.get("run_error") or row.get("degraded_reason"),
            wall_ms=row["wall_ms"], elapsed_ms=usage.get("elapsed_ms"),
            tokens=usage.get("total_tokens"), tools=usage.get("tool_calls"),
            tool_rows=len(row.get("tool_calls", [])), llm_rows=len(row.get("llm_calls", [])),
            evidence=len(evidence), facts=sum(len(e["facts"] or []) for e in evidence),
            raw=sum(bool(e.get("raw_excerpt")) for e in evidence),
            truncated=sum(bool(e.get("truncated")) for e in evidence),
        ))
    for name, records in (("answers", answers), ("runs", runs)):
        (out / f"{name}.jsonl").write_text("".join(map(encode, records)), "utf8")
    report = dict(total=len(rows), captured=len(answers),
                  with_evidence=sum(r["captured"] and r["evidence"] > 0 for r in summary),
                  total_tokens=sum(r["tokens"] or 0 for r in summary),
                  missing_usage=sum(r["tokens"] is None for r in summary), results=summary)
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    lines = ["# Answer Eval · 采集报告", "",
             f"成功 {len(answers)}/{len(rows)}，有证据 {report['with_evidence']}，"
             f"已知 Token {report['total_tokens']}，用量缺失 {report['missing_usage']} 题。", "",
             "|题号|入口|状态|错误|用时 ms|Token|工具调用|工具日志|模型日志|证据|结构化事实|原文|截断|引用次数|",
             "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for item in summary:
        fields = ("id", "mode", "status", "error", "wall_ms", "tokens", "tools",
                  "tool_rows", "llm_rows", "evidence", "facts", "raw", "truncated", "citations")
        lines.append("|" + "|".join(str(item[k]) if item[k] is not None else "-" for k in fields) + "|")
    (out / "report.md").write_text("\n".join(lines) + "\n", "utf8")
    print(lines[2])
    return int(len(answers) != len(rows))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--live", choices=("api", "agent"))
    source.add_argument("--replay", type=Path)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--only", help="逗号分隔题号")
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    records = read_rows(args.replay or args.cases)
    keys = [key.strip() for key in args.only.split(",")] if args.only else list(records)
    if len(set(keys)) != len(keys) or set(keys) - records.keys() or args.timeout <= 0:
        parser.error("题号不存在、重复或超时参数无效")
    rows = [records[key] for key in keys]
    if args.live == "agent" and any(r.get("context") for r in rows):
        parser.error("多轮采集需要 --live api")
    if any(not r["question"].strip() or len(r["question"]) > 2000 for r in rows):
        parser.error("问题为空或超过 2000 字符")
    args.out.mkdir(parents=True, exist_ok=False)
    if args.live:
        asyncio.run(capture(rows, args.out, args.timeout, args.live))
        rows = list(read_rows(args.out / "frozen.jsonl").values())
    return export(rows, args.out)


if __name__ == "__main__":
    raise SystemExit(main())

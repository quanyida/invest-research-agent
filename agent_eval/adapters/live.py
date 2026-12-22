"""Local API driver. Only receives execution inputs."""
import asyncio
import time
from datetime import datetime, timezone
from contextlib import AsyncExitStack
from uuid import uuid4

import httpx

from psycopg.rows import dict_row

from . import api
from ..collectors import select


async def chat(inputs, *, collectors=None):
    users = {}
    conversations = {}
    completed = set()
    async with AsyncExitStack() as stack:
        conn = stack.enter_context(api.local_agent_db())
        conn.row_factory = dict_row
        memory = await stack.enter_async_context(httpx.AsyncClient(
            base_url="http://127.0.0.1:8765/v3/", trust_env=False, timeout=60))
        for item in inputs:
            start = time.monotonic()
            user = item.get("actor", "default")
            key = user, item.get("session", "default")
            row = dict(started_at=datetime.now(timezone.utc).isoformat(), question=item["question"], status="error", client_request_id=str(uuid4()))
            if item.get("requires_context") and key not in completed:
                yield dict(row, error_code="context_failed", wall_ms=0)
                continue
            completed.discard(key)
            try:
                async with asyncio.timeout(210):
                    if user not in users:
                        client = await stack.enter_async_context(
                            httpx.AsyncClient(base_url=api.API, trust_env=False, timeout=210))
                        principal = {}
                        await api.register(client, principal)
                        users[user] = client, principal
                    client, principal = users[user]
                    row.update(principal)
                    if item.get("operation") == "seed_preference":
                        response = await memory.post("memories", json=dict(
                            principal, content=item["question"], event_key=uuid4().hex,
                            memory_type="investment_preference", subject="投资风格",
                            dimension="风险偏好"))
                        row.update(status="done", write_source="seed_preference", memory_write=response.raise_for_status().json())
                        row["wall_ms"] = round(1000 * (time.monotonic() - start))
                        yield row
                        continue
                    if item.get("probe"):
                        response = await memory.post("search", json=dict(principal, query=item["question"]))
                        if response.is_success:
                            hits = response.json()["hits"]
                            row["ranking"] = dict(contents=[h.get("content", "") for h in hits], complete=True)
                    body = dict(message=row["question"], client_request_id=row["client_request_id"])
                    if key in conversations:
                        body["conversation_id"] = conversations[key]
                    async with AsyncExitStack() as hooks:
                        if "collectors" in item:
                            for plugin in select(item, collectors):
                                if plugin.live:
                                    await hooks.enter_async_context(plugin.live(row))
                        await api.stream_chat(client, row, body, True, capture_memory=True)
                        while not api.snapshot(conn, row):
                            await asyncio.sleep(.5)
                        if "delivered_answer" in row:
                            row["answer"] = row.pop("delivered_answer")
                        row["wall_ms"] = round(1000 * (time.monotonic() - start))
                    conversations[key] = str(row["conversation_id"])
                    if row["status"] == "done" and row.get("answer"):
                        completed.add(key)
            except (TimeoutError, httpx.HTTPError, ValueError) as exc:
                row.update(status="error", error_code=type(exc).__name__)
            row.setdefault("wall_ms", round(1000 * (time.monotonic() - start)))
            yield row

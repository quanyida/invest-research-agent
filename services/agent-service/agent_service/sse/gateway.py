"""Agent Service 的 SSE Gateway：按 run_id + after_seq 回放/追尾 session_events。

事件事实来源始终是 agent_db.session_events；这里只负责游标、终止判定和
keepalive，不缓存事件内容，也不影响 Worker 写入。

追尾等待优先用 PostgreSQL LISTEN 通知（见 ``listener.py``），通知丢失或
LISTEN 不可用时按 ``EVENT_POLL_FALLBACK_SECONDS`` 低频轮询兜底。
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import Request

from agent_service.core.config import get_settings
from agent_service.infrastructure.queue import run_queue
from agent_service.sse import listener as event_listener
from packages.contracts import format_sse

logger = logging.getLogger(__name__)

def _resolve_cursor(after: int, request: Request) -> int:
    cursor = max(0, int(after))
    last_event_id = request.headers.get("last-event-id")
    if last_event_id:
        try:
            cursor = max(cursor, int(last_event_id))
        except ValueError:
            pass
    return cursor

async def _tail_run(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    cursor: int,
) -> AsyncIterator[str]:
    settings = get_settings()
    notifier = event_listener.ensure_listener()
    fallback_seconds = float(getattr(settings, "event_poll_fallback_seconds", 1.0))
    deadline = time.monotonic() + settings.event_tail_timeout_seconds
    last_keepalive = time.monotonic()
    terminal = {"done", "error"}
    while True:
        events = await asyncio.to_thread(
            run_queue.read_events_by_run, tenant_id, user_id, run_id, cursor
        )
        if events:
            for item in events:
                cursor = item["id"]
                yield format_sse(item["event"], item["data"], cursor)
                if item["event"] in terminal:
                    return
            continue

        state = await asyncio.to_thread(
            run_queue.run_state, tenant_id, user_id, run_id
        )
        if state is None:
            return
        if state in {"done", "failed", "cancelled"}:
            # run 的状态落库和事件落库不在同一个事务里：状态可能先可见，
            # 此刻库中最后几条（usage / memory_context / 真正的 done）还没提交。
            # 原先这里读完一遍就发一个合成的 done 返回，客户端会永久丢掉这几条
            # ——表现是直播流里 done 前少事件、done 不带 answer，而事后回放完整。
            # 给一个短暂的补读窗口：有新事件就继续读，读空了才退到合成 done。
            for _ in range(10):
                events = await asyncio.to_thread(
                    run_queue.read_events_by_run, tenant_id, user_id, run_id, cursor
                )
                if events:
                    for item in events:
                        cursor = item["id"]
                        yield format_sse(item["event"], item["data"], cursor)
                        if item["event"] in terminal:
                            return
                    continue
                await asyncio.sleep(0.1)
            data = {"status": state, "run_id": str(run_id), "run_finalized": True}
            if state == "done":
                result = await asyncio.to_thread(run_queue.load_result, tenant_id, user_id, run_id)
                if result and result.get("answer"):
                    data["answer"] = result["answer"]
            yield format_sse("done", data)
            return

        now = time.monotonic()
        if now >= deadline:
            logger.info("run tail timeout for %s at cursor %s", run_id, cursor)
            return
        if now - last_keepalive >= 10:
            last_keepalive = now
            yield ": keepalive\n\n"
        if notifier is not None:
            # 被通知唤醒后立即回表；超时说明通知缺口，下一轮照常读取。
            await notifier.wait(run_id, fallback_seconds)
        else:
            await asyncio.sleep(settings.event_poll_seconds)

async def _replay_run(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run: dict[str, Any],
    cursor: int,
) -> AsyncIterator[str]:
    run_id = run["id"]
    run_type = str(run["run_type"] or "research")
    yield format_sse(
        "meta",
        {
            "run_id": str(run_id),
            "run_type": run_type,
            "request_id": str(run.get("request_id") or ""),
            "message_id": str(run["message_id"]),
            "conversation_id": str(run["conversation_id"]),
        },
    )

    # 历史 chat run 的首帧恢复：只给最后一条 snapshot，避免重绘几百条 delta。
    # 新写入的 chat run 只落 delta，last_snapshot 返回 None，游标保持 0。
    if run_type == "chat" and cursor == 0:
        snap = await asyncio.to_thread(
            run_queue.last_snapshot, tenant_id, user_id, run_id
        )
        if snap is not None:
            cursor = int(snap["id"]) - 1

    async for chunk in _tail_run(tenant_id, user_id, run_id, cursor):
        yield chunk
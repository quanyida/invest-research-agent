# -*- coding: utf-8 -*-
"""数据库访问层：只保留连接池与健康统计。

V2 的 L1/L2/L3 表层（``mem_turns`` / ``memories`` / ``memory_pages`` /
``memory_page_events`` / ``pending_jobs`` / ``dream_state``）已删除，
读写全部走 ``memsvc.v3``。这里只剩三件事：

1. 固定大小的异步连接池（v3 repository 用 ``store._pool`` 借连接）
2. ``ping`` 给健康检查用
3. ``stats`` 统计 V3 六张表的行数与积压
"""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from typing import Any, Sequence

import psycopg

logger = logging.getLogger(__name__)

# 代码类锚点：2–10 位的字母数字组合，统一大写（nvda -> NVDA）
_TICKER_RE = re.compile(r"^[0-9A-Za-z.\-]{2,10}$")


class _ConnectionPool:
    """固定大小异步连接池：只解决"一条连接不能并发使用"这一个问题。"""

    def __init__(self, dsn: str, size: int, ef_search: int) -> None:
        self._dsn = dsn
        self._size = max(1, int(size))
        self._ef = int(ef_search)
        self._queue: asyncio.Queue[psycopg.AsyncConnection] = asyncio.Queue()
        self._all: list[psycopg.AsyncConnection] = []
        self._init_lock: asyncio.Lock | None = None
        self._ready = False

    async def _new_conn(self) -> psycopg.AsyncConnection:
        conn = await psycopg.AsyncConnection.connect(self._dsn, autocommit=True)
        async with conn.cursor() as cur:
            # 会话级参数，池里每条连接都要设
            await cur.execute(f"SET hnsw.ef_search = {self._ef}")
        return conn

    def _get_init_lock(self) -> asyncio.Lock:
        if self._init_lock is None:
            self._init_lock = asyncio.Lock()
        return self._init_lock

    async def start(self) -> None:
        if self._ready:
            return
        async with self._get_init_lock():
            if self._ready:
                return
            for _ in range(self._size):
                conn = await self._new_conn()
                self._all.append(conn)
                self._queue.put_nowait(conn)
            self._ready = True
        logger.info("记忆库连接池就绪：%d 条连接", self._size)

    @asynccontextmanager
    async def acquire(self):
        await self.start()
        conn = await self._queue.get()
        rebuilt = False
        try:
            if conn.closed:
                conn = await self._new_conn()
                self._all.append(conn)
                rebuilt = True
            yield conn
        finally:
            self._queue.put_nowait(conn)
        if rebuilt:
            logger.warning("连接已断开，已重建一条")

    async def close(self) -> None:
        while not self._queue.empty():
            self._queue.get_nowait()
        for conn in self._all:
            if not conn.closed:
                await conn.close()
        self._all.clear()
        self._ready = False


def to_pg_vector(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(x):.7g}" for x in vec) + "]"


def normalize_topic(value: Any) -> str:
    """把 ticker / entity / theme 收成一个锚点字符串；代码类统一大写。"""
    text = str(value or "").strip()
    if not text:
        return ""
    return text.upper() if _TICKER_RE.match(text) else text


class MemoryStore:
    """连接池持有者。V2 查询方法已随表删除一并移除。"""

    def __init__(
        self,
        dsn: str,
        *,
        hnsw_ef_search: int = 100,
        pool_size: int = 5,
    ) -> None:
        self._pool = _ConnectionPool(dsn, pool_size, hnsw_ef_search)

    async def start(self) -> None:
        await self._pool.start()

    async def aclose(self) -> None:
        await self._pool.close()

    async def ping(self) -> bool:
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT 1")
                row = await cur.fetchone()
        return bool(row and row[0] == 1)

    async def stats(self) -> dict[str, Any]:
        """V3 六张表的行数，以及两个"有没有在转"的指标。

        `jobs_pending` / `jobs_dead` 不为 0 说明抽取或 Dreaming 卡住了。
        """
        counts: dict[str, Any] = {}
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                for table, alias in (
                    ("transcript_refs", "transcript_refs"),
                    ("memory_items_v3", "memory_items"),
                    ("memory_events_v3", "memory_events"),
                    ("knowledge_nodes_v3", "knowledge_nodes"),
                    ("knowledge_documents_v3", "knowledge_documents"),
                    ("memory_jobs_v3", "memory_jobs"),
                ):
                    await cur.execute(f"SELECT count(*) FROM {table}")
                    row = await cur.fetchone()
                    counts[alias] = int(row[0]) if row else 0
                await cur.execute(
                    "SELECT count(*) FROM memory_items_v3 WHERE status = 'active'"
                )
                row = await cur.fetchone()
                counts["memory_items_active"] = int(row[0]) if row else 0
                await cur.execute(
                    "SELECT status, count(*) FROM memory_jobs_v3"
                    " WHERE status IN ('pending', 'running', 'dead') GROUP BY status"
                )
                rows = await cur.fetchall()
                by_status = {str(r[0]): int(r[1]) for r in rows}
        counts["jobs_pending"] = by_status.get("pending", 0) + by_status.get("running", 0)
        counts["jobs_dead"] = by_status.get("dead", 0)
        return counts

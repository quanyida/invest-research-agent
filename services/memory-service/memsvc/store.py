# -*- coding: utf-8 -*-
"""数据库访问层。

只维护一条异步连接（开发期够用），用 asyncio.Lock 串行化，
避免 psycopg 单连接被并发协程踩坏。
embedding 的网络调用放在锁外，锁内只做数据库往返。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Sequence

import psycopg
from psycopg.rows import dict_row

logger = logging.getLogger(__name__)

_INSERT_SQL = """
INSERT INTO memories
    (user_id, agent_id, session_id, kind, content, embedding, metadata, importance)
VALUES
    (%(user_id)s, %(agent_id)s, %(session_id)s, %(kind)s, %(content)s,
     %(vec)s::vector, %(metadata)s::jsonb, %(importance)s)
RETURNING id, created_at
"""

_DEDUPE_SQL = """
SELECT id, 1 - (embedding <=> %(vec)s::vector) AS score
FROM memories
WHERE user_id = %(user_id)s
  AND kind = %(kind)s
  AND valid_until IS NULL
ORDER BY embedding <=> %(vec)s::vector
LIMIT 1
"""

_SEARCH_SQL = """
SELECT id, content, kind, agent_id, session_id, metadata, importance, created_at,
       1 - (embedding <=> %(vec)s::vector) AS score
FROM memories
WHERE user_id = %(user_id)s
  AND valid_until IS NULL
  AND (%(kinds)s::text[] IS NULL OR kind = ANY(%(kinds)s::text[]))
ORDER BY embedding <=> %(vec)s::vector
LIMIT %(top_k)s
"""

_SUPERSEDE_SQL = """
UPDATE memories
SET valid_until = now(), updated_at = now(), superseded_by = %(new_id)s
WHERE id = %(old_id)s AND user_id = %(user_id)s AND valid_until IS NULL
RETURNING id
"""

_DELETE_SQL = """
UPDATE memories
SET valid_until = now(), updated_at = now()
WHERE id = %(id)s AND user_id = %(user_id)s AND valid_until IS NULL
RETURNING id
"""


def to_pg_vector(vec: Sequence[float]) -> str:
    """把浮点序列转成 pgvector 的文本字面量。"""
    return "[" + ",".join(f"{float(x):.7g}" for x in vec) + "]"


class MemoryStore:
    def __init__(self, dsn: str, *, hnsw_ef_search: int = 100) -> None:
        self._dsn = dsn
        self._ef = int(hnsw_ef_search)
        self._conn: psycopg.AsyncConnection | None = None
        self._lock = asyncio.Lock()

    # ---------------- 连接管理 ----------------

    async def _ensure_conn(self) -> psycopg.AsyncConnection:
        if self._conn is not None and not self._conn.closed:
            return self._conn
        conn = await psycopg.AsyncConnection.connect(self._dsn, autocommit=True)
        async with conn.cursor() as cur:
            await cur.execute(f"SET hnsw.ef_search = {self._ef}")
        self._conn = conn
        logger.info("已连接记忆库")
        return conn

    async def aclose(self) -> None:
        if self._conn is not None and not self._conn.closed:
            await self._conn.close()
        self._conn = None

    async def ping(self) -> bool:
        async with self._lock:
            conn = await self._ensure_conn()
            async with conn.cursor() as cur:
                await cur.execute("SELECT 1")
                row = await cur.fetchone()
        return bool(row and row[0] == 1)

    # ---------------- 写入 ----------------

    async def add(
        self,
        *,
        user_id: str,
        content: str,
        embedding: list[float],
        kind: str = "episode",
        agent_id: str | None = None,
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        importance: float = 0.5,
        dedupe_threshold: float | None = 0.95,
    ) -> dict[str, Any]:
        """写一条记忆。命中近重复则直接返回已有记录，不重复插入。"""
        vec = to_pg_vector(embedding)

        async with self._lock:
            conn = await self._ensure_conn()

            if dedupe_threshold is not None:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _DEDUPE_SQL,
                        {"vec": vec, "user_id": user_id, "kind": kind},
                    )
                    hit = await cur.fetchone()
                if hit and float(hit["score"]) >= dedupe_threshold:
                    return {
                        "id": str(hit["id"]),
                        "deduped": True,
                        "score": float(hit["score"]),
                    }

            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    _INSERT_SQL,
                    {
                        "user_id": user_id,
                        "agent_id": agent_id,
                        "session_id": session_id,
                        "kind": kind,
                        "content": content,
                        "vec": vec,
                        "metadata": json.dumps(metadata or {}, ensure_ascii=False),
                        "importance": float(importance),
                    },
                )
                row = await cur.fetchone()

        return {
            "id": str(row["id"]),
            "deduped": False,
            "score": None,
            "created_at": row["created_at"],
        }

    async def add_many(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """批量写入。调用方负责先算好 embedding。"""
        results = []
        for item in items:
            results.append(await self.add(**item))
        return results

    # ---------------- 检索 ----------------

    async def search(
        self,
        *,
        user_id: str,
        embedding: list[float],
        top_k: int = 5,
        kinds: list[str] | None = None,
        min_score: float | None = None,
    ) -> list[dict[str, Any]]:
        vec = to_pg_vector(embedding)

        async with self._lock:
            conn = await self._ensure_conn()
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    _SEARCH_SQL,
                    {
                        "vec": vec,
                        "user_id": user_id,
                        "kinds": kinds,
                        "top_k": int(top_k),
                    },
                )
                rows = await cur.fetchall()

        out = []
        for row in rows:
            score = float(row["score"])
            if min_score is not None and score < min_score:
                continue
            row = dict(row)
            row["id"] = str(row["id"])
            row["score"] = score
            out.append(row)
        return out

    # ---------------- 失效 ----------------

    async def supersede(
        self, *, old_id: str, new_id: str, user_id: str,
    ) -> bool:
        async with self._lock:
            conn = await self._ensure_conn()
            async with conn.cursor() as cur:
                await cur.execute(
                    _SUPERSEDE_SQL,
                    {"old_id": old_id, "new_id": new_id, "user_id": user_id},
                )
                row = await cur.fetchone()
        return row is not None

    async def delete(self, *, memory_id: str, user_id: str) -> bool:
        async with self._lock:
            conn = await self._ensure_conn()
            async with conn.cursor() as cur:
                await cur.execute(
                    _DELETE_SQL, {"id": memory_id, "user_id": user_id},
                )
                row = await cur.fetchone()
        return row is not None

# -*- coding: utf-8 -*-
"""数据库访问层（v2）。

四层里 L1/L2/L3 落表，L4 由 ``user_context`` 现拼：
  L1 mem_turns   轮次索引，原文在 api_db，命中后靠 request_id 回读
  L2 memories    notes，一条一个原子事实
  L3 memory_pages 主题页，dreaming 维护的当前状态
  L4 ——        不落表，按字数预算从 L2、L3 拼出注入文本

写：一个事务里做完「查重 → 查同主题旧条 → 插入 → 标记失效」。
读：向量序为主，关键词命中只在向量候选不足时补位，不参与排序竞争
    （等权融合在 LongMemEval 上实测把 recall@1 从 0.48 打到 0.16）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Mapping, Sequence

import psycopg
from psycopg.rows import dict_row

from .text import keyword_terms, like_patterns

logger = logging.getLogger(__name__)

_TICKER_RE = re.compile(r"^[0-9A-Za-z.\-]{2,10}$")

# 截断策略：只影响检索，不影响回读原文
_USER_TEXT_MAX = 4000
_ASSIST_TEXT_MAX = 1200
_ASSIST_EMBED_MAX = 600

_INSERT_MEMORY = """
INSERT INTO memories
    (user_id, tenant_id, conversation_id, kind, topic, dimension, stance, content,
     reason, source, event_time, valid_from, source_request, embedding)
VALUES
    (%(user_id)s, %(tenant_id)s, %(conversation_id)s, %(kind)s, %(topic)s,
     %(dimension)s, %(stance)s, %(content)s, %(reason)s, %(source)s,
     %(event_time)s, coalesce(%(valid_from)s::timestamptz, now()),
     %(source_request)s::uuid, %(vec)s::vector)
RETURNING id, created_at
"""

_NEAREST_SQL = """
SELECT id, kind, 1 - (embedding <=> %(vec)s::vector) AS score
FROM memories
WHERE user_id = %(user_id)s AND valid_until IS NULL
ORDER BY embedding <=> %(vec)s::vector
LIMIT 1
"""

_SAME_TOPIC_SQL = """
SELECT id, content, source
FROM memories
WHERE user_id = %(user_id)s
  AND kind = %(kind)s
  AND topic = %(topic)s
  AND dimension = %(dimension)s
  AND valid_until IS NULL
ORDER BY created_at DESC
LIMIT 20
"""

_SUPERSEDE_SQL = """
UPDATE memories
SET valid_until = now(), updated_at = now(), superseded_by = %(new_id)s
WHERE id = %(old_id)s AND user_id = %(user_id)s AND valid_until IS NULL
RETURNING id
"""

_RETIRE_SQL = """
UPDATE memories
SET valid_until = now(), updated_at = now()
WHERE id = %(id)s AND user_id = %(user_id)s AND valid_until IS NULL
RETURNING id
"""

_MEM_FILTERS = """
  AND (%(tenant_id)s::text IS NULL OR tenant_id IS NULL OR tenant_id = %(tenant_id)s)
  AND (%(kinds)s::text[] IS NULL OR kind = ANY(%(kinds)s::text[]))
  AND (%(sources)s::text[] IS NULL OR source = ANY(%(sources)s::text[]))
  AND (%(topic)s::text IS NULL OR upper(topic) = %(topic)s)
  AND (%(time_from)s::timestamptz IS NULL OR coalesce(event_time, created_at) >= %(time_from)s::timestamptz)
  AND (%(time_to)s::timestamptz IS NULL OR coalesce(event_time, created_at) <= %(time_to)s::timestamptz)
"""

_MEM_COLS = (
    "id, content, kind, topic, dimension, stance, source, source_request,"
    " conversation_id, created_at, valid_from, event_time"
)

_MEM_VECTOR_SQL = f"""
SELECT {_MEM_COLS}, embedding <=> %(vec)s::vector AS distance
FROM memories
WHERE user_id = %(user_id)s AND valid_until IS NULL
{_MEM_FILTERS}
ORDER BY embedding <=> %(vec)s::vector
LIMIT %(limit)s
"""

_MEM_KEYWORD_TPL = f"""
SELECT {_MEM_COLS}, ({{hits}}) AS kw_hits
FROM memories
WHERE user_id = %(user_id)s AND valid_until IS NULL
  AND content ILIKE ANY(%(patterns)s::text[])
{_MEM_FILTERS}
ORDER BY kw_hits DESC, created_at DESC
LIMIT %(limit)s
"""

_TURN_COLS = (
    "request_id, conversation_id, turn, user_text, assistant_text, message_ids, created_at"
)

_TURN_FILTERS = """
  AND (%(tenant_id)s::text IS NULL OR tenant_id IS NULL OR tenant_id = %(tenant_id)s)
  AND (%(conversation_id)s::text IS NULL OR conversation_id = %(conversation_id)s)
  AND (%(time_from)s::timestamptz IS NULL OR created_at >= %(time_from)s::timestamptz)
  AND (%(time_to)s::timestamptz IS NULL OR created_at <= %(time_to)s::timestamptz)
"""

_TURN_VECTOR_SQL = f"""
SELECT {_TURN_COLS}, embedding <=> %(vec)s::vector AS distance
FROM mem_turns
WHERE user_id = %(user_id)s AND embedding IS NOT NULL
{_TURN_FILTERS}
ORDER BY embedding <=> %(vec)s::vector
LIMIT %(limit)s
"""

_TURN_KEYWORD_TPL = f"""
SELECT {_TURN_COLS}, ({{hits}}) AS kw_hits
FROM mem_turns
WHERE user_id = %(user_id)s
  AND (user_text ILIKE ANY(%(patterns)s::text[])
       OR assistant_text ILIKE ANY(%(patterns)s::text[]))
{_TURN_FILTERS}
ORDER BY kw_hits DESC, created_at DESC
LIMIT %(limit)s
"""

_UPSERT_TURN_SQL = """
INSERT INTO mem_turns
    (request_id, tenant_id, user_id, conversation_id, turn, user_text,
     assistant_text, message_ids, embedding)
VALUES
    (%(request_id)s::uuid, %(tenant_id)s, %(user_id)s, %(conversation_id)s,
     %(turn)s, %(user_text)s, %(assistant_text)s,
     %(message_ids)s::uuid[], %(vec)s::vector)
ON CONFLICT (request_id) DO UPDATE SET
    user_text      = EXCLUDED.user_text,
    assistant_text = EXCLUDED.assistant_text,
    message_ids    = EXCLUDED.message_ids,
    embedding      = EXCLUDED.embedding,
    turn           = EXCLUDED.turn
RETURNING request_id, created_at, (xmax = 0) AS inserted
"""

_UPSERT_PAGE_SQL = """
INSERT INTO memory_pages
    (user_id, page_key, page_type, title, body, meta, memory_count, last_dreamed_at)
VALUES
    (%(user_id)s, %(page_key)s, %(page_type)s, %(title)s, %(body)s,
     %(meta)s::jsonb, %(memory_count)s, now())
ON CONFLICT ON CONSTRAINT uq_memory_page DO UPDATE SET
    page_type       = EXCLUDED.page_type,
    title           = EXCLUDED.title,
    body            = EXCLUDED.body,
    meta            = EXCLUDED.meta,
    memory_count    = EXCLUDED.memory_count,
    version         = memory_pages.version + 1,
    last_dreamed_at = now(),
    updated_at      = now()
RETURNING id, version
"""

_OVERVIEW_COUNTS_SQL = """
SELECT count(*) AS turn_count, max(created_at) AS last_turn_at
FROM mem_turns
WHERE user_id = %(user_id)s AND conversation_id = %(conversation_id)s
  AND tenant_id IS NOT DISTINCT FROM %(tenant_id)s::text
"""

_OVERVIEW_LAST_TURN_SQL = """
SELECT user_text, created_at FROM mem_turns
WHERE user_id = %(user_id)s AND conversation_id = %(conversation_id)s
  AND tenant_id IS NOT DISTINCT FROM %(tenant_id)s::text
ORDER BY created_at DESC
LIMIT 1
"""

_OVERVIEW_TOPICS_SQL = """
SELECT DISTINCT topic FROM memories
WHERE user_id = %(user_id)s AND conversation_id = %(conversation_id)s
  AND tenant_id IS NOT DISTINCT FROM %(tenant_id)s::text
  AND valid_until IS NULL AND topic <> ''
LIMIT 40
"""

_OVERVIEW_CONCLUSION_SQL = """
SELECT content, created_at FROM memories
WHERE user_id = %(user_id)s AND conversation_id = %(conversation_id)s
  AND tenant_id IS NOT DISTINCT FROM %(tenant_id)s::text
  AND valid_until IS NULL AND kind IN ('episode', 'viewpoint')
ORDER BY created_at DESC
LIMIT 1
"""

_CONTEXT_PROFILE_SQL = """
SELECT content FROM memories
WHERE user_id = %(user_id)s AND kind = 'profile' AND valid_until IS NULL
ORDER BY created_at DESC
LIMIT 8
"""

_CONTEXT_PAGES_SQL = """
SELECT page_key, title, body FROM memory_pages
WHERE user_id = %(user_id)s
ORDER BY updated_at DESC
LIMIT 6
"""

_CONTEXT_RECENT_SQL = """
SELECT content, kind, created_at FROM memories
WHERE user_id = %(user_id)s AND valid_until IS NULL
  AND kind IN ('episode', 'viewpoint')
ORDER BY created_at DESC
LIMIT 3
"""

_DUE_USERS_SQL = """
SELECT m.user_id,
       count(*)          AS new_notes,
       max(m.created_at) AS last_note_at,
       (SELECT max(t.created_at) FROM mem_turns t WHERE t.user_id = m.user_id) AS last_turn_at,
       ds.last_dream_at
FROM memories m
LEFT JOIN dream_state ds ON ds.user_id = m.user_id
WHERE m.created_at > coalesce(ds.last_dream_at, '1970-01-01'::timestamptz)
GROUP BY m.user_id, ds.last_dream_at
HAVING count(*) >= %(min_new)s
"""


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


def _clip(text: Any, limit: int) -> str:
    value = str(text or "")
    return value if len(value) <= limit else value[:limit]


def _trim_row(row: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(row)
    if "user_text" in out:
        out["user_text"] = _clip(out["user_text"], 600)
    if "assistant_text" in out:
        out["assistant_text"] = _clip(out["assistant_text"], 300)
    return out


def _merge(
    vector_rows: list[dict[str, Any]],
    keyword_rows: list[dict[str, Any]],
    *,
    top_k: int,
    min_score: float | None,
    key: str = "id",
) -> list[dict[str, Any]]:
    """向量序为主，关键词只补位。

    ``key`` 是行主键字段名（memories 用 id，mem_turns 用 request_id）。
    """
    limit = max(1, int(top_k))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    for row in vector_rows:
        distance = row.get("distance")
        score = None if distance is None else round(1.0 - float(distance), 4)
        if min_score is not None and score is not None and score < float(min_score):
            continue
        item = dict(row)
        item.pop("distance", None)
        item["score"] = score
        item["matched_keyword"] = False
        out.append(item)
        seen.add(str(row[key]))
        if len(out) >= limit:
            return out

    for row in keyword_rows:
        ident = str(row[key])
        if ident in seen:
            continue
        item = dict(row)
        item.pop("kw_hits", None)
        item["score"] = None
        item["matched_keyword"] = True
        out.append(item)
        seen.add(ident)
        if len(out) >= limit:
            break
    return out


class MemoryStore:
    def __init__(
        self,
        dsn: str,
        *,
        hnsw_ef_search: int = 100,
        pool_size: int = 5,
    ) -> None:
        self._pool = _ConnectionPool(dsn, pool_size, hnsw_ef_search)

    # ---------------- 连接 ----------------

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

    async def stats(self) -> dict[str, int]:
        """六张表各自行数，外加两个"有没有在转"的指标。

        `vec_missing` 比行数更有用：它不为 0 说明 worker 停了或队列堵了。
        """
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                out: dict[str, int] = {}
                for table in (
                    "mem_turns",
                    "memories",
                    "memory_pages",
                    "memory_page_events",
                    "pending_jobs",
                    "dream_state",
                ):
                    await cur.execute(f"SELECT count(*) FROM {table}")
                    row = await cur.fetchone()
                    out[table] = int(row[0]) if row else 0
                await cur.execute(
                    "SELECT count(*) FROM mem_turns WHERE embedding IS NULL"
                )
                row = await cur.fetchone()
                out["turns_without_vec"] = int(row[0]) if row else 0
                await cur.execute(
                    "SELECT count(*) FROM pending_jobs WHERE status = 'failed'"
                )
                row = await cur.fetchone()
                out["jobs_failed"] = int(row[0]) if row else 0
        return out

    # ---------------- L1 写入 ----------------

    async def upsert_turn(
        self,
        *,
        request_id: str,
        user_id: str,
        conversation_id: str,
        user_text: str,
        assistant_text: str = "",
        turn: int = 0,
        tenant_id: str | None = None,
        message_ids: Sequence[str] | None = None,
        embedding: list[float] | None = None,
    ) -> dict[str, Any]:
        """一轮一行。同一 request 重复触发时覆盖，不叠加。"""
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    _UPSERT_TURN_SQL,
                    {
                        "request_id": request_id,
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "conversation_id": conversation_id,
                        "turn": int(turn or 0),
                        "user_text": _clip(user_text, _USER_TEXT_MAX),
                        "assistant_text": _clip(assistant_text, _ASSIST_TEXT_MAX),
                        "message_ids": list(message_ids or []),
                        "vec": to_pg_vector(embedding) if embedding else None,
                    },
                )
                row = await cur.fetchone()
        return {
            "request_id": str(row["request_id"]),
            "created_at": row["created_at"],
            "inserted": bool(row["inserted"]),
        }

    async def search_turns(
        self,
        *,
        user_id: str,
        embedding: list[float] | None = None,
        query: str = "",
        top_k: int = 5,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
        time_from: datetime | str | None = None,
        time_to: datetime | str | None = None,
        min_score: float | None = None,
        over_fetch: int = 3,
    ) -> list[dict[str, Any]]:
        limit = max(int(top_k) * max(1, int(over_fetch)), int(top_k))
        params = {
            "user_id": user_id,
            "conversation_id": conversation_id,
            "tenant_id": tenant_id,
            "time_from": time_from,
            "time_to": time_to,
            "limit": limit,
        }
        terms = keyword_terms(query) if query else []

        async with self._pool.acquire() as conn:
            vector_rows: list[dict[str, Any]] = []
            if embedding is not None:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _TURN_VECTOR_SQL, {**params, "vec": to_pg_vector(embedding)}
                    )
                    vector_rows = [dict(r) for r in await cur.fetchall()]

            keyword_rows: list[dict[str, Any]] = []
            if terms:
                patterns = like_patterns(terms)
                hit_params = {f"p{i}": p for i, p in enumerate(patterns)}
                hits = " + ".join(
                    f"((user_text ILIKE %(p{i})s)::int + (assistant_text ILIKE %(p{i})s)::int)"
                    for i in range(len(patterns))
                )
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _TURN_KEYWORD_TPL.format(hits=hits),
                        {**params, "patterns": patterns, **hit_params},
                    )
                    keyword_rows = [dict(r) for r in await cur.fetchall()]

        rows = _merge(
            vector_rows, keyword_rows,
            top_k=int(top_k), min_score=min_score, key="request_id",
        )
        for row in rows:
            row["request_id"] = str(row["request_id"])
            row["message_ids"] = [str(m) for m in (row.get("message_ids") or [])]
        return [_trim_row(r) for r in rows]

    async def get_turn(self, *, request_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT request_id, user_id, conversation_id, turn, user_text,
                           assistant_text, created_at
                    FROM mem_turns WHERE request_id = %(request_id)s::uuid
                    """,
                    {"request_id": request_id},
                )
                row = await cur.fetchone()
        return dict(row) if row else None

    async def set_turn_embedding(
        self, *, request_id: str, embedding: list[float],
    ) -> bool:
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "UPDATE mem_turns SET embedding = %(vec)s::vector"
                    " WHERE request_id = %(request_id)s::uuid RETURNING request_id",
                    {"request_id": request_id, "vec": to_pg_vector(embedding)},
                )
                return await cur.fetchone() is not None

    async def recent_turns(
        self,
        *,
        user_id: str,
        conversation_id: str | None = None,
        since: datetime | str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """按时间取，供 dreaming 对照原文；返回完整截断副本。"""
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT request_id, conversation_id, turn, user_text,
                           assistant_text, created_at
                    FROM mem_turns
                    WHERE user_id = %(user_id)s
                      AND (%(conversation_id)s::text IS NULL
                           OR conversation_id = %(conversation_id)s)
                      AND (%(since)s::timestamptz IS NULL OR created_at > %(since)s)
                    ORDER BY created_at DESC
                    LIMIT %(limit)s
                    """,
                    {
                        "user_id": user_id,
                        "conversation_id": conversation_id,
                        "since": since,
                        "limit": max(1, int(limit)),
                    },
                )
                rows = [dict(r) for r in await cur.fetchall()]
        for row in rows:
            row["request_id"] = str(row["request_id"])
        return list(reversed(rows))

    # ---------------- L2 写入 ----------------

    async def add_memory(
        self,
        *,
        user_id: str,
        content: str,
        embedding: list[float],
        kind: str = "episode",
        tenant_id: str | None = None,
        conversation_id: str | None = None,
        topic: str | None = None,
        dimension: str | None = None,
        stance: str | None = None,
        reason: str | None = None,
        source: str = "user_explicit",
        event_time: datetime | str | None = None,
        source_request: str | None = None,
        valid_from: datetime | str | None = None,
        dedupe_threshold: float | None = 0.95,
    ) -> dict[str, Any]:
        """写一条 notes。判定顺序：重复 → 不写；同主题同维度已有 → 取代旧的。"""
        topic_value = normalize_topic(topic)
        dimension_value = str(dimension or "").strip().lower()
        stance_value = str(stance or "").strip().lower()
        vec = to_pg_vector(embedding)

        async with self._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    near_score: float | None = None
                    if dedupe_threshold is not None:
                        # 去重看的是"这句话有没有记过"，不分局：同一句既被抽成 profile
                        # 又被抽成 fact 时，只该留一行。
                        await cur.execute(
                            _NEAREST_SQL,
                            {"vec": vec, "user_id": user_id},
                        )
                        near = await cur.fetchone()
                        if near:
                            near_score = float(near["score"])
                            if near_score >= float(dedupe_threshold):
                                return {
                                    "id": str(near["id"]),
                                    "action": "dedupe",
                                    "score": round(near_score, 4),
                                    "superseded": [],
                                }

                    existing: list[Mapping[str, Any]] = []
                    # 没有锚点就没有"同一件事"，只能追加
                    if topic_value:
                        await cur.execute(
                            _SAME_TOPIC_SQL,
                            {
                                "user_id": user_id,
                                "kind": kind,
                                "topic": topic_value,
                                "dimension": dimension_value,
                            },
                        )
                        existing = list(await cur.fetchall())

                    await cur.execute(
                        _INSERT_MEMORY,
                        {
                            "user_id": user_id,
                            "tenant_id": tenant_id,
                            "conversation_id": conversation_id,
                            "kind": kind,
                            "topic": topic_value,
                            "dimension": dimension_value,
                            "stance": stance_value,
                            "content": content,
                            "reason": str(reason or ""),
                            "source": source,
                            "event_time": event_time,
                            "valid_from": valid_from,
                            "source_request": source_request,
                            "vec": vec,
                        },
                    )
                    row = await cur.fetchone()
                    new_id = str(row["id"])

                    superseded: list[str] = []
                    for old in existing:
                        await cur.execute(
                            _SUPERSEDE_SQL,
                            {"old_id": str(old["id"]), "new_id": new_id, "user_id": user_id},
                        )
                        if await cur.fetchone():
                            superseded.append(str(old["id"]))

        return {
            "id": new_id,
            "action": "supersede" if superseded else "insert",
            "superseded": superseded,
            "created_at": row["created_at"],
            "near_score": None if near_score is None else round(near_score, 4),
        }

    async def supersede(self, *, old_id: str, new_id: str, user_id: str) -> bool:
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    _SUPERSEDE_SQL, {"old_id": old_id, "new_id": new_id, "user_id": user_id},
                )
                return await cur.fetchone() is not None

    async def retire(self, *, memory_id: str, user_id: str) -> bool:
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(_RETIRE_SQL, {"id": memory_id, "user_id": user_id})
                return await cur.fetchone() is not None

    async def rewrite_memory(self, *, memory_id: str, user_id: str, content: str, reason: str) -> bool:
        """dreaming 纠正一条记错的 notes：原地改写，不动生效时间。"""
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE memories SET content = %(content)s, reason = %(reason)s,
                        updated_at = now()
                    WHERE id = %(id)s::uuid AND user_id = %(user_id)s
                      AND valid_until IS NULL
                    RETURNING id
                    """,
                    {"id": memory_id, "user_id": user_id, "content": content, "reason": reason},
                )
                return await cur.fetchone() is not None

    # ---------------- L2 检索 ----------------

    async def search(
        self,
        *,
        user_id: str,
        embedding: list[float] | None = None,
        query: str = "",
        top_k: int = 5,
        kinds: list[str] | None = None,
        tenant_id: str | None = None,
        topic: str | None = None,
        sources: list[str] | None = None,
        time_from: datetime | str | None = None,
        time_to: datetime | str | None = None,
        min_score: float | None = None,
        over_fetch: int = 3,
    ) -> list[dict[str, Any]]:
        limit = max(int(top_k) * max(1, int(over_fetch)), int(top_k))
        params = {
            "user_id": user_id,
            "limit": limit,
            "kinds": list(kinds) if kinds else None,
            "tenant_id": tenant_id,
            "topic": normalize_topic(topic) or None,
            "sources": list(sources) if sources else None,
            "time_from": time_from,
            "time_to": time_to,
        }
        terms = keyword_terms(query) if query else []

        async with self._pool.acquire() as conn:
            vector_rows: list[dict[str, Any]] = []
            if embedding is not None:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _MEM_VECTOR_SQL, {**params, "vec": to_pg_vector(embedding)}
                    )
                    vector_rows = [dict(r) for r in await cur.fetchall()]

            keyword_rows: list[dict[str, Any]] = []
            if terms:
                patterns = like_patterns(terms)
                hit_params = {f"t{i}": p for i, p in enumerate(patterns)}
                hits = " + ".join(
                    f"(content ILIKE %(t{i})s)::int" for i in range(len(patterns))
                )
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _MEM_KEYWORD_TPL.format(hits=hits),
                        {**params, "patterns": patterns, **hit_params},
                    )
                    keyword_rows = [dict(r) for r in await cur.fetchall()]

        rows = _merge(vector_rows, keyword_rows, top_k=int(top_k), min_score=min_score)
        # 同一句话可能既被抽成 profile 又被 dreaming 修正成 fact：
        # 内容归一后重复的直接去掉靠后的，免得注入层看起来像复读。
        deduped: list[dict[str, Any]] = []
        seen_text: set[str] = set()
        for row in rows:
            fingerprint = re.sub(r"\s+", "", str(row.get("content") or ""))
            if fingerprint and fingerprint in seen_text:
                continue
            seen_text.add(fingerprint)
            deduped.append(row)
        for row in deduped:
            row["id"] = str(row["id"])
            if row.get("source_request"):
                row["source_request"] = str(row["source_request"])
        return deduped

    # ---------------- L3 页 ----------------

    async def upsert_page(
        self,
        *,
        user_id: str,
        page_key: str,
        title: str,
        body: str,
        page_type: str = "topic",
        meta: Mapping[str, Any] | None = None,
        memory_count: int = 0,
        delta: str = "",
        request_id: str | None = None,
        memory_id: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            "user_id": user_id,
            "page_key": page_key,
            "page_type": page_type,
            "title": title,
            "body": body,
            "meta": json.dumps(dict(meta or {}), ensure_ascii=False),
            "memory_count": int(memory_count),
        }
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(_UPSERT_PAGE_SQL, payload)
                    row = await cur.fetchone()
                    if delta:
                        await cur.execute(
                            """
                            INSERT INTO memory_page_events (page_id, request_id, memory_id, delta)
                            VALUES (%(page_id)s, %(request_id)s::uuid, %(memory_id)s::uuid,
                                    %(delta)s)
                            """,
                            {
                                "page_id": row["id"],
                                "request_id": request_id,
                                "memory_id": memory_id,
                                "delta": delta,
                            },
                        )
        return {"id": int(row["id"]), "version": int(row["version"]), "page_key": page_key}

    async def get_page(self, *, user_id: str, page_key: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT id, page_key, page_type, title, body, meta, memory_count,
                           version, last_dreamed_at, updated_at
                    FROM memory_pages
                    WHERE user_id = %(user_id)s AND page_key = %(page_key)s
                    """,
                    {"user_id": user_id, "page_key": page_key},
                )
                row = await cur.fetchone()
                if not row:
                    return None
                await cur.execute(
                    """
                    SELECT delta, created_at FROM memory_page_events
                    WHERE page_id = %(id)s ORDER BY created_at DESC LIMIT 6
                    """,
                    {"id": row["id"]},
                )
                events = [dict(r) for r in await cur.fetchall()]
        out = dict(row)
        out["id"] = int(out["id"])
        out["events"] = events
        return out

    async def list_pages(self, *, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT page_key, page_type, title, body, memory_count, updated_at
                    FROM memory_pages
                    WHERE user_id = %(user_id)s
                    ORDER BY updated_at DESC
                    LIMIT %(limit)s
                    """,
                    {"user_id": user_id, "limit": max(1, int(limit))},
                )
                return [dict(r) for r in await cur.fetchall()]

    # ---------------- 会话概览 ----------------

    async def conversation_overview(
        self, *, user_id: str, conversation_id: str, tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """集合事实，不做检索。标的来自 L2 的 topic，不再依赖块表。"""
        params = {"user_id": user_id, "conversation_id": conversation_id, "tenant_id": tenant_id}
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(_OVERVIEW_COUNTS_SQL, params)
                counts = dict(await cur.fetchone() or {})
                await cur.execute(_OVERVIEW_LAST_TURN_SQL, params)
                last_turn = dict(await cur.fetchone() or {})
                await cur.execute(_OVERVIEW_TOPICS_SQL, params)
                topics = [str(r["topic"]) for r in await cur.fetchall() if r.get("topic")]
                await cur.execute(_OVERVIEW_CONCLUSION_SQL, params)
                conclusion = dict(await cur.fetchone() or {})
                await cur.execute(
                    """
                    SELECT page_key, title FROM memory_pages
                    WHERE user_id = %(user_id)s
                    ORDER BY updated_at DESC LIMIT 10
                    """,
                    {"user_id": user_id},
                )
                pages = [dict(r) for r in await cur.fetchall()]

        tickers = [t for t in topics if _TICKER_RE.match(t)]
        themes = [t for t in topics if t not in tickers]
        return {
            "conversation_id": conversation_id,
            "turn_count": int(counts.get("turn_count") or 0),
            "last_turn_at": counts.get("last_turn_at"),
            "themes": sorted(set(themes)),
            "tickers": sorted(set(tickers)),
            "topics": sorted(set(themes + tickers)),
            "last_conclusion": _clip(conclusion.get("content"), 300),
            "pages": [{"page_key": p["page_key"], "title": p["title"]} for p in pages],
            "last_user_text": _clip(last_turn.get("user_text"), 120),
        }

    # ---------------- L4 注入层 ----------------

    async def user_context(
        self, *, user_id: str, budget: int = 840,
    ) -> dict[str, Any]:
        """拼注入文本。不调 LLM：同一份数据每次拼出同一段话，可缓存、可复现。

        预算分配：画像 320 / 页索引 360 / 最近结论 200，总计不超过 budget。
        页只给 key + 标题 + 一句摘要——细节留在 L3，模型需要时用工具读。
        """
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(_CONTEXT_PROFILE_SQL, {"user_id": user_id})
                profile = [str(r["content"]) for r in await cur.fetchall()]
                await cur.execute(_CONTEXT_PAGES_SQL, {"user_id": user_id})
                pages = [dict(r) for r in await cur.fetchall()]
                await cur.execute(_CONTEXT_RECENT_SQL, {"user_id": user_id})
                recent = [dict(r) for r in await cur.fetchall()]

        sections: dict[str, str] = {}

        if profile:
            head = "【用户画像】"
            body = "；".join(profile)
            sections["profile"] = _fit(head, body, 320)
        else:
            sections["profile"] = ""

        if pages:
            lines = []
            for page in pages:
                brief = _clip(str(page.get("body") or "").replace("\n", " "), 40)
                lines.append(f"- {page['title']}（{page['page_key']}）：{brief}")
            sections["pages"] = _fit("【在跟的主题】", "\n".join(lines), 360)
        else:
            sections["pages"] = ""

        if recent:
            lines = []
            for row in recent:
                label = "结论" if row["kind"] == "episode" else "观点"
                lines.append(f"- {label}：{_clip(row['content'], 60)}")
            sections["recent"] = _fit("【最近结论】", "\n".join(lines), 200)
        else:
            sections["recent"] = ""

        text = "\n".join(s for s in sections.values() if s)
        if len(text) > budget:
            text = text[:budget] + "…"
        return {
            "text": text,
            "chars": len(text),
            "counts": {
                "profile": len(profile),
                "pages": len(pages),
                "recent": len(recent),
            },
            "sections": sections,
        }

    # ---------------- 作业队列 ----------------

    async def enqueue_job(
        self,
        *,
        job_type: str,
        user_id: str | None,
        payload: Mapping[str, Any] | None = None,
        delay_seconds: int = 0,
    ) -> int | None:
        """入队。同一 request 的同类作业在途时静默跳过，返回 None。"""
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO pending_jobs (job_type, user_id, payload, next_run_at)
                    VALUES (%(job_type)s, %(user_id)s, %(payload)s::jsonb,
                            now() + make_interval(secs => %(delay)s))
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    {
                        "job_type": job_type,
                        "user_id": user_id,
                        "payload": json.dumps(dict(payload or {}), ensure_ascii=False),
                        "delay": int(delay_seconds),
                    },
                )
                row = await cur.fetchone()
        return int(row[0]) if row else None

    async def claim_jobs(self, *, limit: int = 5, job_type: str | None = None) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    UPDATE pending_jobs SET status = 'running', attempts = attempts + 1,
                        updated_at = now()
                    WHERE id IN (
                        SELECT id FROM pending_jobs
                        WHERE status = 'pending' AND next_run_at <= now()
                          AND (%(job_type)s::text IS NULL OR job_type = %(job_type)s)
                        ORDER BY next_run_at
                        FOR UPDATE SKIP LOCKED
                        LIMIT %(limit)s
                    )
                    RETURNING id, job_type, user_id, payload, attempts
                    """,
                    {"limit": max(1, int(limit)), "job_type": job_type},
                )
                return [dict(r) for r in await cur.fetchall()]

    async def finish_job(
        self, *, job_id: int, ok: bool, error: str | None = None, retry_seconds: int = 0,
    ) -> None:
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                if ok:
                    await cur.execute(
                        "UPDATE pending_jobs SET status = 'done', last_error = NULL,"
                        " updated_at = now() WHERE id = %(id)s",
                        {"id": job_id},
                    )
                    return
                attempts = None
                await cur.execute("SELECT attempts FROM pending_jobs WHERE id = %(id)s", {"id": job_id})
                row = await cur.fetchone()
                attempts = int(row[0]) if row else 0
                give_up = attempts >= 3
                await cur.execute(
                    """
                    UPDATE pending_jobs
                    SET status = %(status)s, last_error = %(error)s,
                        next_run_at = now() + make_interval(secs => %(retry)s),
                        updated_at = now()
                    WHERE id = %(id)s
                    """,
                    {
                        "id": job_id,
                        "status": "failed" if give_up else "pending",
                        "error": _clip(error, 400),
                        "retry": int(retry_seconds or 60),
                    },
                )

    async def requeue_orphans(self) -> int:
        """进程重启后，把上次没跑完的 running 作业放回队列。"""
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    UPDATE pending_jobs SET status = 'pending', next_run_at = now(),
                        updated_at = now()
                    WHERE status = 'running'
                    RETURNING id
                    """
                )
                return len(await cur.fetchall())

    # ---------------- dream 断点 ----------------

    async def get_dream_state(self, *, user_id: str) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    "SELECT * FROM dream_state WHERE user_id = %(user_id)s",
                    {"user_id": user_id},
                )
                row = await cur.fetchone()
        return dict(row) if row else {}

    async def set_dream_state(
        self,
        *,
        user_id: str,
        last_turn_at: datetime | str | None = None,
        last_memory_at: datetime | str | None = None,
        notes: str = "",
    ) -> None:
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO dream_state
                        (user_id, last_dream_at, last_turn_at, last_memory_at, runs, notes)
                    VALUES (%(user_id)s, now(), %(last_turn_at)s, %(last_memory_at)s, 1,
                            %(notes)s)
                    ON CONFLICT (user_id) DO UPDATE SET
                        last_dream_at  = now(),
                        last_turn_at   = coalesce(EXCLUDED.last_turn_at, dream_state.last_turn_at),
                        last_memory_at = coalesce(EXCLUDED.last_memory_at, dream_state.last_memory_at),
                        runs           = dream_state.runs + 1,
                        notes          = EXCLUDED.notes
                    """,
                    {
                        "user_id": user_id,
                        "last_turn_at": last_turn_at,
                        "last_memory_at": last_memory_at,
                        "notes": _clip(notes, 400),
                    },
                )

    async def due_users(self, *, min_new_notes: int = 5, idle_hours: int = 3) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(_DUE_USERS_SQL, {"min_new": int(min_new_notes)})
                rows = [dict(r) for r in await cur.fetchall()]
        return [r for r in rows if _idle(rows=r, idle_hours=idle_hours)]

    async def memories_since(
        self, *, user_id: str, since: datetime | str | None, limit: int = 200,
    ) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT id, kind, topic, dimension, stance, content, reason, source,
                           source_request, conversation_id, created_at
                    FROM memories
                    WHERE user_id = %(user_id)s
                      AND (%(since)s::timestamptz IS NULL OR created_at > %(since)s)
                    ORDER BY created_at
                    LIMIT %(limit)s
                    """,
                    {"user_id": user_id, "since": since, "limit": max(1, int(limit))},
                )
                rows = [dict(r) for r in await cur.fetchall()]
        for row in rows:
            row["id"] = str(row["id"])
            if row.get("source_request"):
                row["source_request"] = str(row["source_request"])
        return rows

    async def turns_for_requests(
        self, *, user_id: str, request_ids: Sequence[str],
    ) -> dict[str, dict[str, Any]]:
        """按 request_id 批量取轮次原文，供 dreaming 对照。"""
        if not request_ids:
            return {}
        async with self._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                    SELECT request_id, turn, user_text, assistant_text, created_at
                    FROM mem_turns
                    WHERE user_id = %(user_id)s
                      AND request_id = ANY(%(ids)s::uuid[])
                    """,
                    {"user_id": user_id, "ids": list(request_ids)},
                )
                rows = [dict(r) for r in await cur.fetchall()]
        return {str(r["request_id"]): r for r in rows}


def _fit(head: str, body: str, limit: int) -> str:
    """标题 + 正文不超过 limit 字，超了在正文处截断。"""
    room = max(0, int(limit) - len(head) - 1)
    if len(body) > room:
        body = body[: max(0, room - 1)] + "…"
    return f"{head}\n{body}" if body else ""


def _idle(*, rows: Mapping[str, Any], idle_hours: int) -> bool:
    """距该用户最后一条消息满 idle_hours 才算空窗。"""
    from datetime import datetime, timedelta, timezone

    last = rows.get("last_turn_at")
    if not last:
        return True
    if isinstance(last, str):
        try:
            last = datetime.fromisoformat(last)
        except ValueError:
            return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last) >= timedelta(hours=int(idle_hours))

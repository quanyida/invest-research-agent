# -*- coding: utf-8 -*-
"""数据库访问层。

写入走「候选 → 管理器判定 → 执行」，检索走「向量 + 关键词 → RRF 融合 → 加权排序」。

仍然只维护一条异步连接（用 asyncio.Lock 串行化）。换成连接池属于工程项，
不在这一轮改造范围内；embedding 的网络调用依旧放在锁外。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Mapping, Sequence

import psycopg
from psycopg.rows import dict_row

from .manager import DEFAULT_IMPORTANCE_FLOOR, Candidate, decide, normalize_candidate
from .ranking import cosine_from_distance, final_score, normalize, rrf_fuse
from .text import keyword_terms, like_patterns

logger = logging.getLogger(__name__)

_ENTITY_SQL = (
    "upper(coalesce(metadata->>'ticker', metadata->>'entity',"
    " metadata->>'theme', metadata->>'symbol', ''))"
)

_INSERT_SQL = f"""
INSERT INTO memories
    (tenant_id, user_id, agent_id, session_id, kind, dimension, source, content,
     embedding, metadata, importance, event_time, valid_from)
VALUES
    (%(tenant_id)s, %(user_id)s, %(agent_id)s, %(session_id)s, %(kind)s,
     %(dimension)s, %(source)s, %(content)s, %(vec)s::vector,
     %(metadata)s::jsonb, %(importance)s, %(event_time)s,
     coalesce(%(valid_from)s::timestamptz, now()))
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

_EXISTING_SQL = f"""
SELECT id, kind, dimension, source, metadata, importance, created_at
FROM memories
WHERE user_id = %(user_id)s
  AND kind = ANY(%(kinds)s::text[])
  AND valid_until IS NULL
  AND (%(entity)s::text IS NULL OR {_ENTITY_SQL} = %(entity)s)
ORDER BY created_at DESC
LIMIT 40
"""

_FILTERS_SQL = f"""
  AND (%(tenant_id)s::text IS NULL OR tenant_id = %(tenant_id)s)
  AND (%(kinds)s::text[] IS NULL OR kind = ANY(%(kinds)s::text[]))
  AND (%(source)s::text IS NULL OR source = %(source)s)
  AND (%(ticker)s::text IS NULL OR {_ENTITY_SQL} = %(ticker)s)
  AND (%(time_from)s::timestamptz IS NULL
       OR coalesce(event_time, created_at) >= %(time_from)s::timestamptz)
  AND (%(time_to)s::timestamptz IS NULL
       OR coalesce(event_time, created_at) <= %(time_to)s::timestamptz)
"""

_VECTOR_SQL = f"""
SELECT id, content, kind, dimension, source, agent_id, session_id, metadata,
       importance, created_at, valid_from, event_time,
       embedding <=> %(vec)s::vector AS distance
FROM memories
WHERE user_id = %(user_id)s
  AND valid_until IS NULL
{_FILTERS_SQL}
ORDER BY embedding <=> %(vec)s::vector
LIMIT %(limit)s
"""

_KEYWORD_SQL = f"""
SELECT id, content, kind, dimension, source, agent_id, session_id, metadata,
       importance, created_at, valid_from, event_time
FROM memories
WHERE user_id = %(user_id)s
  AND valid_until IS NULL
  AND content ILIKE ANY(%(patterns)s::text[])
{_FILTERS_SQL}
ORDER BY created_at DESC
LIMIT %(limit)s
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

_METADATA_FIELDS = (
    "ticker",
    "entity",
    "theme",
    "symbol",
    "dimension",
    "sentiment",
    "time_horizon",
    "period",
    "report_period",
    "quarter",
    "source_url",
    "published_at",
    "effective_at",
)


def to_pg_vector(vec: Sequence[float]) -> str:
    """把浮点序列转成 pgvector 的文本字面量。"""
    return "[" + ",".join(f"{float(x):.7g}" for x in vec) + "]"


def clean_metadata(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    """只保留约定字段，其余丢进 extra，避免脏键污染实体过滤。"""
    if not metadata:
        return {}
    out: dict[str, Any] = {}
    extra: dict[str, Any] = {}
    for key, value in metadata.items():
        if value in (None, "", []):
            continue
        if key in _METADATA_FIELDS:
            out[key] = value
        else:
            extra[key] = value
    if extra:
        out["extra"] = extra
    return out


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
        tenant_id: str | None = None,
        agent_id: str | None = None,
        session_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        importance: float = 0.5,
        source: str | None = None,
        dimension: str | None = None,
        event_time: datetime | str | None = None,
        valid_from: datetime | str | None = None,
        dedupe_threshold: float | None = 0.95,
        conflict_policy: str = "auto",
        importance_floor: float = DEFAULT_IMPORTANCE_FLOOR,
    ) -> dict[str, Any]:
        """写一条记忆。先判定（去重 / 覆盖 / 丢弃），再执行。"""
        meta = clean_metadata(metadata)
        payload: dict[str, Any] = {
            "kind": kind,
            "content": content,
            "importance": importance,
            "metadata": meta,
        }
        if source:
            payload["source"] = source
        if dimension:
            meta.setdefault("dimension", dimension)
        candidate = normalize_candidate(payload)
        if candidate is None:
            return {"id": None, "action": "drop", "reason": "candidate invalid"}

        vec = to_pg_vector(embedding)

        async with self._lock:
            conn = await self._ensure_conn()

            near_id: str | None = None
            near_score: float | None = None
            if dedupe_threshold is not None:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _DEDUPE_SQL,
                        {"vec": vec, "user_id": user_id, "kind": candidate.kind},
                    )
                    hit = await cur.fetchone()
                if hit:
                    near_id = str(hit["id"])
                    near_score = float(hit["score"])

            existing: list[Mapping[str, Any]] = []
            if conflict_policy != "append" and candidate.kind in {"viewpoint", "fact", "profile"}:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _EXISTING_SQL,
                        {
                            "user_id": user_id,
                            "kinds": [candidate.kind],
                            "entity": candidate.entity,
                        },
                    )
                    existing = list(await cur.fetchall())

            decision = decide(
                candidate,
                existing,
                near_duplicate_id=near_id,
                near_duplicate_score=near_score,
                importance_floor=importance_floor,
            )
            if conflict_policy == "append" and decision.action == "supersede":
                decision = type(decision)("insert", "调用方要求追加")

            if decision.action == "drop":
                return {"id": None, "action": "drop", "reason": decision.reason}
            if decision.action == "dedupe":
                return {
                    "id": decision.dedupe_id,
                    "action": "dedupe",
                    "reason": decision.reason,
                    "score": near_score,
                }

            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    _INSERT_SQL,
                    {
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "agent_id": agent_id,
                        "session_id": session_id,
                        "kind": candidate.kind,
                        "dimension": meta.get("dimension") or None,
                        "source": candidate.source,
                        "content": candidate.content,
                        "vec": vec,
                        "metadata": json.dumps(meta, ensure_ascii=False),
                        "importance": candidate.importance,
                        "event_time": event_time,
                        "valid_from": valid_from,
                    },
                )
                row = await cur.fetchone()
                new_id = str(row["id"])

                superseded: list[str] = []
                if decision.action == "supersede":
                    for old_id in decision.supersede_ids:
                        await cur.execute(
                            _SUPERSEDE_SQL,
                            {"old_id": old_id, "new_id": new_id, "user_id": user_id},
                        )
                        if await cur.fetchone():
                            superseded.append(old_id)

        return {
            "id": new_id,
            "action": "supersede" if superseded else "insert",
            "reason": decision.reason,
            "superseded": superseded,
            "created_at": row["created_at"],
            "deduped": False,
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
        embedding: list[float] | None = None,
        query: str = "",
        top_k: int = 5,
        kinds: list[str] | None = None,
        tenant_id: str | None = None,
        ticker: str | None = None,
        source: str | None = None,
        time_from: datetime | str | None = None,
        time_to: datetime | str | None = None,
        min_score: float | None = None,
        over_fetch: int = 3,
    ) -> list[dict[str, Any]]:
        """混合检索：向量 + 关键词 → RRF → 重要性/时间加权。

        先按 ``top_k * over_fetch`` 召回再排序，``min_score`` 只作为向量侧的
        软门槛（关键词命中的候选即便语义分低也保留），避免「前五条全被过滤后
        只剩一条」的老问题。
        """
        limit = max(int(top_k) * max(1, int(over_fetch)), int(top_k))
        params = {
            "user_id": user_id,
            "limit": limit,
            "kinds": list(kinds) if kinds else None,
            "tenant_id": tenant_id,
            "ticker": ticker.upper() if ticker else None,
            "source": source,
            "time_from": time_from,
            "time_to": time_to,
        }
        terms = keyword_terms(query) if query else []

        async with self._lock:
            conn = await self._ensure_conn()
            vector_rows: list[dict[str, Any]] = []
            if embedding is not None:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _VECTOR_SQL, {**params, "vec": to_pg_vector(embedding)}
                    )
                    vector_rows = [dict(row) for row in await cur.fetchall()]

            keyword_rows: list[dict[str, Any]] = []
            if terms:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        _KEYWORD_SQL,
                        {**params, "patterns": like_patterns(terms)},
                    )
                    keyword_rows = [dict(row) for row in await cur.fetchall()]

        return _merge(vector_rows, keyword_rows, top_k=int(top_k), min_score=min_score)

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


def _merge(
    vector_rows: list[dict[str, Any]],
    keyword_rows: list[dict[str, Any]],
    *,
    top_k: int,
    min_score: float | None,
) -> list[dict[str, Any]]:
    """两路召回融合。向量行带 distance，关键词行只有排序位次。"""
    by_id: dict[str, dict[str, Any]] = {}
    for row in keyword_rows:
        by_id[str(row["id"])] = dict(row)
    for row in vector_rows:
        key = str(row["id"])
        merged = by_id.get(key, dict(row))
        merged["distance"] = row.get("distance")
        by_id[key] = merged

    semantic = {
        str(row["id"]): cosine_from_distance(row.get("distance")) for row in vector_rows
    }
    vector_ranking = [str(row["id"]) for row in vector_rows]
    keyword_ranking = [str(row["id"]) for row in keyword_rows]
    keyword_hits = set(keyword_ranking)
    fused = normalize(rrf_fuse(vector_ranking, keyword_ranking))

    out: list[dict[str, Any]] = []
    for key, row in by_id.items():
        sem = semantic.get(key, 0.0)
        in_keyword = key in keyword_hits
        # 语义门槛只作用于纯向量命中；关键词命中说明有精确匹配，保留
        if min_score is not None and sem < float(min_score) and not in_keyword:
            continue
        score = final_score(
            rrf_norm=fused.get(key, 0.0),
            importance=row.get("importance"),
            created_at=row.get("created_at"),
            kind=row.get("kind"),
        )
        row = dict(row)
        row["id"] = key
        row["semantic"] = round(sem, 4)
        row["score"] = round(score, 6)
        row["matched_keyword"] = in_keyword
        out.append(row)

    out.sort(key=lambda item: (item["score"], item["semantic"]), reverse=True)
    return out[: max(1, int(top_k))]

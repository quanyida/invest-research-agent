# -*- coding: utf-8 -*-
"""记忆服务 HTTP 接口。

四个动作：add / search / supersede / delete。
启动:
    uvicorn memsvc.main:app --host 127.0.0.1 --port 8765
"""
from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from typing import Any

# psycopg 的异步模式不支持 Windows 默认的 ProactorEventLoop
if sys.platform == "win32":  # pragma: no cover
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from .config import load_settings
from .embedding import EmbeddingError, SiliconFlowEmbedder
from .store import MemoryStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("memsvc")

_state: dict[str, Any] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    embedder = SiliconFlowEmbedder(
        base_url=settings.embedding_base_url,
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        dim=settings.embedding_dim,
        batch_size=settings.embed_batch_size,
        timeout=settings.embed_timeout,
    )
    store = MemoryStore(settings.database_url, hnsw_ef_search=settings.hnsw_ef_search)
    await store._ensure_conn()

    _state["settings"] = settings
    _state["embedder"] = embedder
    _state["store"] = store
    logger.info("记忆服务已启动，模型=%s", settings.embedding_model)
    try:
        yield
    finally:
        await embedder.aclose()
        await store.aclose()
        _state.clear()


app = FastAPI(title="Memory Service", version="0.1.0", lifespan=lifespan)


# ---------------- 请求模型 ----------------


class MemoryIn(BaseModel):
    user_id: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)
    kind: str = "episode"
    agent_id: str | None = None
    session_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    importance: float = Field(0.5, ge=0.0, le=1.0)
    dedupe_threshold: float | None = Field(0.95, ge=0.0, le=1.0)


class BatchIn(BaseModel):
    items: list[MemoryIn] = Field(..., min_length=1, max_length=100)


class SearchIn(BaseModel):
    user_id: str = Field(..., min_length=1)
    query: str = Field(..., min_length=1)
    top_k: int = Field(5, ge=1, le=50)
    kinds: list[str] | None = None
    min_score: float | None = Field(None, ge=0.0, le=1.0)


class SupersedeIn(BaseModel):
    user_id: str
    new_id: str


# ---------------- 路由 ----------------


def _store() -> MemoryStore:
    store = _state.get("store")
    if store is None:
        raise HTTPException(status_code=503, detail="服务未就绪")
    return store


def _embedder() -> SiliconFlowEmbedder:
    emb = _state.get("embedder")
    if emb is None:
        raise HTTPException(status_code=503, detail="服务未就绪")
    return emb


@app.get("/health")
async def health() -> dict[str, Any]:
    store = _store()
    ok = await store.ping()
    settings = _state["settings"]
    return {
        "ok": ok,
        "model": settings.embedding_model,
        "dim": settings.embedding_dim,
    }


@app.post("/memories")
async def add_memory(item: MemoryIn) -> dict[str, Any]:
    emb = _embedder()
    store = _store()
    try:
        vector = await emb.embed_one(item.content)
    except EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=f"embedding 失败: {exc}") from exc

    return await store.add(
        user_id=item.user_id,
        content=item.content,
        embedding=vector,
        kind=item.kind,
        agent_id=item.agent_id,
        session_id=item.session_id,
        metadata=item.metadata,
        importance=item.importance,
        dedupe_threshold=item.dedupe_threshold,
    )


@app.post("/memories/batch")
async def add_memories(payload: BatchIn) -> dict[str, Any]:
    emb = _embedder()
    store = _store()
    try:
        vectors = await emb.embed([i.content for i in payload.items])
    except EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=f"embedding 失败: {exc}") from exc

    results = []
    for item, vector in zip(payload.items, vectors):
        res = await store.add(
            user_id=item.user_id,
            content=item.content,
            embedding=vector,
            kind=item.kind,
            agent_id=item.agent_id,
            session_id=item.session_id,
            metadata=item.metadata,
            importance=item.importance,
            dedupe_threshold=item.dedupe_threshold,
        )
        results.append(res)

    return {
        "total": len(results),
        "inserted": sum(1 for r in results if not r["deduped"]),
        "deduped": sum(1 for r in results if r["deduped"]),
        "results": results,
    }


@app.post("/search")
async def search(payload: SearchIn) -> dict[str, Any]:
    emb = _embedder()
    store = _store()
    try:
        vector = await emb.embed_one(payload.query)
    except EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=f"embedding 失败: {exc}") from exc

    hits = await store.search(
        user_id=payload.user_id,
        embedding=vector,
        top_k=payload.top_k,
        kinds=payload.kinds,
        min_score=payload.min_score,
    )
    return {"query": payload.query, "count": len(hits), "hits": hits}


@app.post("/memories/{old_id}/supersede")
async def supersede(old_id: str, payload: SupersedeIn) -> dict[str, Any]:
    store = _store()
    ok = await store.supersede(
        old_id=old_id, new_id=payload.new_id, user_id=payload.user_id,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="记录不存在或已失效")
    return {"superseded": old_id, "by": payload.new_id}


@app.delete("/memories/{memory_id}")
async def delete_memory(
    memory_id: str,
    user_id: str = Query(..., min_length=1),
) -> dict[str, Any]:
    store = _store()
    ok = await store.delete(memory_id=memory_id, user_id=user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="记录不存在或已失效")
    return {"deleted": memory_id}

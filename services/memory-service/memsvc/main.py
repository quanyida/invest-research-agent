# -*- coding: utf-8 -*-
"""记忆服务 HTTP 接口（Memory V3 主链路，V2 兼容）。

V3 提供 L1-L4、持久化抽取队列和 event-cursor Dreaming；V2 接口保留用于数据迁移与回滚。
MCP 工具面挂在同进程、同一个 Memory DB 上。

启动：
    cd services/memory-service && python run.py
    不要用 uvicorn 直启：Windows 上 psycopg 异步需要 SelectorEventLoop。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal

# psycopg 的异步模式不支持 Windows 默认的 ProactorEventLoop
if sys.platform == "win32":  # pragma: no cover
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from .config import load_settings
from .embedding import EmbeddingError, SiliconFlowEmbedder
from .store import MemoryStore, normalize_topic
from .v3.repository import MemoryV3Repository
from .v3.dreaming import run_dreaming_v3
from .v3.extraction import process_extraction_job

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("memsvc")

_state: dict[str, Any] = {}

# 检索时给 assistant 前多少字并入索引：只影响召回，不影响回读
_EMBED_ASSIST_CHARS = 600


async def _v3_job_worker(v3: MemoryV3Repository, embedder: SiliconFlowEmbedder) -> None:
    """Durable V3 worker: leased jobs, retries, and per-user event-cursor Dreaming."""
    worker_id = f"memsvc-{uuid.uuid4().hex[:10]}"
    settings = _state["settings"]
    while True:
        try:
            allowed_jobs = ["memory_extract"]
            if settings.dream_enabled:
                allowed_jobs.extend(["dream_candidate", "dream_reconcile"])
            jobs = await v3.claim_jobs(worker_id=worker_id, limit=1, lease_seconds=900,
                                       job_types=allowed_jobs)
            for job in jobs:
                ok, error = True, None
                try:
                    if job["job_type"] == "memory_extract":
                        await process_extraction_job(
                            repo=v3, embedder=embedder, llm=_state.get("llm"),
                            api_url=settings.api_service_url, api_token=settings.api_internal_token,
                            user_id=str(job["user_id"]), tenant_id=job.get("tenant_id"),
                            request_id=str((job.get("payload") or {}).get("request_id") or ""),
                        )
                    elif job["job_type"] in ("dream_candidate", "dream_reconcile"):
                        await run_dreaming_v3(
                            repo=v3, embedder=embedder, llm=_state.get("llm"),
                            api_url=settings.api_service_url, api_token=settings.api_internal_token,
                            user_id=str(job["user_id"]), tenant_id=job.get("tenant_id"),
                        )
                    else:
                        raise RuntimeError(f"未知 V3 job_type: {job['job_type']}")
                except Exception as exc:  # noqa: BLE001
                    ok, error = False, str(exc)
                    logger.exception("V3 作业失败 id=%s type=%s: %s", job["id"], job["job_type"], exc)
                await v3.finish_job(job_id=int(job["id"]), ok=ok, error=error,
                                    retry_seconds=min(3600, 30 * (2 ** min(int(job.get("attempts") or 1), 6))))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("V3 作业循环异常: %s", exc)
        await asyncio.sleep(1.5)


async def _v3_dream_timer(v3: MemoryV3Repository) -> None:
    """Daily safety sweep: re-enqueue any user with unconsumed append-only events."""
    settings = _state["settings"]
    hour = int(getattr(settings, "dream_hour", 3))
    while True:
        now = datetime.now()
        delay = (hour - now.hour - 1) % 24 * 3600 + (3600 - now.minute * 60 - now.second)
        await asyncio.sleep(max(60.0, float(delay)))
        try:
            for row in await v3.users_with_pending_events(limit=500):
                user_id = str(row["user_id"])
                await v3.enqueue(job_type="dream_reconcile",
                    idempotency_key=f"dream-daily:{user_id}:{datetime.utcnow().date().isoformat()}",
                    user_id=user_id, tenant_id=row.get("tenant_id"),
                    payload={"user_id":user_id,"mode":"catch_up"})
        except Exception as exc:  # noqa: BLE001
            logger.warning("V3 Dreaming 定时补偿失败: %s", exc)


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
    store = MemoryStore(
        settings.database_url,
        hnsw_ef_search=settings.hnsw_ef_search,
        pool_size=settings.db_pool_size,
    )
    await store.start()
    v3 = MemoryV3Repository(store)
    # V3 schema is additive and idempotent; V2 endpoints remain available during shadow migration.
    await v3.apply_schema()

    llm = None
    if settings.llm_base_url and settings.llm_api_key:
        llm = {
            "base_url": settings.llm_base_url,
            "api_key": settings.llm_api_key,
            "model": settings.llm_model,
        }

    _state.update(
        settings=settings, embedder=embedder, store=store, llm=llm, v3=v3,
    )

    # V3 作业表自带 lease：进程崩溃后由租赁到期自然回收，无需额外重排
    tasks: list[asyncio.Task] = [
        asyncio.create_task(_v3_job_worker(v3, embedder), name="memsvc-v3-jobs"),
    ]
    if settings.dream_enabled:
        tasks.append(asyncio.create_task(_v3_dream_timer(v3), name="memsvc-v3-dream"))
        logger.info("Memory V3 Dreaming 已启用，每日 %02d:00 补偿扫描", settings.dream_hour)

    mcp_task: asyncio.Task | None = None
    if settings.mcp_enabled:
        from . import mcp_server

        mcp_server.bind(
            store=store, embedder=embedder, v3=v3,
            api_url=settings.api_service_url, api_token=settings.api_internal_token,
        )
        mcp_task = asyncio.create_task(
            mcp_server.build_server().run_streamable_http_async(
                host=settings.mcp_host,
                port=settings.mcp_port,
                streamable_http_path="/mcp",
                stateless_http=True,
            ),
            name="memsvc-mcp",
        )
        logger.info("MCP 工具面已启动 http://%s:%d/mcp", settings.mcp_host, settings.mcp_port)

    logger.info("记忆服务已启动，向量模型=%s", settings.embedding_model)
    try:
        yield
    finally:
        if mcp_task is not None:
            mcp_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await mcp_task
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await embedder.aclose()
        await store.aclose()
        _state.clear()


app = FastAPI(title="Memory Service", version="0.3.0", lifespan=lifespan)


# ---------------- 请求模型 ----------------


class TurnIn(BaseModel):
    """一轮对话的引用登记。

    只存 message_id 引用，原文以 api_db.messages 为唯一真源。
    ``user_text`` / ``assistant_text`` 仅为兼容旧调用方保留，服务端不再落库。
    """

    request_id: str = Field(..., min_length=1)
    user_id: str = Field(..., min_length=1)
    conversation_id: str = Field(..., min_length=1)
    user_text: str = ""
    assistant_text: str = ""
    turn: int = 0
    tenant_id: str | None = None
    message_ids: list[str] = Field(default_factory=list)


class MemoryV3In(BaseModel):
    user_id: str = Field(..., min_length=1)
    tenant_id: str = Field(..., min_length=1)
    conversation_id: str | None = None
    memory_type: str = "episode"
    subject: str = ""
    dimension: str = ""
    stance: str = ""
    content: str = Field(..., min_length=1, max_length=4000)
    confidence: float = Field(0.8, ge=0, le=1)
    source_kind: Literal["user_explicit", "user_inferred", "agent_generated", "external_source"] = "user_explicit"
    source_request: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    event_key: str = Field(..., min_length=8, max_length=200)


class KnowledgeV3In(BaseModel):
    user_id: str = Field(..., min_length=1)
    tenant_id: str = Field(..., min_length=1)
    node_key: str = Field(..., min_length=1, max_length=300)
    node_type: Literal["stock", "industry", "theme", "strategy", "profile", "concept", "portfolio"] = "concept"
    title: str = Field(..., min_length=1, max_length=300)
    body: str = Field(..., min_length=1, max_length=12000)
    summary: str = Field("", max_length=2000)
    aliases: list[str] = Field(default_factory=list, max_length=50)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)


class ContextV3In(BaseModel):
    user_id: str = Field(..., min_length=1)
    tenant_id: str = Field(..., min_length=1)
    query: str = ""
    task_type: str = "chat"
    budget: int = Field(1800, ge=200, le=12000)


# ---------------- 路由辅助 ----------------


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



# ---------------- 健康与写入 ----------------


@app.get("/health")
async def health() -> dict[str, Any]:
    store = _store()
    settings = _state["settings"]
    ok = await store.ping()
    table_counts = await store.stats() if ok else {}
    v3_stats = await _state["v3"].stats() if ok and _state.get("v3") else {}
    return {
        "ok": ok,
        "model": settings.embedding_model,
        "dim": settings.embedding_dim,
        "dream": bool(settings.dream_enabled),
        "llm": bool(_state.get("llm")),
        "l1_reader_configured": bool(getattr(settings, "api_service_url", "") and getattr(settings, "api_internal_token", "")),
        "tables": table_counts,
        "memory_v3_stats": v3_stats,
    }


@app.post("/turns")
async def add_turn(payload: TurnIn) -> dict[str, Any]:
    """登记一轮对话的引用，并排 L2 抽取。

    这里只写 ``transcript_refs``（message_id + request_id）。原文不落记忆库，
    抽取时按 request_id 从 API Service 回读。正文由服务端自己拉，
    所以调用方即使还在发 ``user_text`` / ``assistant_text`` 也不会被采用。
    """
    v3 = _state.get("v3")
    if v3 is None:
        raise HTTPException(status_code=503, detail="服务未就绪")
    if not payload.tenant_id:
        raise HTTPException(status_code=422, detail="tenant_id 必填：缺失会导致跨租户串读")

    await v3.add_transcript_ref(
        request_id=payload.request_id,
        user_id=payload.user_id,
        tenant_id=payload.tenant_id,
        conversation_id=payload.conversation_id,
        turn=payload.turn,
        message_ids=payload.message_ids,
    )
    extraction_job_id = await v3.enqueue(
        job_type="memory_extract", idempotency_key=f"extract-turn:{payload.request_id}",
        user_id=payload.user_id, tenant_id=payload.tenant_id,
        payload={"request_id": payload.request_id},
    )
    return {
        "request_id": payload.request_id,
        "l1_reference_written": True,
        "extraction_job_id": extraction_job_id,
    }


@app.get("/v3/jobs/{job_id}")
async def get_memory_job_v3(job_id: int, user_id: str = Query(..., min_length=1),
                            tenant_id: str = Query(..., min_length=1)) -> dict[str, Any]:
    job = await _state["v3"].get_job(job_id=job_id,user_id=user_id,tenant_id=tenant_id)
    if job is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    return job


# ---------------- Memory V3: L1-L4 ----------------


@app.post("/v3/memories")
async def add_memory_v3(item: MemoryV3In) -> dict[str, Any]:
    """Append an immutable L2 memory version and its audit event."""
    allowed = {"user_profile", "investment_preference", "user_viewpoint", "research_conclusion", "hypothesis", "episode", "fact"}
    if item.memory_type not in allowed:
        raise HTTPException(status_code=422, detail=f"memory_type 必须属于 {sorted(allowed)}")
    vector = None
    try:
        vector = await _embedder().embed_one(item.content)
    except EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=f"embedding 失败: {exc}") from exc
    return await _state["v3"].append_memory(
        event_key=item.event_key, user_id=item.user_id, tenant_id=item.tenant_id,
        conversation_id=item.conversation_id, memory_type=item.memory_type,
        subject=normalize_topic(item.subject), dimension=item.dimension, stance=item.stance,
        content=item.content, confidence=item.confidence, source_kind=item.source_kind,
        source_request=item.source_request, evidence=item.evidence, embedding=vector,
    )


@app.delete("/v3/memories/{memory_id}")
async def retract_memory_v3(memory_id: str, user_id: str = Query(..., min_length=1),
                            tenant_id: str = Query(..., min_length=1),
                            event_key: str | None = Query(None)) -> dict[str, Any]:
    key = event_key or f"user-retract:{user_id}:{memory_id}"
    if not await _state["v3"].retract_item(item_id=memory_id,user_id=user_id,tenant_id=tenant_id,event_key=key):
        raise HTTPException(status_code=404, detail="记忆不存在或已失效")
    return {"retracted": memory_id}


@app.post("/v3/search")
async def search_v3(payload: ContextV3In) -> dict[str, Any]:
    if not payload.query.strip():
        return {"query": payload.query, "count": 0, "hits": []}
    vector = None
    try:
        vector = await _embedder().embed_one(payload.query)
    except EmbeddingError:
        logger.warning("V3 search embedding 失败，退化到 lexical")
    hits = await _state["v3"].hybrid_search(
        user_id=payload.user_id, tenant_id=payload.tenant_id,
        query=payload.query, embedding=vector, top_k=12,
    )
    return {"query": payload.query, "count": len(hits), "hits": hits}


@app.post("/v3/context")
async def assemble_context_v3(payload: ContextV3In) -> dict[str, Any]:
    vector = None
    if payload.query.strip():
        try:
            vector = await _embedder().embed_one(payload.query)
        except EmbeddingError:
            logger.warning("V3 context embedding 失败，使用关键词召回")
    return await _state["v3"].assemble_context(
        user_id=payload.user_id, tenant_id=payload.tenant_id,
        query=payload.query, embedding=vector, budget=payload.budget,
        task_type=payload.task_type,
    )


@app.post("/v3/knowledge")
async def upsert_knowledge_v3(payload: KnowledgeV3In) -> dict[str, Any]:
    vector = None
    try:
        vector = await _embedder().embed_one(payload.title + "\n" + payload.summary + "\n" + payload.body)
    except EmbeddingError:
        logger.warning("Knowledge 文档 embedding 失败，仍保留 lexical 文档")
    return await _state["v3"].upsert_knowledge(
        user_id=payload.user_id, tenant_id=payload.tenant_id,
        node_key=payload.node_key, node_type=payload.node_type, title=payload.title,
        body=payload.body, summary=payload.summary, embedding=vector,
        evidence=payload.evidence, edges=payload.edges, aliases=payload.aliases,
    )


@app.post("/v3/dream/enqueue")
async def enqueue_dream_v3(user_id: str = Query(..., min_length=1), tenant_id: str = Query(..., min_length=1)) -> dict[str, Any]:
    job_id = await _state["v3"].enqueue(
        job_type="dream_reconcile", idempotency_key=f"dream-manual:{user_id}:{uuid.uuid4().hex}",
        user_id=user_id, tenant_id=tenant_id, payload={"user_id": user_id, "mode": "full"},
    )
    return {"job_id": job_id, "enqueued": job_id is not None}


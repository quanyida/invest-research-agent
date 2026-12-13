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
from .dream import run_user_dream, sweep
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


def _index_text(user_text: str, assistant_text: str) -> str:
    head = (user_text or "").strip()
    tail = (assistant_text or "").strip()[:_EMBED_ASSIST_CHARS]
    return f"{head}\n{tail}".strip()


async def _job_worker(store: MemoryStore, embedder: SiliconFlowEmbedder) -> None:
    """作业消费循环：进程内不再用 create_task 保护写入。"""
    while True:
        try:
            jobs = await store.claim_jobs(limit=3)
            for job in jobs:
                payload = job.get("payload") or {}
                ok, error = True, None
                try:
                    if job["job_type"] == "turn_embed":
                        request_id = str(payload.get("request_id") or "")
                        turn = await store.get_turn(request_id=request_id)
                        if turn:
                            vector = await embedder.embed_one(
                                _index_text(turn["user_text"], turn["assistant_text"])
                            )
                            await store.set_turn_embedding(
                                request_id=request_id, embedding=vector,
                            )
                    elif job["job_type"] == "dream":
                        await run_user_dream(
                            store=store, embedder=embedder,
                            llm=_state.get("llm"), user_id=str(payload.get("user_id") or ""),
                        )
                    else:
                        logger.warning("未知作业类型 %s", job["job_type"])
                except Exception as exc:  # noqa: BLE001 - 一条作业失败不影响循环
                    ok, error = False, str(exc)
                    logger.warning("作业失败 id=%s type=%s: %s", job["id"], job["job_type"], exc)
                await store.finish_job(job_id=int(job["id"]), ok=ok, error=error)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 数据库抖动时不要退出
            logger.warning("作业循环异常: %s", exc)
        await asyncio.sleep(2.0)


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

    # 重启后把上次没跑完的 running 放回队列
    requeued = await store.requeue_orphans()
    if requeued:
        logger.info("已回收孤儿作业 %d 条", requeued)

    tasks: list[asyncio.Task] = [
        asyncio.create_task(_job_worker(store, embedder), name="memsvc-v2-compat-jobs"),
        asyncio.create_task(_v3_job_worker(v3, embedder), name="memsvc-v3-jobs"),
    ]
    if settings.dream_enabled:
        tasks.append(asyncio.create_task(_v3_dream_timer(v3), name="memsvc-v3-dream"))
        logger.info("Memory V3 Dreaming 已启用，每日 %02d:00 补偿扫描", settings.dream_hour)

    mcp_task: asyncio.Task | None = None
    if settings.mcp_enabled:
        from . import mcp_server

        mcp_server.bind(store=store, embedder=embedder, v3=v3)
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
    """一轮对话的索引写入。原文在 api_db，这里只存检索用的截断副本。"""

    request_id: str = Field(..., min_length=1)
    user_id: str = Field(..., min_length=1)
    conversation_id: str = Field(..., min_length=1)
    user_text: str = Field(..., min_length=1)
    assistant_text: str = ""
    turn: int = 0
    tenant_id: str | None = None
    message_ids: list[str] = Field(default_factory=list)


class MemoryIn(BaseModel):
    user_id: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)
    kind: str = "episode"
    topic: str | None = Field(None, description="归一化锚点：NVDA / 光模块 / 筛选条件")
    dimension: str | None = None
    stance: str | None = None
    reason: str | None = Field(None, description="为什么记；dreaming 靠它判真伪")
    source: str = "user_explicit"
    tenant_id: str | None = None
    conversation_id: str | None = None
    session_id: str | None = Field(
        None, description="兼容旧调用方：等价于 conversation_id"
    )
    source_request: str | None = Field(
        None, description="来源轮次 request_id，用于回溯原文"
    )
    episode_id: str | None = Field(None, description="兼容旧调用方：等价于 source_request")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="兼容旧调用方：从中提取 topic/dimension/stance"
    )
    event_time: datetime | None = None
    valid_from: datetime | None = None
    dedupe_threshold: float | None = Field(0.95, ge=0.0, le=1.0)


class BatchIn(BaseModel):
    items: list[MemoryIn] = Field(..., min_length=1, max_length=100)


class SearchIn(BaseModel):
    user_id: str = Field(..., min_length=1)
    query: str = Field(..., min_length=1)
    top_k: int = Field(5, ge=1, le=50)
    kinds: list[str] | None = None
    topic: str | None = Field(None, description="按锚点精确过滤（代码类自动大写）")
    sources: list[str] | None = None
    tenant_id: str | None = None
    time_from: datetime | None = None
    time_to: datetime | None = None
    min_score: float | None = Field(None, ge=0.0, le=1.0)
    over_fetch: int = Field(3, ge=1, le=5)


class TurnSearchIn(BaseModel):
    user_id: str = Field(..., min_length=1)
    query: str = Field(..., min_length=1)
    conversation_id: str | None = None
    tenant_id: str | None = None
    time_from: datetime | None = None
    time_to: datetime | None = None
    top_k: int = Field(5, ge=1, le=20)


class PageIn(BaseModel):
    user_id: str = Field(..., min_length=1)
    page_key: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)
    page_type: str = "topic"
    meta: dict[str, Any] = Field(default_factory=dict)
    memory_count: int = 0
    delta: str = ""


class SupersedeIn(BaseModel):
    user_id: str
    new_id: str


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


def _note_fields(item: MemoryIn) -> dict[str, Any]:
    """新字段优先；旧调用方只给 metadata 时从中取锚点，取不到就留空。"""
    meta = item.metadata or {}
    topic = item.topic or meta.get("ticker") or meta.get("theme") or meta.get("entity")
    dimension = item.dimension or meta.get("dimension")
    stance = item.stance or meta.get("sentiment")
    return {
        "topic": normalize_topic(topic),
        "dimension": str(dimension or ""),
        "stance": str(stance or ""),
    }


# ---------------- 健康与写入 ----------------


@app.get("/health")
async def health() -> dict[str, Any]:
    store = _store()
    settings = _state["settings"]
    ok = await store.ping()
    stats = await store.stats() if ok else {}
    v3_stats = await _state["v3"].stats() if ok and _state.get("v3") else {}
    return {
        "ok": ok,
        "model": settings.embedding_model,
        "dim": settings.embedding_dim,
        "dream": bool(settings.dream_enabled),
        "llm": bool(_state.get("llm")),
        "memory_v3": True,
        "l1_reader_configured": bool(getattr(settings, "api_service_url", "") and getattr(settings, "api_internal_token", "")),
        "tables": stats,
        "memory_v3_stats": v3_stats,
    }


@app.post("/turns")
async def add_turn(payload: TurnIn) -> dict[str, Any]:
    """写轮次索引。

    先落文本、再排向量：文本一到就能按关键词检索，向量由 worker 补。
    如果把 embed 放在这里同步做，Agent 侧每轮都要多等一次网络往返。
    """
    store = _store()
    result = await store.upsert_turn(
        request_id=payload.request_id,
        user_id=payload.user_id,
        conversation_id=payload.conversation_id,
        user_text=payload.user_text,
        assistant_text=payload.assistant_text,
        turn=payload.turn,
        tenant_id=payload.tenant_id,
        message_ids=payload.message_ids,
        embedding=None,
    )
    await store.enqueue_job(
        job_type="turn_embed",
        user_id=payload.user_id,
        payload={"request_id": payload.request_id},
    )
    # L1 V3 keeps stable message references; api_db.messages remains authoritative.
    v3 = _state.get("v3")
    l1_reference_written = False
    try:
        if v3 is not None:
            await v3.add_transcript_ref(
                request_id=payload.request_id,
                user_id=payload.user_id,
                tenant_id=payload.tenant_id,
                conversation_id=payload.conversation_id,
                turn=payload.turn,
                message_ids=payload.message_ids,
            )
            l1_reference_written = True
    except Exception as exc:  # noqa: BLE001 - legacy indexing remains available during rollout
        logger.warning("L1 V3 transcript ref 写入失败 request_id=%s: %s", payload.request_id, exc)
    extraction_job_id = None
    if v3 is not None and payload.tenant_id:
        extraction_job_id = await v3.enqueue(
            job_type="memory_extract", idempotency_key=f"extract-turn:{payload.request_id}",
            user_id=payload.user_id, tenant_id=payload.tenant_id,
            payload={"request_id": payload.request_id},
        )
    elif v3 is not None:
        logger.warning("跳过 L2 抽取：request_id=%s 缺少 tenant_id", payload.request_id)
    response = dict(result) if isinstance(result, dict) else {"result": result}
    response["extraction_job_id"] = extraction_job_id
    response["l1_reference_written"] = l1_reference_written
    return response


@app.post("/memories")
async def add_memory(item: MemoryIn) -> dict[str, Any]:
    emb = _embedder()
    store = _store()
    try:
        vector = await emb.embed_one(item.content)
    except EmbeddingError as exc:
        raise HTTPException(status_code=502, detail=f"embedding 失败: {exc}") from exc

    fields = _note_fields(item)
    return await store.add_memory(
        user_id=item.user_id,
        tenant_id=item.tenant_id,
        conversation_id=item.conversation_id or item.session_id,
        content=item.content,
        embedding=vector,
        kind=item.kind,
        source=item.source,
        reason=item.reason,
        event_time=item.event_time,
        source_request=item.source_request or item.episode_id,
        valid_from=item.valid_from,
        dedupe_threshold=item.dedupe_threshold,
        **fields,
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
        results.append(
            await store.add_memory(
                user_id=item.user_id,
                tenant_id=item.tenant_id,
                conversation_id=item.conversation_id or item.session_id,
                content=item.content,
                embedding=vector,
                kind=item.kind,
                source=item.source,
                reason=item.reason,
                event_time=item.event_time,
                source_request=item.source_request or item.episode_id,
                dedupe_threshold=item.dedupe_threshold,
                **_note_fields(item),
            )
        )
    return {
        "total": len(results),
        "inserted": sum(1 for r in results if r["action"] == "insert"),
        "superseded": sum(1 for r in results if r["action"] == "supersede"),
        "deduped": sum(1 for r in results if r["action"] == "dedupe"),
        "results": results,
    }


@app.post("/memories/{old_id}/supersede")
async def supersede(old_id: str, payload: SupersedeIn) -> dict[str, Any]:
    store = _store()
    if not await store.supersede(old_id=old_id, new_id=payload.new_id, user_id=payload.user_id):
        raise HTTPException(status_code=404, detail="记录不存在或已失效")
    return {"superseded": old_id, "by": payload.new_id}


@app.delete("/memories/{memory_id}")
async def delete_memory(memory_id: str, user_id: str = Query(..., min_length=1)) -> dict[str, Any]:
    store = _store()
    if not await store.retire(memory_id=memory_id, user_id=user_id):
        raise HTTPException(status_code=404, detail="记录不存在或已失效")
    return {"retired": memory_id}


@app.post("/pages")
async def add_page(payload: PageIn) -> dict[str, Any]:
    store = _store()
    return await store.upsert_page(
        user_id=payload.user_id,
        page_key=payload.page_key,
        page_type=payload.page_type,
        title=payload.title,
        body=payload.body,
        meta=payload.meta,
        memory_count=payload.memory_count,
        delta=payload.delta,
    )


# ---------------- 检索与注入 ----------------


@app.post("/search")
async def search(payload: SearchIn) -> dict[str, Any]:
    emb = _embedder()
    store = _store()
    try:
        vector = await emb.embed_one(payload.query)
    except EmbeddingError as exc:
        logger.warning("search 向量化失败，退化为纯关键词: %s", exc)
        vector = None

    hits = await store.search(
        user_id=payload.user_id,
        tenant_id=payload.tenant_id,
        embedding=vector,
        query=payload.query,
        top_k=payload.top_k,
        kinds=payload.kinds,
        topic=payload.topic,
        sources=payload.sources,
        time_from=payload.time_from,
        time_to=payload.time_to,
        min_score=payload.min_score,
        over_fetch=payload.over_fetch,
    )
    return {"query": payload.query, "count": len(hits), "hits": hits}


@app.post("/turns/search")
async def search_turns(payload: TurnSearchIn) -> dict[str, Any]:
    emb = _embedder()
    store = _store()
    try:
        vector = await emb.embed_one(payload.query)
    except EmbeddingError as exc:
        logger.warning("turns 检索向量化失败，退化为纯关键词: %s", exc)
        vector = None

    turns = await store.search_turns(
        user_id=payload.user_id,
        tenant_id=payload.tenant_id,
        embedding=vector,
        query=payload.query,
        conversation_id=payload.conversation_id,
        time_from=payload.time_from,
        time_to=payload.time_to,
        top_k=payload.top_k,
    )
    return {
        "query": payload.query,
        "count": len(turns),
        "turns": turns,
        "tried": ["vector" if vector else "keyword"],
    }


@app.get("/context")
async def context(
    user_id: str = Query(..., min_length=1),
    budget: int = Query(840, ge=200, le=2000),
) -> dict[str, Any]:
    """注入层。不调 LLM，同一份数据每次拼出同一段文字。"""
    store = _store()
    return await store.user_context(user_id=user_id, budget=budget)


@app.get("/pages")
async def list_pages(
    user_id: str = Query(..., min_length=1),
    limit: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    store = _store()
    pages = await store.list_pages(user_id=user_id, limit=limit)
    return {"count": len(pages), "pages": pages}


@app.get("/pages/{page_key}")
async def read_page(
    page_key: str,
    user_id: str = Query(..., min_length=1),
) -> dict[str, Any]:
    store = _store()
    page = await store.get_page(user_id=user_id, page_key=page_key)
    if page is None:
        raise HTTPException(status_code=404, detail="页不存在")
    return page


@app.get("/tools/conversations/{conversation_id}/overview")
async def tool_session_overview(
    conversation_id: str,
    user_id: str = Query(..., min_length=1),
) -> dict[str, Any]:
    store = _store()
    return await store.conversation_overview(
        user_id=user_id, conversation_id=conversation_id,
    )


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


# ---------------- dreaming ----------------


@app.post("/dream")
async def trigger_dream(
    user_id: str | None = Query(None),
    wait: bool = Query(True),
) -> dict[str, Any]:
    """手动整理：给 user_id 就跑这一个用户，不给就跑一批到期的。"""
    store = _store()
    embedder = _embedder()
    llm = _state.get("llm")
    if not llm:
        raise HTTPException(status_code=503, detail="未配置 LLM，无法整理")

    if wait:
        try:
            if user_id:
                return await run_user_dream(
                    store=store, embedder=embedder, llm=llm, user_id=user_id,
                )
            users = await sweep(store=store, embedder=embedder, llm=llm)
            return {"users": len(users), "results": users}
        except Exception as exc:  # noqa: BLE001 - 上游失败要如实回，水位不动
            logger.warning("dream 触发失败: %s", exc)
            raise HTTPException(status_code=502, detail=f"dream 失败: {exc}") from exc

    job_ids = []
    if user_id:
        job_ids.append(
            await store.enqueue_job(
                job_type="dream", user_id=user_id, payload={"user_id": user_id},
            )
        )
    return {"enqueued": job_ids}

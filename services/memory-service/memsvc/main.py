# -*- coding: utf-8 -*-
"""记忆服务 HTTP 接口（Memory V3 主链路，V2 兼容）。

V3 提供 L1-L4、持久化抽取队列和 event-cursor Dreaming；V2 接口保留用于数据迁移与回滚。

启动：
    cd services/memory-service && python run.py
    不要用 uvicorn 直启：Windows 上 psycopg 异步需要 SelectorEventLoop。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx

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
from .v3.extraction import TranscriptNotReady, process_extraction_job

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
            allowed_jobs = ["memory_extract", "turn_index"]
            if settings.dream_enabled:
                allowed_jobs.append("dream_reconcile")
            jobs = await v3.claim_jobs(worker_id=worker_id, limit=1, lease_seconds=900,
                                       job_types=allowed_jobs)
            for job in jobs:
                ok, error = True, None
                attempt = max(1, int(job.get("attempts") or 1))
                retry_seconds = min(3600, 30 * (2 ** min(attempt, 6)))
                try:
                    if job["job_type"] == "memory_extract":
                        await process_extraction_job(
                            repo=v3, embedder=embedder, llm=_state.get("llm"),
                            api_url=settings.api_service_url, api_token=settings.api_internal_token,
                            user_id=str(job["user_id"]), tenant_id=job.get("tenant_id"),
                            conversation_id=(job.get("payload") or {}).get("conversation_id"),
                            request_id=str((job.get("payload") or {}).get("request_id") or ""),
                        )
                    elif job["job_type"] == "turn_index":
                        payload = job.get("payload") or {}
                        request_id = str(payload.get("request_id") or "")
                        if not request_id:
                            raise RuntimeError("turn_index 作业缺少 request_id")
                        if not settings.api_service_url or not settings.api_internal_token:
                            raise RuntimeError("L1 原文读取配置缺失")
                        async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
                            response = await client.post(
                                f"{settings.api_service_url.rstrip('/')}/internal/v1/messages/by-ids",
                                json={"request_ids": [request_id], "limit": 100},
                                headers={"x-internal-token": settings.api_internal_token,
                                         "x-tenant-id": str(job["tenant_id"]),
                                         "x-user-id": str(job["user_id"])},
                            )
                            response.raise_for_status()
                            items = response.json().get("items") or []
                        if not items:
                            raise TranscriptNotReady(f"API Service 未返回 request_id={request_id} 的原文")
                        ordered = sorted(items, key=lambda x: (
                            int(x.get("turn") or 0),
                            0 if x.get("role") == "user" else 1,
                            str(x.get("created_at") or ""),
                        ))
                        user_text = "\n".join(str(x.get("content") or "") for x in ordered if x.get("role") == "user")
                        assistant_text = "\n".join(str(x.get("content") or "") for x in ordered if x.get("role") == "assistant")
                        if not assistant_text.strip():
                            raise TranscriptNotReady("等待助手消息写入 API")
                        if not user_text.strip():
                            raise RuntimeError(f"request_id={request_id} 没有用户原文")
                        # Truncate the assistant contribution first. The index is for retrieval only.
                        index_text = ("用户：" + user_text[:1200] + "\n助手：" + assistant_text[:600]).strip()[:1800]
                        vector = None
                        try:
                            vector = await embedder.embed_one(index_text)
                        except EmbeddingError:
                            logger.warning("L1 turn embedding 失败，关键词索引已保存，作业将退避重试 request_id=%s", request_id)
                        user_row = next((x for x in ordered if x.get("role") == "user"), ordered[0])
                        assistant_row = next((x for x in ordered if x.get("role") == "assistant"), None)
                        conversation_id = str(payload.get("conversation_id") or "")
                        if not conversation_id:
                            raise RuntimeError("turn_index 作业缺少 conversation_id")
                        await v3.upsert_transcript_turn(
                            request_id=request_id, user_id=str(job["user_id"]),
                            tenant_id=str(job["tenant_id"]),
                            conversation_id=conversation_id,
                            turn=int(payload.get("turn") or user_row.get("turn") or 0),
                            index_text=index_text, embedding=vector,
                            user_message_id=user_row.get("id"),
                            assistant_message_id=assistant_row.get("id") if assistant_row else None,
                            created_at=user_row.get("created_at"),
                        )
                        if vector is None:
                            raise RuntimeError("L1 turn embedding 失败，已保存关键词索引并安排作业重试")
                    elif job["job_type"] == "dream_reconcile":
                        await run_dreaming_v3(
                            repo=v3, embedder=embedder, llm=_state.get("llm"),
                            api_url=settings.api_service_url, api_token=settings.api_internal_token,
                            user_id=str(job["user_id"]), tenant_id=job.get("tenant_id"),
                            batch_size=settings.dream_batch_size,
                        )
                    else:
                        raise RuntimeError(f"未知 V3 job_type: {job['job_type']}")
                except TranscriptNotReady as exc:
                    ok, error = False, str(exc)
                    if attempt <= 3:
                        retry_seconds = 3 * (2 ** (attempt - 1))
                    logger.info("V3 等待 API 原文 id=%s attempt=%d", job["id"], attempt)
                except Exception as exc:  # noqa: BLE001
                    ok, error = False, str(exc)
                    logger.exception("V3 作业失败 id=%s type=%s: %s", job["id"], job["job_type"], exc)
                await v3.finish_job(job_id=int(job["id"]), ok=ok, error=error,
                                    retry_seconds=retry_seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("V3 作业循环异常: %s", exc)
        await asyncio.sleep(1.5)


async def _v3_dream_timer(v3: MemoryV3Repository) -> None:
    """Quiet-window scheduler plus a daily catch-up sweep."""
    while True:
        try:
            await v3.enqueue_dream_candidates(
                limit=100, quiet_seconds=_state["settings"].dream_quiet_seconds)
            await v3.enqueue_dream_catchup(
                limit=500, quiet_seconds=_state["settings"].dream_quiet_seconds,
                older_than_days=1)
        except Exception as exc:  # noqa: BLE001
            logger.warning("V3 Dreaming 定时补偿失败: %s", exc)
        await asyncio.sleep(_state["settings"].dream_schedule_seconds)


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
            "trust_env": settings.llm_trust_env,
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
        logger.info("Memory V3 Dreaming 已启用，quiet=%ss batch=%s poll=%ss worker_concurrency=1",
                    settings.dream_quiet_seconds, settings.dream_batch_size,
                    settings.dream_schedule_seconds)

    logger.info("记忆服务已启动，向量模型=%s", settings.embedding_model)
    try:
        yield
    finally:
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
    """一轮对话的抽取请求。

    记忆库不再存任何会话索引，所以这里只需要 ``request_id`` 和一个租户。
    其余字段留给旧调用方兼容，服务端不读取也不落库。
    """

    request_id: str = Field(..., min_length=1)
    user_id: str = Field(..., min_length=1)
    conversation_id: str = Field(..., min_length=1)
    user_text: str = ""
    assistant_text: str = ""
    turn: int = 0
    tenant_id: str | None = None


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
        "l1_turn_index": bool(v3_stats.get("l1_turn_index")),
    }


@app.post("/turns")
async def add_turn(payload: TurnIn) -> dict[str, Any]:
    """排 L2 抽取和受限 L1 检索索引。

    原文和轮次都在 API Service。这里只拿 ``request_id`` 建幂等键（同一轮
    重放不会重复抽取），作业运行时按 request_id 回读完整原文。
    ``user_text`` / ``assistant_text`` / ``message_ids`` 一律不采用。索引文本由
    worker 从 API 原文生成，避免信任 Agent 传来的原文副本。
    """
    v3 = _state.get("v3")
    if v3 is None:
        raise HTTPException(status_code=503, detail="服务未就绪")
    if not payload.tenant_id:
        raise HTTPException(status_code=422, detail="tenant_id 必填：缺失会导致跨租户串读")
    try:
        request_id = str(uuid.UUID(payload.request_id))
        uuid.UUID(payload.conversation_id)
        uuid.UUID(payload.user_id)
        uuid.UUID(payload.tenant_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="request_id、conversation_id、user_id、tenant_id 必须为 UUID") from None

    scope = {"user_id": str(uuid.UUID(payload.user_id)), "tenant_id": str(uuid.UUID(payload.tenant_id))}
    source = {"request_id": request_id, "conversation_id": str(uuid.UUID(payload.conversation_id))}
    extraction_job_id, turn_index_job_id = await v3.enqueue_turn([
        {**scope, "job_type": "memory_extract", "idempotency_key": f"extract-turn:{request_id}",
         "payload": source},
        {**scope, "job_type": "turn_index", "idempotency_key": f"index-turn:{request_id}",
         "payload": {**source, "turn": payload.turn}},
    ])
    return {
        "request_id": request_id,
        "extraction_job_id": extraction_job_id,
        "turn_index_job_id": turn_index_job_id,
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


class SearchIn(ContextV3In):
    top_k: int = Field(12, ge=1, le=50)
    kinds: list[str] | None = None
    topic: str | None = None
    sources: list[str] | None = None
    time_from: str | None = None
    time_to: str | None = None


@app.post("/v3/search")
async def search_v3(payload: SearchIn) -> dict[str, Any]:
    if not payload.query.strip():
        return {"query": payload.query, "count": 0, "hits": []}
    vector = None
    try:
        vector = await _embedder().embed_one(payload.query)
    except EmbeddingError:
        logger.warning("V3 search embedding 失败，退化到 lexical")
    aliases = {"profile": "user_profile", "viewpoint": "user_viewpoint"}
    hits = await _state["v3"].hybrid_search(
        user_id=payload.user_id, tenant_id=payload.tenant_id,
        query=payload.query, embedding=vector, top_k=payload.top_k,
        kinds=[aliases.get(k, k) for k in payload.kinds or []] or None,
        topic=payload.topic, sources=payload.sources,
        time_from=payload.time_from, time_to=payload.time_to,
    )
    return {"query": payload.query, "count": len(hits), "hits": hits}


@app.post("/v3/transcripts/search")
async def search_transcript_turns_v3(payload: ContextV3In) -> dict[str, Any]:
    if not payload.query.strip():
        return {"query": payload.query, "count": 0, "hits": []}
    vector = None
    try:
        vector = await _embedder().embed_one(payload.query)
    except EmbeddingError:
        logger.warning("L1 transcript search embedding 失败，退化到关键词")
    hits = await _state["v3"].search_transcript_turns(
        user_id=payload.user_id, tenant_id=payload.tenant_id, query=payload.query,
        embedding=vector, limit=12,
    )
    return {"query": payload.query, "count": len(hits), "hits": hits}


class L4ContextIn(ContextV3In):
    recent_questions: list[str] = Field(default_factory=list, max_length=3)


@app.post("/v3/context")
async def assemble_context_v3(payload: L4ContextIn) -> dict[str, Any]:
    if os.getenv("MEMSVC_L4_ENABLED", "1") == "0":
        return {"text": "", "chars": 0, "budget": payload.budget, "counts": {}, "disabled": True}
    from .v3.l4 import complete_query, policy

    query, task = complete_query(payload.query, payload.recent_questions)
    limits = policy(payload.task_type)
    budget = payload.budget if "budget" in payload.model_fields_set else limits.chars
    vector = None
    if query.strip():
        try:
            vector = await _embedder().embed_one(query)
        except EmbeddingError:
            logger.warning("V3 context embedding 失败，使用关键词召回")
    return await _state["v3"].assemble_context(
        user_id=payload.user_id, tenant_id=payload.tenant_id,
        query=query, embedding=vector, budget=budget, task_context=task,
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



class RecallScope(BaseModel):
    user_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)


class PageIn(RecallScope):
    page_key: str = ""


class OverviewIn(RecallScope):
    conversation_id: uuid.UUID


@app.post("/v3/knowledge/search")
async def knowledge_search(payload: SearchIn) -> dict[str, Any]:
    if not payload.query.strip():
        return {"count": 0, "pages": []}
    try:
        vector = await _embedder().embed_one(payload.query)
    except EmbeddingError:
        vector = None
    pages = await _state["v3"].search_knowledge(
        user_id=payload.user_id, tenant_id=payload.tenant_id,
        query=payload.query, embedding=vector, limit=payload.top_k,
    )
    return {"count": len(pages), "pages": pages}


@app.post("/v3/knowledge/page")
async def memory_page(payload: PageIn) -> dict[str, Any]:
    repo = _state["v3"]
    scope = payload.model_dump(exclude={"page_key"})
    if payload.page_key.strip():
        page = await repo.get_knowledge_page(**scope, node_key=payload.page_key.strip())
        pages = [page] if page else []
    else:
        pages = await repo.list_knowledge_pages(**scope, limit=20)
    return {"count": len(pages), "pages": pages}


@app.post("/v3/session/overview")
async def session_overview(payload: OverviewIn) -> dict[str, Any]:
    from .v3.semantics import user_stock_mentions

    settings = _state["settings"]
    repo = _state["v3"]
    scope = payload.model_dump(exclude={"conversation_id"})
    cid = str(payload.conversation_id)
    overview = await repo.conversation_overview(**scope, conversation_id=cid)
    overview["knowledge_pages"] = await repo.list_knowledge_pages(**scope, limit=20)
    overview["stock_mention_scan_complete"] = False
    if settings.api_service_url and settings.api_internal_token:
        base = f"{settings.api_service_url.rstrip('/')}/internal/v1/conversations/{cid}"
        headers = {"x-internal-token": settings.api_internal_token,
                   "x-user-id": payload.user_id, "x-tenant-id": payload.tenant_id}
        async with httpx.AsyncClient(headers=headers, timeout=5, trust_env=False) as client:
            try:
                stats = (await client.get(base + "/stats")).raise_for_status().json()
                overview.update(turn_count=stats.get("turn_count"), last_turn_at=stats.get("last_message_at"))
                history = (await client.get(base + "/history", params={"limit": 100})).raise_for_status().json()
                overview["discussed_stocks"] = user_stock_mentions(history.get("items") or [])
                overview["stock_mention_scan_complete"] = "items" in history and not history.get("has_more")
            except (httpx.HTTPError, ValueError):
                logger.warning("会话统计或历史暂不可用")
    return overview

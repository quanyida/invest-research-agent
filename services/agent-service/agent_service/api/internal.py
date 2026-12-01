"""Agent Service 内部 HTTP API。

API Service 只能通过这里创建 run、查询状态/结果、订阅事件，不再直接读写
``chat_runs`` / ``session_events``。只绑定内网地址，用 ``X-Internal-Token`` 鉴权。
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError

from agent_service.infrastructure.queue import run_queue
from agent_service.memory.agent_state_store import mark_dirty_in_session
from agent_service.memory.memory_items import invalidate_conversation_items
from agent_service.sse.gateway import _replay_run, _resolve_cursor
from agent_service.core.config import get_settings
from agent_service.infrastructure.database.session import agent_tenant_scope as tenant_scope
from packages.contracts import (
    EvidenceList,
    EvidenceRecord,
    MemoryInvalidateRequest,
    MemoryInvalidateResponse,
    RunCreateRequest,
    RunCreateResponse,
    RunInfo,
    RunResult,
)

router = APIRouter(prefix="/internal/v1", tags=["internal"])

logger = logging.getLogger(__name__)

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}

def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"code": "UNAUTHORIZED", "message": "内部鉴权失败"},
    )

def _bad_scope() -> HTTPException:
    return HTTPException(
        status_code=400,
        detail={"code": "BAD_SCOPE", "message": "缺少或非法的租户/用户标识"},
    )

def _scope(request: Request) -> tuple[uuid.UUID, uuid.UUID]:
    token = request.headers.get("x-internal-token") or ""
    expected = get_settings().agent_internal_token
    if not token or not secrets.compare_digest(token, expected):
        raise _unauthorized()
    try:
        tenant_id = uuid.UUID(str(request.headers.get("x-tenant-id")))
        user_id = uuid.UUID(str(request.headers.get("x-user-id")))
    except (TypeError, ValueError):
        raise _bad_scope() from None
    return tenant_id, user_id

def _assert_body_scope(
    header_scope: tuple[uuid.UUID, uuid.UUID],
    payload: RunCreateRequest,
) -> None:
    if header_scope != (payload.tenant_id, payload.user_id):
        raise HTTPException(
            status_code=403,
            detail={"code": "SCOPE_MISMATCH", "message": "租户/用户标识与请求体不一致"},
        )

def _is_one_active(exc: IntegrityError) -> bool:
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    name = getattr(diag, "constraint_name", None) if diag is not None else None
    if name:
        return str(name) == "chat_runs_one_active"
    return "chat_runs_one_active" in str(exc)


def _assert_creation_allowed(payload: RunCreateRequest) -> None:
    latest = run_queue.run_for_message(
        payload.tenant_id, payload.user_id, payload.message_id
    )
    latest_status = str(latest["status"]) if latest is not None else None
    allowed = (
        (payload.creation_reason == "new_turn" and latest is None)
        or (
            payload.creation_reason == "user_retry"
            and latest_status in {"failed", "error", "cancelled"}
        )
        or (
            payload.creation_reason == "regenerate"
            and latest_status in {"done", "degraded"}
        )
    )
    if not allowed:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "RUN_CREATION_NOT_ALLOWED",
                "message": "当前状态不允许新建任务",
            },
        )


def _run_info(row: dict[str, Any]) -> RunInfo:
    return RunInfo(
        run_id=row["id"],
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        conversation_id=row["conversation_id"],
        message_id=row["message_id"],
        request_id=row["request_id"],
        run_type=str(row["run_type"] or "research"),
        status=str(row["status"]),
        attempt=int(row["attempt"] or 0),
        error_code=row.get("error_code"),
        error_message=row.get("error_message"),
    )

def _create_run(
    request: Request,
    payload: RunCreateRequest,
    run_type: str,
) -> RunCreateResponse:
    scope = _scope(request)
    _assert_body_scope(scope, payload)

    idempotency_key = request.headers.get("idempotency-key")
    if idempotency_key and idempotency_key != str(payload.request_id):
        raise HTTPException(
            status_code=400,
            detail={"code": "IDEMPOTENCY_MISMATCH", "message": "幂等键与 request_id 不一致"},
        )

    existing = run_queue.run_for_request(
        payload.tenant_id, payload.user_id, payload.request_id
    )
    if existing is not None:
        return RunCreateResponse(
            message_id=existing["message_id"],
            status=str(existing["status"]),
            idempotent=True,
        )

    _assert_creation_allowed(payload)

    try:
        with tenant_scope(payload.tenant_id, payload.user_id) as db:
            run_queue.enqueue(
                db,
                tenant_id=payload.tenant_id,
                user_id=payload.user_id,
                conversation_id=payload.conversation_id,
                message_id=payload.message_id,
                request_id=payload.request_id,
                run_type=run_type,
                question=payload.question,
                turn=payload.turn,
            )
    except IntegrityError as exc:
        if _is_one_active(exc):
            raise HTTPException(
                status_code=409,
                detail={"code": "CONVERSATION_BUSY", "message": "该会话上一条回答仍在生成"},
            ) from exc
        raise HTTPException(
            status_code=409,
            detail={"code": "CONFLICT", "message": "任务创建冲突"},
        ) from exc

    return RunCreateResponse(
        message_id=payload.message_id,
        status="queued",
        idempotent=False,
    )

@router.post("/chat-runs", response_model=RunCreateResponse)
def create_chat_run(payload: RunCreateRequest, request: Request) -> RunCreateResponse:
    return _create_run(request, payload, "chat")

@router.post("/research-runs", response_model=RunCreateResponse)
def create_research_run(payload: RunCreateRequest, request: Request) -> RunCreateResponse:
    return _create_run(request, payload, "research")

@router.post(
    "/conversations/{conversation_id}/memory/invalidate",
    response_model=MemoryInvalidateResponse,
)
def invalidate_conversation_memory(
    conversation_id: uuid.UUID,
    payload: MemoryInvalidateRequest,
    request: Request,
) -> MemoryInvalidateResponse:
    """将 AgentState 与结构化条目在同一事务内标记失效。"""
    tenant_id, user_id = _scope(request)
    try:
        with tenant_scope(tenant_id, user_id) as db:
            agent_state_invalidated = mark_dirty_in_session(
                db,
                tenant_id,
                user_id,
                conversation_id,
                payload.reason,
            )
            if not agent_state_invalidated:
                raise RuntimeError("agent state could not be marked DIRTY")
            items_invalidated = invalidate_conversation_items(
                db,
                conversation_id,
                payload.reason,
            )
    except Exception as exc:
        logger.error(
            "memory invalidation failed conversation=%s reason=%s error=%s",
            conversation_id,
            payload.reason,
            type(exc).__name__,
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "code": "MEMORY_INVALIDATION_FAILED",
                "message": "记忆失效失败，请稍后重试",
            },
        ) from exc
    return MemoryInvalidateResponse(
        agent_state_invalidated=agent_state_invalidated,
        items_invalidated=items_invalidated,
    )
@router.get("/evidence", response_model=EvidenceList)
def list_evidence(request: Request, message_ids: str = Query(default="")) -> EvidenceList:
    """按 message_id 批量返回证据；message_ids 为逗号分隔的 UUID。"""
    tenant_id, user_id = _scope(request)
    ids: list[uuid.UUID] = []
    for raw in message_ids.split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            ids.append(uuid.UUID(raw))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail={"code": "BAD_MESSAGE_ID", "message": "message_ids 含非法 UUID"},
            ) from None
    rows = run_queue.read_evidence_for_messages(tenant_id, user_id, ids)
    return EvidenceList(items=[EvidenceRecord.model_validate(row) for row in rows])
@router.get("/runs/by-message/{message_id}", response_model=RunInfo)
def get_run_for_message(message_id: uuid.UUID, request: Request) -> RunInfo:
    tenant_id, user_id = _scope(request)
    row = run_queue.run_for_message(tenant_id, user_id, message_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "任务不存在"},
        )
    return _run_info(row)

def _result(row: dict[str, Any]) -> RunResult:
    """结果行未就绪时保留 run 状态，API 不能把空回答当作完成。"""
    run_status = str(row["run_status"])
    result_status = row.get("result_status")
    result_ready = result_status is not None
    status = str(result_status or run_status)
    error = None
    if status in {"failed", "cancelled", "error"}:
        error = {
            "code": row.get("result_error_code")
            or row.get("run_error_code")
            or "RUN_FAILED",
            "message": row.get("result_error_message")
            or row.get("run_error_message")
            or "",
        }

    usage = row.get("usage") if isinstance(row.get("usage"), dict) else {}
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    turn = row.get("result_turn")
    if turn is None:
        turn = row.get("run_turn")
    return RunResult(
        run_id=row["id"],
        status=status,
        answer=str(row.get("answer") or "") if result_ready else "",
        message_id=row["message_id"],
        request_id=row["request_id"],
        run_type=str(row["run_type"] or "research"),
        usage=dict(usage),
        meta=dict(meta),
        turn=int(turn) if turn is not None else None,
        artifact_id=row.get("artifact_id"),
        error=error,
        result_ready=result_ready,
    )

@router.get("/runs/by-message/{message_id}/result", response_model=RunResult)
def get_result_for_message(message_id: uuid.UUID, request: Request) -> RunResult:
    tenant_id, user_id = _scope(request)
    row = run_queue.load_result_for_message(tenant_id, user_id, message_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "任务不存在"},
        )
    return _result(row)

@router.get("/runs/by-message/{message_id}/events")
async def run_events_for_message(
    message_id: uuid.UUID,
    request: Request,
    after_seq: int = Query(default=0, ge=0),
) -> StreamingResponse:
    tenant_id, user_id = _scope(request)
    cursor = _resolve_cursor(after_seq, request)
    run = await asyncio.to_thread(run_queue.run_for_message, tenant_id, user_id, message_id)
    if run is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "任务不存在"},
        )
    return StreamingResponse(
        _replay_run(tenant_id, user_id, run, cursor),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
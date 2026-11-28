"""Agent Service 内部 HTTP API。

API Service 只能通过这里创建 run、查询状态/结果、订阅事件，不再直接读写
``chat_runs`` / ``session_events``。只绑定内网地址，用 ``X-Internal-Token`` 鉴权。
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError

from app.agent import run_queue
from app.config import get_settings
from app.db import agent_tenant_scope as tenant_scope
from packages.contracts import (
    EvidenceList,
    EvidenceRecord,
    RunCreateRequest,
    RunCreateResponse,
    RunInfo,
    RunResult,
    format_sse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal/v1", tags=["internal"])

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

def _run_info(row: dict[str, Any]) -> RunInfo:
    return RunInfo(
        run_id=row["id"],
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        conversation_id=row["conversation_id"],
        message_id=row["message_id"],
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
            run_id=existing["id"],
            message_id=existing["message_id"],
            status=str(existing["status"]),
            idempotent=True,
        )

    try:
        with tenant_scope(payload.tenant_id, payload.user_id) as db:
            run_id = run_queue.enqueue(
                db,
                tenant_id=payload.tenant_id,
                user_id=payload.user_id,
                conversation_id=payload.conversation_id,
                message_id=payload.message_id,
                request_id=payload.request_id,
                run_type=run_type,
                run_id=payload.run_id,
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
        run_id=run_id,
        message_id=payload.message_id,
        status="queued",
        idempotent=run_id != payload.run_id,
    )

@router.post("/chat-runs", response_model=RunCreateResponse)
def create_chat_run(payload: RunCreateRequest, request: Request) -> RunCreateResponse:
    return _create_run(request, payload, "chat")

@router.post("/research-runs", response_model=RunCreateResponse)
def create_research_run(payload: RunCreateRequest, request: Request) -> RunCreateResponse:
    return _create_run(request, payload, "research")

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

@router.get("/runs/{run_id}", response_model=RunInfo)
def get_run(run_id: uuid.UUID, request: Request) -> RunInfo:
    tenant_id, user_id = _scope(request)
    row = run_queue.load_run(tenant_id, user_id, run_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "任务不存在"},
        )
    return _run_info(row)

@router.get("/runs/{run_id}/result", response_model=RunResult)
def get_result(run_id: uuid.UUID, request: Request) -> RunResult:
    """取回一个 run 的最终结果。

    ``result_ready`` 为 False 时表示 run 已达终态但 ``run_results`` 尚未写入，
    API 侧不能据此把消息置为完成；失败状态仍从 ``chat_runs`` 带回，便于补偿。
    """
    tenant_id, user_id = _scope(request)
    row = run_queue.load_result(tenant_id, user_id, run_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "任务不存在"},
        )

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
        run_type=str(row["run_type"] or "research"),
        usage=dict(usage),
        meta=dict(meta),
        turn=int(turn) if turn is not None else None,
        artifact_id=row.get("artifact_id"),
        error=error,
        result_ready=result_ready,
    )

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
            events = await asyncio.to_thread(
                run_queue.read_events_by_run, tenant_id, user_id, run_id, cursor
            )
            for item in events:
                cursor = item["id"]
                yield format_sse(item["event"], item["data"], cursor)
                if item["event"] in terminal:
                    return
            yield format_sse(
                "done", {"status": state, "run_id": str(run_id)}
            )
            return

        now = time.monotonic()
        if now >= deadline:
            logger.info("run tail timeout for %s at cursor %s", run_id, cursor)
            return
        if now - last_keepalive >= 10:
            last_keepalive = now
            yield ": keepalive\n\n"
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

@router.get("/runs/{run_id}/events")
async def run_events(
    run_id: uuid.UUID,
    request: Request,
    after_seq: int = Query(default=0, ge=0),
) -> StreamingResponse:
    tenant_id, user_id = _scope(request)
    cursor = _resolve_cursor(after_seq, request)
    run = await asyncio.to_thread(run_queue.load_run, tenant_id, user_id, run_id)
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
from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from api_service.api.dependencies import check_origin, require_principal
from api_service.application.services.result_reconciliation import reconcile_message
from api_service.application.services.submission_recovery import (
    mark_submission_delivered,
    mark_submission_unknown,
    recover_submission,
)
from api_service.clients.agent_client import (
    AgentServiceError,
    AgentServiceUnavailable,
    get_agent_client,
)
from api_service.core.config import get_settings
from api_service.infrastructure.database.session import api_tenant_scope as tenant_scope
from api_service.infrastructure.database.models import Conversation, Message, UsageDaily
from api_service.domain.message_status import apply_failed_status
from packages.contracts import RunCreateRequest, format_sse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["chat"])

class ChatBody(BaseModel):
    conversation_id: uuid.UUID | None = None
    client_request_id: str | None = Field(default=None, max_length=128)
    message: str = Field(min_length=1, max_length=2000)

_request_windows: dict[uuid.UUID, deque[float]] = defaultdict(deque)
_request_lock = threading.Lock()

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}

def _check_rate(user_id: uuid.UUID) -> None:
    now = time.monotonic()
    with _request_lock:
        window = _request_windows[user_id]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= 20:
            raise HTTPException(
                status_code=429,
                detail={"code": "RATE_LIMITED", "message": "请求过于频繁，请稍后再试"},
                headers={"Retry-After": "60"},
            )
        window.append(now)

def _check_daily_quota(db: Any, user_id: uuid.UUID) -> None:
    row = db.scalar(
        select(UsageDaily).where(
            UsageDaily.user_id == user_id,
            UsageDaily.day == date.today(),
        )
    )
    if row is not None and row.questions >= 50:
        raise HTTPException(status_code=429, detail={"code": "DAILY_QUESTION_LIMIT", "message": "今日提问次数已达上限（50）"})
    if row is not None and row.tool_calls >= 400:
        raise HTTPException(status_code=429, detail={"code": "DAILY_LIMIT_REACHED", "message": "今日用量已达上限，请明天再试"})

def _sse(event: str, data: dict[str, Any], event_id: int | None = None) -> str:
    return format_sse(event, data, event_id)

def _busy_error() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"code": "CONVERSATION_BUSY", "message": "该会话上一条回答仍在生成，请稍候再问"},
    )

@dataclass
class PreparedTurn:
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    turn: int
    run_id: uuid.UUID | None = None
    user_message_id: uuid.UUID | None = None
    request_id: uuid.UUID | None = None
    status: str = "queued"
    idempotent: bool = False
    submission_status: str = "delivered"


def _response_payload(prepared: PreparedTurn) -> dict[str, Any]:
    run_id = str(prepared.run_id) if prepared.run_id else None
    return {
        "conversation_id": str(prepared.conversation_id),
        "user_message_id": str(prepared.user_message_id) if prepared.user_message_id else None,
        "message_id": str(prepared.message_id),
        "request_id": str(prepared.request_id) if prepared.request_id else None,
        "run_id": run_id,
        "status": prepared.status,
        "idempotent": prepared.idempotent,
        "submission_status": prepared.submission_status,
        "stream_url": f"/api/v1/runs/{run_id}/events" if run_id else None,
    }


def _existing_turn(db: Any, principal: Any, client_request_id: str) -> PreparedTurn | None:
    user_message = db.scalar(
        select(Message).where(
            Message.tenant_id == principal.tenant_id,
            Message.user_id == principal.user_id,
            Message.client_request_id == client_request_id,
            Message.role == "user",
        ).limit(1)
    )
    if user_message is None:
        return None
    assistant = db.scalar(
        select(Message).where(
            Message.tenant_id == principal.tenant_id,
            Message.user_id == principal.user_id,
            Message.request_id == user_message.request_id,
            Message.role == "assistant",
        ).limit(1)
    )
    if assistant is None:
        assistant = db.scalar(
            select(Message).where(
                Message.tenant_id == principal.tenant_id,
                Message.user_id == principal.user_id,
                Message.meta["user_message_id"].astext == str(user_message.id),
                Message.role == "assistant",
            ).order_by(Message.created_at.desc()).limit(1)
        )
    if assistant is None:
        return None
    meta = assistant.meta if isinstance(assistant.meta, dict) else {}
    return PreparedTurn(
        conversation_id=assistant.conversation_id,
        message_id=assistant.id,
        turn=int(meta.get("turn") or 1),
        run_id=uuid.UUID(str(meta["run_id"])) if meta.get("run_id") else None,
        user_message_id=user_message.id,
        request_id=assistant.request_id,
        status=assistant.status,
        idempotent=True,
        submission_status=getattr(assistant, "submission_status", None) or "delivered",
    )


def _question_of(body: ChatBody) -> str:
    question = body.message.strip()
    if not question:
        raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST", "message": "问题不能为空"})
    return question
def _prepare_turn(
    db: Any,
    principal: Any,
    body: ChatBody,
    question: str,
    request_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    run_id: uuid.UUID,
    run_type: str = "research",
) -> PreparedTurn:
    """只写 API 侧 user/assistant 两条消息，任务投递交给 AgentClient。

    run 创建在 Agent Service 内完成，无法与本地消息共享事务；因此先查本地
    活跃消息挡住绝大多数并发，再由 Agent 侧的 ``chat_runs_one_active``
    兜住跨进程竞态。
    """
    if body.client_request_id:
        existing = _existing_turn(db, principal, body.client_request_id)
        if existing is not None:
            return existing

    _check_daily_quota(db, principal.user_id)

    if body.conversation_id is None:
        conversation = Conversation(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            title=question[:36],
        )
        db.add(conversation)
        db.flush()
    else:
        conversation = db.scalar(
            select(Conversation).where(
                Conversation.id == body.conversation_id,
                Conversation.deleted_at.is_(None),
            )
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "会话不存在"})
        if conversation.title in {"", "新会话"}:
            conversation.title = question[:36]

    assistant_count = db.scalar(
        select(func.count(Message.id)).where(
            Message.conversation_id == conversation.id,
            Message.role == "assistant",
        )
    )
    turn = int(assistant_count or 0) + 1

    busy = db.scalar(
        select(func.count(Message.id)).where(
            Message.conversation_id == conversation.id,
            Message.role == "assistant",
            Message.status.in_(["queued", "running"]),
        )
    )
    if busy:
        raise _busy_error()

    created_at = datetime.now(timezone.utc)
    user_message_id = uuid.uuid4()
    db.add(
        Message(
            id=user_message_id,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            conversation_id=conversation.id,
            request_id=request_id,
            client_request_id=body.client_request_id,
            role="user",
            content=question,
            status="done",
            meta={},
            created_at=created_at,
        )
    )
    assistant_message = Message(
        id=message_id,
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        conversation_id=conversation.id,
        request_id=request_id,
        client_request_id=None,
        role="assistant",
        content="",
        status="queued",
        submission_status="pending",
        meta={
            "run_id": str(run_id),
            "run_type": run_type,
            "queued": True,
            "user_message_id": str(user_message_id),
        },
        created_at=created_at + timedelta(microseconds=1),
    )
    db.add(assistant_message)
    conversation.updated_at = created_at
    db.flush()
    return PreparedTurn(
        conversation_id=conversation.id,
        message_id=message_id,
        turn=turn,
        run_id=run_id,
        user_message_id=user_message_id,
        request_id=request_id,
        submission_status="pending",
    )


def _mark_failed(
    principal: Any,
    message_id: uuid.UUID,
    status: str,
    code: str,
    message: str,
) -> None:
    """Best-effort: Agent 不可用时也要让本地消息停在一个确定状态。"""
    try:
        with tenant_scope(principal.tenant_id, principal.user_id) as db:
            row = db.scalar(select(Message).where(Message.id == message_id))
            apply_failed_status(row, status, code, message)
    except Exception:
        logger.exception("failed to mark message %s as %s", message_id, code)


def _update_run_id(principal: Any, message_id: uuid.UUID, run_id: uuid.UUID, run_type: str) -> None:
    try:
        with tenant_scope(principal.tenant_id, principal.user_id) as db:
            row = db.scalar(select(Message).where(Message.id == message_id))
            if row is None:
                return
            previous = row.meta if isinstance(row.meta, dict) else {}
            row.meta = {
                **previous,
                "run_id": str(run_id),
                "run_type": run_type,
                "queued": True,
            }
    except Exception:
        logger.exception("failed to update run_id on message %s", message_id)

def _start_turn(
    principal: Any,
    body: ChatBody,
    question: str,
    *,
    run_type: str = "research",
) -> tuple[uuid.UUID, PreparedTurn]:
    """先写本地两条消息，再让 Agent Service 建 run。

    跨服务没有共享事务：本地先落库保证用户问题不丢；Agent 侧失败时把
    助手消息标成失败，用户仍能在历史里看到这次提问。
    """
    request_id = uuid.uuid4()
    message_id = uuid.uuid4()
    run_id = uuid.uuid4()
    try:
        with tenant_scope(principal.tenant_id, principal.user_id) as db:
            prepared = _prepare_turn(
                db,
                principal,
                body,
                question,
                request_id,
                message_id,
                run_id=run_id,
                run_type=run_type,
            )
    except IntegrityError as exc:
        if not body.client_request_id or "messages_client_request_uidx" not in str(exc):
            raise
        with tenant_scope(principal.tenant_id, principal.user_id) as db:
            prepared = _existing_turn(db, principal, body.client_request_id)
        if prepared is None:
            raise HTTPException(
                status_code=409,
                detail={"code": "DUPLICATE_REQUEST", "message": "该请求已提交过"},
            ) from exc

    if prepared.idempotent:
        if prepared.submission_status in {"pending", "unknown"} and recover_submission(
            principal.tenant_id, principal.user_id, prepared.message_id
        ):
            prepared.submission_status = "delivered"
        return prepared.request_id, prepared

    payload = RunCreateRequest(
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        conversation_id=prepared.conversation_id,
        message_id=prepared.message_id,
        request_id=request_id,
        run_id=run_id,
        question=question,
        turn=prepared.turn,
        client_request_id=body.client_request_id,
    )
    prepared = _deliver_turn(principal, prepared, payload, run_type)
    return request_id, prepared


def _deliver_turn(
    principal: Any,
    prepared: PreparedTurn,
    payload: RunCreateRequest,
    run_type: str,
) -> PreparedTurn:
    try:
        response = get_agent_client().create_run(run_type, payload)
    except AgentServiceUnavailable as exc:
        prepared.submission_status = "unknown"
        mark_submission_unknown(
            principal.tenant_id,
            principal.user_id,
            prepared.message_id,
            exc.message,
        )
        return prepared
    except AgentServiceError as exc:
        if exc.status_code >= 500 or exc.status_code == 408:
            prepared.submission_status = "unknown"
            mark_submission_unknown(
                principal.tenant_id,
                principal.user_id,
                prepared.message_id,
                exc.message,
            )
            return prepared
        if exc.code == "CONVERSATION_BUSY":
            _mark_failed(
                principal,
                prepared.message_id,
                "failed",
                "CONVERSATION_BUSY",
                "该会话上一条回答仍在生成，请稍候再问",
            )
            raise _busy_error() from exc
        _mark_failed(
            principal,
            prepared.message_id,
            "failed",
            exc.code or "QUEUE_FAILED",
            exc.message or "任务创建失败",
        )
        status_code = exc.status_code if 400 <= exc.status_code < 500 else 502
        raise HTTPException(
            status_code=status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    prepared.submission_status = "delivered"
    if response.run_id != prepared.run_id:
        _update_run_id(principal, prepared.message_id, response.run_id, run_type)
        prepared = PreparedTurn(
            conversation_id=prepared.conversation_id,
            message_id=prepared.message_id,
            turn=prepared.turn,
            run_id=response.run_id,
            user_message_id=prepared.user_message_id,
            request_id=prepared.request_id,
            idempotent=prepared.idempotent,
            submission_status="delivered",
        )
    mark_submission_delivered(principal.tenant_id, principal.user_id, prepared.message_id)
    return prepared


def _prepare_retry(
    db: Any,
    principal: Any,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    message: Any | None = None,
) -> tuple[PreparedTurn, RunCreateRequest]:
    if message is None:
        message = db.scalar(
            select(Message).where(
                Message.tenant_id == principal.tenant_id,
                Message.user_id == principal.user_id,
                Message.id == message_id,
                Message.role == "assistant",
            ).with_for_update()
        )
    if message is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "消息不存在"})
    if message.status in {"queued", "running"}:
        raise HTTPException(status_code=409, detail={"code": "RUN_ACTIVE", "message": "任务仍在执行"})
    if message.status not in {"failed", "error", "cancelled"}:
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "当前消息不可重试"})

    meta = message.meta if isinstance(message.meta, dict) else {}
    user_message_id = meta.get("user_message_id")
    if not user_message_id:
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "原始提问不存在"})
    user_message = db.scalar(
        select(Message).where(
            Message.tenant_id == principal.tenant_id,
            Message.user_id == principal.user_id,
            Message.id == uuid.UUID(str(user_message_id)),
            Message.role == "user",
        )
    )
    if user_message is None:
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "原始提问不存在"})

    run_type = str(meta.get("run_type") or "chat")
    turn = int(meta.get("turn") or 1)
    message.request_id = request_id
    message.status = "queued"
    message.content = ""
    message.submission_status = "pending"
    message.submission_attempts = 0
    message.submission_last_error = None
    message.submission_next_retry_at = None
    message.meta = {
        **meta,
        "run_id": str(run_id),
        "run_type": run_type,
        "turn": turn,
        "queued": True,
        "previous_run_id": meta.get("run_id"),
        "retry_count": int(meta.get("retry_count") or 0) + 1,
    }
    message.meta.pop("error", None)
    message.updated_at = datetime.now(timezone.utc)
    prepared = PreparedTurn(
        conversation_id=message.conversation_id,
        message_id=message.id,
        turn=turn,
        run_id=run_id,
        user_message_id=user_message.id,
        request_id=request_id,
        submission_status="pending",
    )
    payload = RunCreateRequest(
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        conversation_id=message.conversation_id,
        message_id=message.id,
        request_id=request_id,
        run_id=run_id,
        question=user_message.content,
        turn=turn,
        client_request_id=user_message.client_request_id,
    )
    return prepared, payload


def _resolve_cursor(after: int, request: Request) -> int:
    """游标取 ?after 与 Last-Event-ID 的较大值。"""
    cursor = max(0, int(after))
    last_event_id = request.headers.get("last-event-id")
    if last_event_id:
        try:
            cursor = max(cursor, int(last_event_id))
        except ValueError:
            pass
    return cursor


async def _replay_run(
    principal: Any,
    run_id: uuid.UUID,
    cursor: int,
) -> AsyncIterator[str]:
    """把 Agent 内部 SSE 按原顺序代理给前端。"""
    client = get_agent_client()
    try:
        async for event in client.stream_events(
            principal.tenant_id,
            principal.user_id,
            run_id,
            after_seq=cursor,
        ):
            yield format_sse(event.event, event.data, event.id)
    except AgentServiceError as exc:
        logger.warning("agent event stream for %s failed: %s", run_id, exc)
        yield _sse("error", {"code": exc.code, "message": exc.message})


async def _reconcile_run_result(principal: Any, prepared: PreparedTurn) -> None:
    """best-effort：回填失败不能让 SSE 转发报错。"""
    try:
        await asyncio.to_thread(
            reconcile_message,
            principal.tenant_id,
            principal.user_id,
            prepared.message_id,
        )
    except Exception:
        logger.exception("failed to reconcile message %s", prepared.message_id)

async def _watch_run(
    principal: Any,
    prepared: PreparedTurn,
    detach_seconds: float,
) -> AsyncIterator[str]:
    """观战一条刚创建的 run；超过阈值就断开，让前端改走回放。"""
    if prepared.run_id is None:
        yield _sse("error", {"code": "QUEUE_FAILED", "message": "任务创建失败"})
        return
    if prepared.submission_status in {"pending", "unknown"}:
        recovered = await asyncio.to_thread(
            recover_submission,
            principal.tenant_id,
            principal.user_id,
            prepared.message_id,
        )
        if not recovered:
            yield _sse(
                "error",
                {
                    "code": "SUBMISSION_UNKNOWN",
                    "message": "任务投递结果尚未确认，后台将自动恢复",
                    "retryable": True,
                },
            )
            return
        prepared.submission_status = "delivered"

    try:
        run = await asyncio.to_thread(
            get_agent_client().get_run,
            principal.tenant_id,
            principal.user_id,
            prepared.run_id,
        )
    except AgentServiceError as exc:
        yield _sse("error", {"code": exc.code, "message": exc.message})
        return
    if run is None:
        yield _sse("error", {"code": "RUN_NOT_FOUND", "message": "任务不存在"})
        return

    started = time.monotonic()
    last_seq = 0
    detached = False
    async for chunk in _replay_run(principal, prepared.run_id, 0):
        # 跟踪最后事件 id，断流时告诉前端从哪续
        if chunk.startswith("id: "):
            head = chunk.split("\n", 1)[0][4:]
            if head.isdigit():
                last_seq = int(head)
        yield chunk
        if time.monotonic() - started > detach_seconds:
            detached = True
            break
    # 流结束时把 Agent 的结果回填一次；客户端提前断开时由定时对账兜底。
    await _reconcile_run_result(principal, prepared)
    if detached:
        yield _sse(
            "run_detached",
            {
                "run_id": str(prepared.run_id),
                "last_seq": last_seq,
                "stream_url": f"/api/v1/runs/{prepared.run_id}/events",
            },
        )


@router.post("/chat")
def chat(body: ChatBody, request: Request) -> StreamingResponse:
    check_origin(request)
    principal = require_principal(request)
    question = _question_of(body)
    _check_rate(principal.user_id)

    _, prepared = _start_turn(principal, body, question, run_type="chat")

    settings = get_settings()
    return StreamingResponse(
        _watch_run(principal, prepared, settings.chat_detach_seconds),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.post("/research")
def research(body: ChatBody, request: Request) -> dict[str, Any]:
    """深度研究：写库并通知 Agent 后立即返回 run_id，进度走回放流。"""
    check_origin(request)
    principal = require_principal(request)
    question = _question_of(body)
    _check_rate(principal.user_id)

    _, prepared = _start_turn(principal, body, question, run_type="research")
    return _response_payload(prepared)


@router.post("/messages/{message_id}/retry", status_code=202)
def retry_message(message_id: uuid.UUID, request: Request) -> dict[str, Any]:
    check_origin(request)
    principal = require_principal(request)
    _check_rate(principal.user_id)
    request_id, run_id = uuid.uuid4(), uuid.uuid4()
    unknown = False
    with tenant_scope(principal.tenant_id, principal.user_id) as db:
        message = db.scalar(
            select(Message).where(
                Message.tenant_id == principal.tenant_id,
                Message.user_id == principal.user_id,
                Message.id == message_id,
                Message.role == "assistant",
            ).with_for_update()
        )
        if message is None:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "消息不存在"})
        unknown = message.submission_status in {"pending", "unknown"}
        run_type = str((message.meta or {}).get("run_type") or "chat")
        if not unknown:
            prepared, payload = _prepare_retry(
                db, principal, message_id, request_id, run_id, message=message
            )

    if unknown:
        recovered = recover_submission(principal.tenant_id, principal.user_id, message_id)
        with tenant_scope(principal.tenant_id, principal.user_id) as db:
            message = db.scalar(select(Message).where(Message.id == message_id))
            meta = message.meta if isinstance(message.meta, dict) else {}
            prepared = PreparedTurn(
                conversation_id=message.conversation_id,
                message_id=message.id,
                turn=int(meta.get("turn") or 1),
                run_id=uuid.UUID(str(meta["run_id"])) if meta.get("run_id") else None,
                user_message_id=uuid.UUID(str(meta["user_message_id"])) if meta.get("user_message_id") else None,
                request_id=message.request_id,
                status=message.status,
                idempotent=True,
                submission_status="delivered" if recovered else "unknown",
            )
    else:
        prepared = _deliver_turn(principal, prepared, payload, run_type)
    return _response_payload(prepared)


@router.get("/runs/{run_id}/events")
def run_events(
    run_id: uuid.UUID,
    request: Request,
    after_seq: int = Query(default=0, ge=0),
) -> StreamingResponse:
    """统一回放入口：普通聊天与深度研究共用。

    snapshot 折叠已经搬到 Agent 侧（历史 chat run 首帧只给最后一条快照），
    这里只负责鉴权与代理。
    """
    check_origin(request)
    principal = require_principal(request)
    cursor = _resolve_cursor(after_seq, request)
    try:
        run = get_agent_client().get_run(
            principal.tenant_id,
            principal.user_id,
            run_id,
        )
    except AgentServiceError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    if run is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "NOT_FOUND", "message": "任务不存在"},
        )
    return StreamingResponse(
        _replay_run(principal, run_id, cursor),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
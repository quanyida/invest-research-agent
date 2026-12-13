"""API Service 内部只读历史导出接口。

Memory Service 的抽取与 Dreaming 按 request_id 回读完整原文；
正常聊天请求不经过这里。鉴权复用 Agent Service 内部令牌，
接口和数据访问仍由 API Service 自己拥有。
"""
from __future__ import annotations

import secrets
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from api_service.core.config import get_settings
from api_service.infrastructure.database.session import api_tenant_scope as tenant_scope
from packages.contracts import HistoryMessage, HistoryPage

router = APIRouter(prefix="/internal/v1", tags=["internal"])

ROLE_RANK_SQL = "case when role = 'user' then 0 else 1 end"
DEFAULT_LIMIT = 200
MAX_LIMIT = 500
MAX_IDS = 100


class MessagesByIdsIn(BaseModel):
    """按 id 批量取原文。

    两条入口：``message_ids`` 是会话块里存的 message_ids，
    ``request_ids`` 是 ``memories.episode_id`` 存的一轮请求 id。两者可同时给，
    结果按时间序合并去重。
    """

    message_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_IDS)
    request_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_IDS)
    limit: int = Field(default=40, ge=1, le=MAX_LIMIT)

def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"code": "UNAUTHORIZED", "message": "内部鉴权失败"},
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
        raise HTTPException(
            status_code=400,
            detail={"code": "BAD_SCOPE", "message": "缺少或非法的租户/用户标识"},
        ) from None
    return tenant_id, user_id

def _turn_of(meta: Any) -> int | None:
    value = meta.get("turn") if isinstance(meta, dict) else None
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None

def _cursor_key(
    db: Any,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
) -> tuple[Any, int, uuid.UUID]:
    row = db.execute(
        text(
            "select created_at, " + ROLE_RANK_SQL + " as role_rank, id"
            "  from messages"
            " where id = :id and conversation_id = :conversation_id"
        ),
        {"id": message_id, "conversation_id": conversation_id},
    ).mappings().first()
    if row is None:
        raise HTTPException(
            status_code=400,
            detail={"code": "BAD_CURSOR", "message": "游标消息不属于该会话"},
        )
    return row["created_at"], int(row["role_rank"]), row["id"]

@router.get("/conversations/{conversation_id}/history", response_model=HistoryPage)
def conversation_history(
    conversation_id: uuid.UUID,
    request: Request,
    after_message_id: uuid.UUID | None = None,
    after_turn: int | None = None,
    exclude_request_id: uuid.UUID | None = None,
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
) -> HistoryPage:
    """按轮次或消息游标导出已完成的历史。

    ``after_turn`` 是记忆 Worker 的增量游标：只返回轮次严格大于它的消息。
    以轮次而不是消息为界，保证一轮的 user/assistant 要么一起返回、要么都
    不返回——分页边界不会落在一轮中间。``after_message_id`` 仍用于页内翻页。
    """
    tenant_id, user_id = _scope(request)
    with tenant_scope(tenant_id, user_id) as db:
        query = (
            "select id, role, content, status, meta, created_at, request_id"
            "  from messages"
            " where conversation_id = :conversation_id"
            "   and role in ('user', 'assistant')"
            "   and status in ('done', 'degraded')"
        )
        params: dict[str, Any] = {
            "conversation_id": conversation_id,
            "limit": int(limit) + 1,
        }
        if exclude_request_id is not None:
            query += " and request_id <> :exclude_request_id"
            params["exclude_request_id"] = exclude_request_id
        if after_turn is not None:
            query += (
                " and coalesce((meta ->> 'turn')::int, 0) > :after_turn"
            )
            params["after_turn"] = max(0, int(after_turn))
        if after_message_id is not None:
            created_at, role_rank, cursor_id = _cursor_key(
                db, conversation_id, after_message_id
            )
            query += (
                " and (created_at, " + ROLE_RANK_SQL + ", id)"
                " > (:cursor_at, :cursor_rank, :cursor_id)"
            )
            params.update(
                cursor_at=created_at,
                cursor_rank=int(role_rank),
                cursor_id=cursor_id,
            )
        query += (
            " order by created_at, " + ROLE_RANK_SQL + ", id"
            " limit :limit"
        )
        rows = db.execute(text(query), params).mappings().all()

    has_more = len(rows) > int(limit)
    page_rows = rows[: int(limit)]
    items = [
        HistoryMessage(
            message_id=row["id"],
            role=str(row["role"]),
            content=str(row["content"] or ""),
            status=str(row["status"]),
            turn=_turn_of(row["meta"]),
            created_at=row["created_at"],
            request_id=row.get("request_id"),
        )
        for row in page_rows
    ]
    return HistoryPage(
        items=items,
        next_after_message_id=items[-1].message_id if has_more and items else None,
        has_more=has_more,
    )


@router.post("/messages/by-ids")
def messages_by_ids(payload: MessagesByIdsIn, request: Request) -> dict[str, Any]:
    """按 id 批量取会话原文。

    两条入口各有来源：``message_ids`` 是轮次索引里的 message id，
    ``request_ids`` 是 V3 transcript_refs / memory_items_v3.source_request 的一轮请求 id。
    少了这个接口，模型拿到 message_ids 也只能看 200 字摘要，
    "用户追问原话"就没法核验。
    """
    tenant_id, user_id = _scope(request)
    if not payload.message_ids and not payload.request_ids:
        return {"count": 0, "items": []}

    clauses: list[str] = []
    params: dict[str, Any] = {"limit": int(payload.limit)}
    if payload.message_ids:
        clauses.append("id = any(cast(:message_ids as uuid[]))")
        params["message_ids"] = [str(item) for item in payload.message_ids]
    if payload.request_ids:
        clauses.append("request_id = any(cast(:request_ids as uuid[]))")
        params["request_ids"] = [str(item) for item in payload.request_ids]

    with tenant_scope(tenant_id, user_id) as db:
        rows = db.execute(
            text(
                "select id, role, content, status, meta, created_at, request_id"
                "  from messages"
                " where (" + " or ".join(clauses) + ")"
                "   and role in ('user', 'assistant')"
                "   and status in ('done', 'degraded')"
                " order by created_at, " + ROLE_RANK_SQL + ", id"
                " limit :limit"
            ),
            params,
        ).mappings().all()

    items = [
        {
            "id": str(row["id"]),
            "role": str(row["role"]),
            "content": str(row["content"] or ""),
            "turn": _turn_of(row["meta"]),
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "request_id": str(row["request_id"]) if row.get("request_id") else None,
        }
        for row in rows
    ]
    return {"count": len(items), "items": items}
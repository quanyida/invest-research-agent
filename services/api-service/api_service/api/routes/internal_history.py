"""API Service 内部只读历史导出接口。

Memory Service 的抽取与 Dreaming 按 request_id 回读完整原文；
正常聊天请求不经过这里。鉴权复用 Agent Service 内部令牌，
接口和数据访问仍由 API Service 自己拥有。
"""
from __future__ import annotations

import re
import secrets
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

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
    conversation_id: uuid.UUID | None = None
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

def _user_message_id(meta: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(meta.get("user_message_id"))) if isinstance(meta, dict) else None
    except ValueError:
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
            "   and status = 'done'"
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
            user_message_id=_user_message_id(row["meta"]),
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

    conversation_filter = ""
    if payload.conversation_id is not None:
        conversation_filter = " and conversation_id = :conversation_id"
        params["conversation_id"] = payload.conversation_id

    with tenant_scope(tenant_id, user_id) as db:
        rows = db.execute(
            text(
                "select id, role, content, status, meta, created_at, request_id"
                "  from messages"
                " where (" + " or ".join(clauses) + ")" + conversation_filter
                + "   and role in ('user', 'assistant')"
                "   and status = 'done'"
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


_TOKEN_SPLIT = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")


def _tokens(query: str) -> list[str]:
    """把问句切成检索词。整句 LIKE 几乎不可能命中，必须按词拆。"""
    out: list[str] = []
    for part in _TOKEN_SPLIT.split(query or ""):
        part = part.strip()
        if len(part) >= 2 and part not in out:
            out.append(part)
    return out[:8]


def _like_pattern(token: str) -> str:
    escaped = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _snippet(content: str, tokens: list[str], width: int = 80) -> str:
    body = content or ""
    low = body.lower()
    hits = [low.find(t.lower()) for t in tokens]
    hits = [h for h in hits if h >= 0]
    if not hits:
        return body[:width]
    pos = min(hits)
    start = max(0, pos - width // 3)
    prefix = "…" if start else ""
    suffix = "…" if start + width < len(body) else ""
    return prefix + body[start:start + width] + suffix


class MessagesSearchIn(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    conversation_id: uuid.UUID | None = None
    limit: int = Field(20, ge=1, le=100)


@router.post("/messages/search")
def messages_search(payload: MessagesSearchIn, request: Request) -> dict[str, Any]:
    """会话历史全文检索。

    记忆库只留引用，正文在这里。按词 OR 命中，再按命中词数与时间排在
    Python 侧做一次细排；返回 request_id，调用方要全文再走 by-ids。
    """
    tenant_id, user_id = _scope(request)
    tokens = _tokens(payload.query)
    if not tokens:
        return {"count": 0, "items": []}

    patterns = [_like_pattern(t) for t in tokens]
    clauses = " or ".join(
        f"content ilike :p{i} escape '\\'" for i in range(len(patterns))
    )
    params: dict[str, Any] = {f"p{i}": patterns[i] for i in range(len(patterns))}
    params["limit"] = min(MAX_LIMIT, max(1, int(payload.limit)) * 4)
    scope_clause = ""
    if payload.conversation_id is not None:
        scope_clause = " and conversation_id = cast(:conversation_id as uuid)"
        params["conversation_id"] = str(payload.conversation_id)

    with tenant_scope(tenant_id, user_id) as db:
        rows = db.execute(
            text(
                "select id, request_id, role, content, meta, created_at"
                "  from messages"
                " where (" + clauses + ")"
                + scope_clause +
                "   and role in ('user', 'assistant')"
                "   and status = 'done'"
                "   and request_id is not null"
                " order by created_at desc"
                " limit :limit"
            ),
            params,
        ).mappings().all()

    low_tokens = [t.lower() for t in tokens]
    ranked: list[tuple[int, Any, dict[str, Any]]] = []
    for row in rows:
        body = str(row["content"] or "")
        low = body.lower()
        hit_count = sum(1 for t in low_tokens if t in low)
        ranked.append((hit_count, row["created_at"], row))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)

    items: list[dict[str, Any]] = []
    for hit_count, _, row in ranked[: int(payload.limit)]:
        body = str(row["content"] or "")
        items.append(
            {
                "request_id": str(row["request_id"]),
                "role": str(row["role"]),
                "turn": _turn_of(row["meta"]),
                "snippet": _snippet(body, tokens),
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
                "matched_terms": hit_count,
            }
        )
    return {"count": len(items), "items": items}


@router.get("/conversations/{conversation_id}/stats")
def conversation_stats(conversation_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """会话轮次与时间跨度。

    记忆库不再保存任何会话索引（``transcript_refs`` 已删），轮次数只有这里
    算得出来：一轮一条 user 消息，按 ``request_id`` 去重。
    """
    tenant_id, user_id = _scope(request)
    with tenant_scope(tenant_id, user_id) as db:
        row = db.execute(
            text(
                "select count(distinct request_id) filter (where role = 'user') as turn_count,"
                "       count(*) as message_count,"
                "       min(created_at) as first_message_at,"
                "       max(created_at) as last_message_at"
                "  from messages"
                " where conversation_id = :conversation_id"
                "   and role in ('user', 'assistant')"
                "   and status = 'done'"
            ),
            {"conversation_id": conversation_id},
        ).mappings().first()

    if row is None:
        return {"turn_count": 0, "message_count": 0,
                "first_message_at": None, "last_message_at": None}
    return {
        "turn_count": int(row["turn_count"] or 0),
        "message_count": int(row["message_count"] or 0),
        "first_message_at": row["first_message_at"].isoformat() if row["first_message_at"] else None,
        "last_message_at": row["last_message_at"].isoformat() if row["last_message_at"] else None,
    }

MAX_CONVERSATION_MESSAGE_RESULTS = 20
MAX_CONVERSATION_MESSAGE_CHARS = 1200


class ConversationMessagesSearchIn(BaseModel):
    """Read one completed page scoped to the owner of the named conversation."""

    model_config = ConfigDict(extra="forbid")

    message_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_IDS)
    query: str | None = Field(default=None, max_length=300)
    limit: int = Field(default=10, ge=1, le=MAX_CONVERSATION_MESSAGE_RESULTS, strict=True)
    exclude_request_id: uuid.UUID | None = None
    after_message_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def check_selector(self):
        if self.query is not None:
            self.query = self.query.strip()
            if not self.query or chr(0) in self.query:
                raise ValueError("query must be a nonempty literal keyword")
        if bool(self.message_ids) == bool(self.query):
            raise ValueError("provide exactly one of message_ids or query")
        return self


def _search_error(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code})


@router.post("/conversations/{conversation_id}/messages/search")
def scoped_messages_search(
    conversation_id: uuid.UUID, payload: ConversationMessagesSearchIn, request: Request,
) -> dict[str, Any]:
    """Search original evidence without allowing model-chosen tenant or owner scope."""
    tenant_id, user_id = _scope(request)
    params = {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "conversation_id": conversation_id,
        "limit": payload.limit + 1,
        "width": MAX_CONVERSATION_MESSAGE_CHARS,
    }
    owner = ("tenant_id = :tenant_id and user_id = :user_id")
    where = (
        owner + " and conversation_id = :conversation_id"
        " and role in ('user', 'assistant') and status = 'done'"
    )
    offset = "1"
    if payload.message_ids:
        where += " and id = any(cast(:message_ids as uuid[]))"
        params["message_ids"] = list(dict.fromkeys(str(i) for i in payload.message_ids))
    else:
        # strpos is literal, so SQL wildcard characters in a user keyword are not operators.
        where += " and strpos(lower(content), lower(:query)) > 0"
        offset = "greatest(1, strpos(lower(content), lower(:query)) - :width / 4)"
        params["query"] = payload.query
    if payload.exclude_request_id:
        where += " and request_id <> :exclude_request_id"
        params["exclude_request_id"] = payload.exclude_request_id
    try:
        with tenant_scope(tenant_id, user_id) as db:
            owned = db.execute(
                text("select id from conversations where id = :conversation_id and " + owner), params
            ).mappings().first()
            if owned is None:
                # An unknown conversation and someone else's conversation are indistinguishable.
                raise _search_error(403, "forbidden")
            if payload.after_message_id:
                cursor = db.execute(
                    text("select id, created_at from messages where " + where + " and id = :after_message_id"),
                    {**params, "after_message_id": payload.after_message_id},
                ).mappings().first()
                if cursor is None:
                    raise _search_error(400, "invalid_argument")
                where += " and (created_at, id) < (:cursor_at, :cursor_id)"
                params.update(cursor_at=cursor["created_at"], cursor_id=cursor["id"])
            rows = db.execute(
                text(
                    "select id, role, request_id, meta, created_at,"
                    " char_length(content) as content_length, " + offset + " as excerpt_start,"
                    " substring(content from " + offset + " for :width) as content"
                    " from messages where " + where + " order by created_at desc, id desc limit :limit"
                ),
                params,
            ).mappings().all()
    except SQLAlchemyError:
        raise _search_error(503, "service_unavailable") from None

    items = []
    for row in rows[:payload.limit]:
        content = row["content"] or ""
        start = row["excerpt_start"] - 1
        mid = str(row["id"])
        items.append({
            "id": mid,
            "message_id": mid,
            "role": row["role"],
            "content": content,
            "content_offset": start,
            "content_truncated": bool(start or len(content) < row["content_length"]),
            "created_at": row["created_at"].isoformat(),
            "turn": _turn_of(row["meta"]),
            "request_id": str(row["request_id"]),
        })
    has_more = len(rows) > payload.limit
    reasons = (["limit"] if has_more else []) + (
        ["content_limit"] if any(x["content_truncated"] for x in items) else []
    )
    return {
        "status": "not_found" if not items else "truncated" if reasons else "ok",
        "count": len(items),
        "items": items,
        "truncated": bool(reasons),
        "truncation_reasons": reasons,
        "has_more": has_more,
        "next_after_message_id": items[-1]["id"] if has_more else None,
    }

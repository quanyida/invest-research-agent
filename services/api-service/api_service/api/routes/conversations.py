from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import case, select, text

from api_service.clients.agent_client import AgentServiceError, get_agent_client
from packages.citations import build_citation_support
from api_service.api.dependencies import check_origin, require_principal
from api_service.infrastructure.database.session import api_tenant_scope as tenant_scope
from api_service.infrastructure.database.models import Conversation, Message
from packages.source_meta.channels import resolve_channel
from packages.source_meta.source_identity import SOURCE_FIELDS, public_platform_source_links
from packages.source_meta.source_registry import apply_source_naming

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


class CreateConversationBody(BaseModel):
    title: str | None = Field(default=None, max_length=120)


def _conversation_payload(row: Conversation) -> dict:
    return {
        "id": str(row.id),
        "title": row.title,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _public_meta(meta: Any) -> dict:
    if not isinstance(meta, dict):
        return {}
    return {
        key: value
        for key, value in meta.items()
        if key not in {"run_id", "previous_run_id"}
    }


def _last_message_payload(row: Any) -> dict | None:
    """会话列表用的最新消息摘要。

    比 _message_payload 轻：不含证据、不查 citation_support，正文截断到 80 字。
    """
    if row is None:
        return None
    content = str(row["content"] or "")
    meta = _public_meta(row["meta"])
    meta.pop("research_progress", None)
    return {
        "id": str(row["id"]),
        "status": row["status"],
        "preview": content[:80],
        "created_at": row["created_at"].isoformat(),
        "meta": meta,
    }


def _message_turn(row: Message) -> int | None:
    meta = row.meta if isinstance(row.meta, dict) else {}
    try:
        turn = int(meta.get("turn"))
    except (TypeError, ValueError):
        return None
    return turn if turn > 0 else None

def _field(row: Any, name: str, default: Any = None) -> Any:
    """证据既可能是 ORM 行（测试），也可能是内部 API 返回的 dict。"""
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)

def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)

def _evidence_payload(row: Any, turn: int | None = None) -> dict:
    tool = _field(row, "tool", "")
    channel = resolve_channel(_field(row, "channel", ""))
    payload = _field(row, "payload") or {}
    if not isinstance(payload, dict):
        payload = {}
    source_kind = str(
        _field(row, "source_kind", "")
        or payload.get("source_kind")
        or channel.kind
    )
    source_kind_label = str(
        _field(row, "source_kind_label", "")
        or payload.get("source_kind_label")
        or channel.kind_label
    )
    source_id = str(_field(row, "source_id", "") or payload.get("source_id") or "")
    source_key = str(_field(row, "source_key", "") or payload.get("source_key") or "")
    source_name = str(_field(row, "source_name", "") or payload.get("source_name") or "")
    seq = _field(row, "seq")
    evidence_payload = {
        "id": str(_field(row, "id")),
        "citation_id": f"E{turn}-{seq}" if turn is not None else None,
        "seq": seq,
        "tool": tool,
        "server": _field(row, "server", ""),
        "upstream_tool": _field(row, "upstream_tool", ""),
        "args": _field(row, "args", {}),
        "args_hash": _field(row, "args_hash", ""),
        "query_text": _field(row, "query_text"),
        "period_end": _iso(_field(row, "period_end")),
        "data_as_of": _iso(_field(row, "data_as_of")),
        "as_of_label": _field(row, "as_of_label"),
        "fetched_at": _iso(_field(row, "fetched_at")),
        "sections": payload.get("sections", []) if isinstance(payload, dict) else [],
        "facts": _field(row, "facts", []),
        "raw_excerpt": _field(row, "raw_excerpt"),
        "truncated": bool(_field(row, "truncated", False)),
        "parse_quality": float(_field(row, "parse_quality", 0) or 0),
        "channel": channel.key,
        "channel_label": channel.label,
        "channel_kind": channel.kind,
        "channel_kind_label": channel.kind_label,
        "source_id": source_id,
        "source_key": source_key,
        "source_name": source_name,
        "source_kind": source_kind,
        "source_kind_label": source_kind_label,
        "source_title": _field(row, "source_title"),
        "source_url": _field(row, "source_url"),
        "source_publisher": _field(row, "source_publisher"),
        "source_published_at": _iso(_field(row, "source_published_at")),
        "source_items": payload.get("source_items") or [],
        "results_count": payload.get("results_count"),
    }
    evidence_payload.update({key: payload[key] for key in SOURCE_FIELDS if key in payload})
    if isinstance(payload.get("presentation"), dict):
        evidence_payload["presentation"] = payload["presentation"]
    if payload.get("run_id"):
        evidence_payload.update(run_id=payload["run_id"], source_tool=payload.get("source_tool"))
        if isinstance(payload.get("calculation_atomic_lineage"), dict):
            evidence_payload["calculation_atomic_lineage"] = payload["calculation_atomic_lineage"]
    if payload.get("evidence_type") == "calculation_receipt" and isinstance(payload.get("calculation_receipt"), dict):
        evidence_payload.update(evidence_type="calculation_receipt", calculation_receipt=payload["calculation_receipt"])
    return public_platform_source_links(apply_source_naming(evidence_payload))

def _message_payload(row: Message, evidence: list[Any]) -> dict:
    turn = _message_turn(row)
    # request_id 与 Run 一一对应，重试创建新请求时隔离尚未替换的旧证据。
    request_id = str(getattr(row, "request_id", "") or "")
    legacy_id = None if (row.meta or {}).get("retry_count") else request_id
    evidence_payload = [
        _evidence_payload(item, turn) for item in evidence
        if row.status == "done"
        and (_field(item, "payload") or {}).get("request_id", legacy_id) == request_id
    ]
    meta = _public_meta(row.meta)
    if row.role == "assistant" and isinstance(meta, dict):
        progress = meta.get("research_progress")
        if isinstance(progress, dict) and (
            progress.get("request_id") != request_id or progress.get("message_id") != str(row.id)
        ):
            meta.pop("research_progress", None)
        verify = meta.get("verify")
        if isinstance(verify, dict):
            support = build_citation_support(row.content or "", evidence_payload)
            if support or evidence or "citation_support" not in verify:
                meta = {**meta, "verify": {**verify, "citation_support": support}}
    return {
        "id": str(row.id),
        "role": row.role,
        "content": row.content,
        "status": row.status,
        "created_at": row.created_at.isoformat(),
        "meta": meta,
        "turn": turn,
        "evidence": evidence_payload,
    }
@router.post("")
def create_conversation(body: CreateConversationBody, request: Request) -> dict:
    check_origin(request)
    principal = require_principal(request)
    title = (body.title or "新会话").strip()[:120] or "新会话"
    with tenant_scope(principal.tenant_id, principal.user_id) as db:
        row = Conversation(
            id=uuid.uuid4(),
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            title=title,
        )
        db.add(row)
        db.flush()
        payload = _conversation_payload(row)
    return payload


@router.get("")
def list_conversations(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
) -> dict:
    principal = require_principal(request)
    with tenant_scope(principal.tenant_id, principal.user_id) as db:
        rows = db.scalars(
            select(Conversation)
            .order_by(Conversation.updated_at.desc())
            .limit(limit)
        ).all()
        if not rows:
            return {"items": []}
        conv_ids = [row.id for row in rows]
        # distinct on 依赖 messages_conversation_created_idx，一次查询取每个会话最新的一条助手消息。
        latest_rows = db.execute(
            text(
                "select distinct on (conversation_id)"
                "       conversation_id, id, status, content, created_at, meta"
                "  from messages"
                " where conversation_id = any(:ids)"
                "   and role = 'assistant'"
                " order by conversation_id, created_at desc"
            ),
            {"ids": conv_ids},
        ).mappings().all()
        latest_by_conv = {row["conversation_id"]: row for row in latest_rows}
        count_rows = db.execute(
            text(
                "select conversation_id, count(*) as total"
                "  from messages"
                " where conversation_id = any(:ids)"
                " group by conversation_id"
            ),
            {"ids": conv_ids},
        ).mappings().all()
        counts = {row["conversation_id"]: int(row["total"]) for row in count_rows}
        return {
            "items": [
                {
                    **_conversation_payload(row),
                    "message_count": counts.get(row.id, 0),
                    "last_message": _last_message_payload(latest_by_conv.get(row.id)),
                }
                for row in rows
            ]
        }


@router.get("/{conversation_id}/messages")
def list_messages(conversation_id: uuid.UUID, request: Request) -> dict:
    principal = require_principal(request)
    with tenant_scope(principal.tenant_id, principal.user_id) as db:
        conversation = db.scalar(
            select(Conversation).where(Conversation.id == conversation_id)
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "会话不存在"})
        role_order = case((Message.role == "user", 0), else_=1)
        messages = db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, role_order, Message.id)
        ).all()
        by_message: dict[uuid.UUID, list[dict]] = {}
        message_ids = [item.id for item in messages]
        if message_ids:
            try:
                evidence_rows = get_agent_client().list_evidence(
                    principal.tenant_id,
                    principal.user_id,
                    message_ids,
                )
            except AgentServiceError:
                logger.warning(
                    "agent service unavailable; history evidence omitted",
                    exc_info=True,
                )
                evidence_rows = []
            for item in evidence_rows:
                by_message.setdefault(uuid.UUID(str(item["message_id"])), []).append(item)
        return {
            "conversation": _conversation_payload(conversation),
            "items": [_message_payload(item, by_message.get(item.id, [])) for item in messages],
        }

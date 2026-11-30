"""结构化长期记忆条目（Phase 4a）。

本模块只负责 Agent DB 表 ``conversation_memory_items`` 的读写原语，不负责
LLM 抽取、上下文组装或 API 侧调用。所有函数都要求传入已经设置好
``app.tenant_id`` / ``app.user_id`` 的 Agent DB Session（``agent_tenant_scope``）。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

KIND_HYPOTHESIS = "hypothesis"
KIND_CONCLUSION = "conclusion"
KIND_SCOPE = "scope"
KIND_OPEN_QUESTION = "open_question"
KIND_DECISION = "decision"

MEMORY_ITEM_KINDS = frozenset(
    {
        KIND_HYPOTHESIS,
        KIND_CONCLUSION,
        KIND_SCOPE,
        KIND_OPEN_QUESTION,
        KIND_DECISION,
    }
)

STATUS_ACTIVE = "ACTIVE"
STATUS_SUPERSEDED = "SUPERSEDED"
STATUS_INVALIDATED = "INVALIDATED"

MEMORY_ITEM_STATUSES = frozenset(
    {STATUS_ACTIVE, STATUS_SUPERSEDED, STATUS_INVALIDATED}
)

ITEM_SCHEMA_VERSION = 1
MAX_CONTENT_CHARS = 2000
MAX_REASON_CHARS = 500
MAX_LIST_LIMIT = 200
DEFAULT_LIST_LIMIT = 50

_WHITESPACE = re.compile(r"\s+")

_UPSERT_ITEM_SQL = text(
    "insert into conversation_memory_items ("
    "    id, tenant_id, user_id, conversation_id, kind, content, status,"
    "    confidence, source_message_id, source_run_id, source_turn, source_seq,"
    "    source_summary_version, source_ref, dedupe_key, supersedes_id,"
    "    schema_version"
    ") values ("
    "    :id, :tenant_id, :user_id, :conversation_id, :kind, :content, 'ACTIVE',"
    "    :confidence, :source_message_id, :source_run_id, :source_turn, :source_seq,"
    "    :source_summary_version, cast(:source_ref as jsonb), :dedupe_key,"
    "    :supersedes_id, :schema_version"
    ") on conflict (conversation_id, dedupe_key) do update set"
    "    source_message_id = excluded.source_message_id,"
    "    source_run_id = excluded.source_run_id,"
    "    source_turn = excluded.source_turn,"
    "    source_seq = excluded.source_seq,"
    "    source_summary_version = excluded.source_summary_version,"
    "    source_ref = excluded.source_ref,"
    "    confidence = coalesce(excluded.confidence, conversation_memory_items.confidence),"
    "    updated_at = now()"
    " where conversation_memory_items.status = 'ACTIVE'"
)

_SUPERSEDE_SQL = text(
    "update conversation_memory_items"
    "   set status = 'SUPERSEDED', updated_at = now()"
    " where id = :id and conversation_id = :conversation_id and status = 'ACTIVE'"
)


def _normalize_content(content: str) -> str:
    return _WHITESPACE.sub(" ", (content or "").strip())


def dedupe_key(kind: str, content: str) -> str:
    """同一会话内同一事实的稳定去重键；大小写和空白不敏感。"""
    normalized = _normalize_content(content).casefold()
    payload = f"{kind}\n{normalized}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class MemoryItemDraft:
    kind: str
    content: str
    source_message_id: uuid.UUID | None = None
    source_run_id: uuid.UUID | None = None
    source_turn: int | None = None
    source_seq: int | None = None
    source_summary_version: int | None = None
    source_ref: dict[str, Any] | None = None
    confidence: float | None = None
    supersedes_id: uuid.UUID | None = None


def validate_draft(
    draft: MemoryItemDraft,
    *,
    run_id: uuid.UUID | None = None,
    turn: int | None = None,
) -> None:
    """拒绝无来源、无内容或类型非法的条目，避免写入不可追溯记忆。"""
    if draft.kind not in MEMORY_ITEM_KINDS:
        raise ValueError(f"unknown memory item kind: {draft.kind!r}")
    content = _normalize_content(draft.content)
    if not content:
        raise ValueError("memory item content is empty")
    if len(content) > MAX_CONTENT_CHARS:
        raise ValueError(
            f"memory item content exceeds {MAX_CONTENT_CHARS} chars: {len(content)}"
        )
    if draft.confidence is not None and not 0.0 <= float(draft.confidence) <= 1.0:
        raise ValueError(f"memory item confidence out of range: {draft.confidence!r}")
    has_source = bool(
        draft.source_message_id
        or draft.source_run_id
        or run_id
        or draft.source_seq is not None
        or draft.source_summary_version is not None
        or draft.source_ref
    )
    if not has_source:
        raise ValueError("memory item requires a source anchor")


def upsert_items(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    drafts: Iterable[MemoryItemDraft],
    *,
    run_id: uuid.UUID | None = None,
    turn: int | None = None,
) -> int:
    """幂等写入一批条目，返回实际新增/更新的行数。

    ``(conversation_id, dedupe_key)`` 唯一；冲突时只更新来源和置信度，
    不复活已经 INVALIDATED / SUPERSEDED 的条目。``supersedes_id`` 指向的
    旧条目会在同一事务内标记为 SUPERSEDED。
    """
    written = 0
    for draft in drafts:
        validate_draft(draft, run_id=run_id, turn=turn)
        item_id = uuid.uuid4()
        source_run_id = draft.source_run_id or run_id
        source_turn = draft.source_turn if draft.source_turn is not None else turn
        source_ref = (
            json.dumps(draft.source_ref, ensure_ascii=False, separators=(",", ":"))
            if draft.source_ref
            else None
        )
        result = db.execute(
            _UPSERT_ITEM_SQL,
            {
                "id": str(item_id),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
                "conversation_id": str(conversation_id),
                "kind": draft.kind,
                "content": _normalize_content(draft.content),
                "confidence": draft.confidence,
                "source_message_id": (
                    str(draft.source_message_id) if draft.source_message_id else None
                ),
                "source_run_id": str(source_run_id) if source_run_id else None,
                "source_turn": source_turn,
                "source_seq": draft.source_seq,
                "source_summary_version": draft.source_summary_version,
                "source_ref": source_ref,
                "dedupe_key": dedupe_key(draft.kind, draft.content),
                "supersedes_id": (
                    str(draft.supersedes_id) if draft.supersedes_id else None
                ),
                "schema_version": ITEM_SCHEMA_VERSION,
            },
        )
        written += int(result.rowcount or 0)
        if draft.supersedes_id is not None:
            db.execute(
                _SUPERSEDE_SQL,
                {
                    "id": str(draft.supersedes_id),
                    "conversation_id": str(conversation_id),
                },
            )
    return written


def list_active_items(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    kinds: Iterable[str] | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
) -> list[dict[str, Any]]:
    """按类型读取有效条目；INVALIDATED / SUPERSEDED 永不返回。"""
    limit = max(1, min(int(limit), MAX_LIST_LIMIT))
    selected = list(kinds or [])
    for kind in selected:
        if kind not in MEMORY_ITEM_KINDS:
            raise ValueError(f"unknown memory item kind: {kind!r}")
    params: dict[str, Any] = {
        "conversation_id": str(conversation_id),
        "limit": limit,
    }
    kind_filter = ""
    if selected:
        kind_filter = " and kind = any(:kinds)"
        params["kinds"] = selected
    rows = db.execute(
        text(
            "select id, kind, content, status, confidence,"
            "       source_message_id, source_run_id, source_turn, source_seq,"
            "       source_summary_version, source_ref, dedupe_key,"
            "       invalidated_reason, created_at, updated_at"
            "  from conversation_memory_items"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
            + kind_filter
            + " order by kind, confidence desc nulls last, updated_at desc"
            " limit :limit"
        ),
        params,
    ).mappings().all()
    return [dict(row) for row in rows]


def _invalidate(
    db: Session,
    conversation_id: uuid.UUID,
    reason: str,
    where_extra: str,
    params: dict[str, Any],
) -> int:
    result = db.execute(
        text(
            "update conversation_memory_items"
            "   set status = 'INVALIDATED',"
            "       invalidated_reason = :reason,"
            "       updated_at = now()"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
            + where_extra
        ),
        {
            "conversation_id": str(conversation_id),
            "reason": str(reason or "invalidated")[:MAX_REASON_CHARS],
            **params,
        },
    )
    return int(result.rowcount or 0)


def invalidate_conversation_items(
    db: Session,
    conversation_id: uuid.UUID,
    reason: str,
) -> int:
    """会话级失效：会话被删除或整段记忆需要重建时调用。"""
    return _invalidate(db, conversation_id, reason, "", {})


def invalidate_message_items(
    db: Session,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    reason: str,
) -> int:
    """消息级失效：删除单条历史消息时调用（当前接口尚不存在，预留）。"""
    return _invalidate(
        db,
        conversation_id,
        reason,
        " and source_message_id = :message_id",
        {"message_id": str(message_id)},
    )


def invalidate_summary_items(
    db: Session,
    conversation_id: uuid.UUID,
    through_turn: int,
    reason: str,
) -> int:
    """摘要级失效：Rolling Summary 重建后，使旧摘要派生的条目不生效。"""
    return _invalidate(
        db,
        conversation_id,
        reason,
        " and source_summary_version is not null"
        " and source_summary_version <= :through_turn",
        {"through_turn": int(through_turn)},
    )
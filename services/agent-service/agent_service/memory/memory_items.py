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
KIND_FACT = "fact"

MEMORY_ITEM_KINDS = frozenset(
    {
        KIND_HYPOTHESIS,
        KIND_CONCLUSION,
        KIND_SCOPE,
        KIND_OPEN_QUESTION,
        KIND_DECISION,
        KIND_FACT,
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
    "    confidence, importance, source_message_id, source_run_id, source_turn, source_seq,"
    "    source_summary_version, source_ref, dedupe_key, supersedes_id,"
    "    schema_version"
    ") values ("
    "    :id, :tenant_id, :user_id, :conversation_id, :kind, :content, 'ACTIVE',"
    "    :confidence, :importance, :source_message_id, :source_run_id, :source_turn, :source_seq,"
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
    "    importance = coalesce(excluded.importance, conversation_memory_items.importance),"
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


def injected_dedupe_key(item: dict[str, Any]) -> str:
    """Return the key ``render_memory_block`` uses for an item.

    Content is clipped exactly like the renderer before the fallback key is
    derived, so callers can map injected stats back to their input rows.
    """
    kind = str(item.get("kind") or "")
    content = clip_injected_text(str(item.get("content") or ""), MAX_INJECT_ITEM_CHARS)
    if not content:
        return ""
    return str(item.get("dedupe_key") or dedupe_key(kind, content))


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
    importance: float | None = None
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
    if draft.importance is not None and not 0.0 <= float(draft.importance) <= 1.0:
        raise ValueError(f"memory item importance out of range: {draft.importance!r}")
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
    items = list(drafts)
    for draft in items:
        validate_draft(draft, run_id=run_id, turn=turn)
    if not items:
        return 0
    written = 0
    for draft in items:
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
                "importance": draft.importance,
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
        item_written = int(result.rowcount or 0)
        written += item_written
        if item_written and draft.supersedes_id is not None:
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
            "select id, kind, content, status, confidence, importance,"
            "       source_message_id, source_run_id, source_turn, source_seq,"
            "       source_summary_version, source_ref, dedupe_key,"
            "       invalidated_reason, created_at, updated_at"
            "  from conversation_memory_items"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
            + kind_filter
            + " order by importance desc nulls last, kind, confidence desc nulls last, updated_at desc"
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


def invalidate_item_ids(
    db: Session,
    conversation_id: uuid.UUID,
    item_ids: Iterable[uuid.UUID],
    reason: str,
) -> int:
    """按显式 ID 失效条目；不存在的 ID 不会影响其他条目。"""
    ids = [str(item) for item in item_ids if item]
    if not ids:
        return 0
    result = db.execute(
        text(
            "update conversation_memory_items"
            "   set status = 'INVALIDATED',"
            "       invalidated_reason = :reason,"
            "       updated_at = now()"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
            "   and id = any(cast(:ids as uuid[]))"
        ),
        {
            "conversation_id": str(conversation_id),
            "reason": str(reason or "invalidated")[:MAX_REASON_CHARS],
            "ids": ids,
        },
    )
    return int(result.rowcount or 0)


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
# ---------------------------------------------------------------------------
# Phase 4d：上下文组装（只渲染 ACTIVE 条目，受条目数和字符预算限制）
# ---------------------------------------------------------------------------

KIND_ORDER = (
    KIND_SCOPE,
    KIND_FACT,
    KIND_CONCLUSION,
    KIND_HYPOTHESIS,
    KIND_DECISION,
    KIND_OPEN_QUESTION,
)

KIND_LABELS = {
    KIND_SCOPE: "研究口径",
    KIND_FACT: "关键事实",
    KIND_CONCLUSION: "重要结论",
    KIND_HYPOTHESIS: "研究假设",
    KIND_DECISION: "决策/建议",
    KIND_OPEN_QUESTION: "未决问题",
}

DEFAULT_INJECT_MAX_ITEMS = 20
DEFAULT_INJECT_MAX_CHARS = 1500
MAX_INJECT_ITEM_CHARS = 400
MEMORY_BLOCK_HEADER = "【结构化记忆（仅 ACTIVE，带来源锚点）】"

def clip_injected_text(text: str, limit: int) -> str:
    text = _normalize_content(text)
    if len(text) <= limit:
        return text
    window = text[:limit]
    cut = max(
        (match.end() for match in re.finditer(r"[。！？!?；;]", window)),
        default=0,
    )
    if cut >= limit // 2:
        return window[:cut].strip()
    return window.rstrip() + "…"

def render_memory_block(
    items: Iterable[dict[str, Any]],
    *,
    max_items: int = DEFAULT_INJECT_MAX_ITEMS,
    max_chars: int = DEFAULT_INJECT_MAX_CHARS,
    include_summary_derived: bool = True,
) -> tuple[str, dict[str, Any]]:
    """把 ACTIVE 条目渲染成系统提示里的结构化记忆块。

    只做确定性截断：按 kind 分组、按去重键去重、受条目数和字符预算限制。
    返回 ``(block, stats)``，``stats`` 可直接写入 run meta 做观测。
    """
    max_items = max(0, int(max_items))
    max_chars = max(0, int(max_chars))
    stats: dict[str, Any] = {
        "active_count": 0,
        "injected_count": 0,
        "chars": 0,
        "skipped_summary_derived": 0,
        "truncated": False,
        "injected_keys": [],
    }
    if max_items == 0 or max_chars == 0:
        return "", stats

    selected: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for item in items or []:
        status = str(item.get("status") or STATUS_ACTIVE).upper()
        if status != STATUS_ACTIVE:
            continue
        stats["active_count"] += 1
        if not include_summary_derived and item.get("source_summary_version") is not None:
            stats["skipped_summary_derived"] += 1
            continue
        kind = str(item.get("kind") or "")
        if kind not in MEMORY_ITEM_KINDS:
            continue
        content = clip_injected_text(str(item.get("content") or ""), MAX_INJECT_ITEM_CHARS)
        if not content:
            continue
        key = injected_dedupe_key({**item, "kind": kind, "content": content})
        if key in seen:
            continue
        seen.add(key)
        selected.append((kind, content, key))

    if not selected:
        return "", stats

    grouped: dict[str, list[tuple[str, str]]] = {kind: [] for kind in KIND_ORDER}
    for kind, content, key in selected:
        grouped[kind].append((content, key))

    lines = [MEMORY_BLOCK_HEADER]
    injected = 0
    for kind in KIND_ORDER:
        contents = grouped.get(kind) or []
        if not contents:
            continue
        # Collect this group's lines first so a group title is only emitted
        # when the group actually renders at least one item. A group that
        # cannot fit in the remaining budget must not leave a bare label.
        group_lines: list[str] = []
        budget_exhausted = False
        title = f"- {KIND_LABELS[kind]}："
        for content, key in contents:
            if injected >= max_items:
                stats["truncated"] = True
                budget_exhausted = True
                break
            candidate = f"  - {content}"
            proposed = "\n".join([*lines, title, *group_lines, candidate])
            if len(proposed) > max_chars:
                prefix = "\n".join([*lines, title, *group_lines])
                overhead = len("\n  - ") + 1
                remaining = max_chars - len(prefix) - overhead
                if remaining > 8:
                    group_lines.append(f"  - {content[:remaining].rstrip()}…")
                    stats["injected_keys"].append(key)
                    injected += 1
                stats["truncated"] = True
                budget_exhausted = True
                break
            group_lines.append(candidate)
            stats["injected_keys"].append(key)
            injected += 1
        if group_lines:
            lines.append(title)
            lines.extend(group_lines)
        # Once the character budget is spent, stop rendering later kinds:
        # continuing would only append empty group titles.
        if budget_exhausted:
            break

    if injected == 0:
        return "", stats
    block = "\n".join(lines)
    stats["injected_count"] = injected
    stats["chars"] = len(block)
    return block, stats
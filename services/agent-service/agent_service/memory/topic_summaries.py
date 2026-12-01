"""主题阶段摘要存储（三级摘要的 L2）。

本模块只负责 Agent DB 表 ``conversation_topic_summaries`` 的读写原语，
不负责 LLM 生成或上下文组装。所有函数都要求传入已经设置好
``app.tenant_id`` / ``app.user_id`` 的 Agent DB Session（``agent_tenant_scope``）。

与 L1 ``conversation_summary_segments`` 的关系：

* 每 ``topic_segments`` 份 L1 归纳一份 L2，默认 5 份，约 50 轮；
* L2 只记录子阶段的 ``segment_index`` 与生成时的 ``summary_version``；
* L1 内容版本变化时，通过 ``mark_topics_stale_for_segments`` 把受影响 L2
  标记为 ``needs_rebuild``，不删除旧行，也不删除任何子摘要。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

TOPIC_STATUS_ACTIVE = "ACTIVE"
TOPIC_STATUS_INVALIDATED = "INVALIDATED"
TOPIC_STATUSES = frozenset({TOPIC_STATUS_ACTIVE, TOPIC_STATUS_INVALIDATED})

TOPIC_SCHEMA_VERSION = 1
MAX_TOPIC_SUMMARY_CHARS = 16000
MAX_TOPIC_LIST_LIMIT = 500
DEFAULT_TOPIC_LIST_LIMIT = 100

_UPSERT_TOPIC_SQL = text(
    "insert into conversation_topic_summaries ("
    "    id, tenant_id, user_id, conversation_id, topic_index,"
    "    start_segment, end_segment, start_turn, end_turn,"
    "    summary, summary_version, status,"
    "    source_segment_indexes, source_segment_versions,"
    "    needs_rebuild, rebuild_reason"
    ") values ("
    "    :id, :tenant_id, :user_id, :conversation_id, :topic_index,"
    "    :start_segment, :end_segment, :start_turn, :end_turn,"
    "    :summary, :summary_version, 'ACTIVE',"
    "    cast(:source_segment_indexes as jsonb),"
    "    cast(:source_segment_versions as jsonb),"
    "    false, null"
    ") on conflict (conversation_id, topic_index) do update set"
    "    start_segment = excluded.start_segment,"
    "    end_segment = excluded.end_segment,"
    "    start_turn = excluded.start_turn,"
    "    end_turn = excluded.end_turn,"
    "    summary = excluded.summary,"
    "    summary_version = case"
    "        when conversation_topic_summaries.summary = excluded.summary"
    "        then conversation_topic_summaries.summary_version"
    "        else conversation_topic_summaries.summary_version + 1"
    "    end,"
    "    status = 'ACTIVE',"
    "    source_segment_indexes = excluded.source_segment_indexes,"
    "    source_segment_versions = excluded.source_segment_versions,"
    "    needs_rebuild = false,"
    "    rebuild_reason = null,"
    "    updated_at = now()"
)

_SELECT_COLUMNS = (
    "id, tenant_id, user_id, conversation_id, topic_index,"
    " start_segment, end_segment, start_turn, end_turn,"
    " summary, summary_version, status,"
    " source_segment_indexes, source_segment_versions,"
    " needs_rebuild, rebuild_reason, created_at, updated_at"
)

def _uuid(value: Any) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))

def topic_index_for_segment(segment_index: int, topic_segments: int) -> int:
    """Return the 1-based L2 index that covers an L1 segment index."""
    width = max(1, int(topic_segments))
    value = max(1, int(segment_index))
    return (value - 1) // width + 1

def topic_bounds(
    topic_index: int,
    *,
    topic_segments: int,
    segment_turns: int,
) -> tuple[int, int, int, int]:
    """Return ``(start_segment, end_segment, start_turn, end_turn)``."""
    width = max(1, int(topic_segments))
    turns = max(1, int(segment_turns))
    index = max(1, int(topic_index))
    start_segment = (index - 1) * width + 1
    end_segment = index * width
    start_turn = (start_segment - 1) * turns + 1
    end_turn = end_segment * turns
    return start_segment, end_segment, start_turn, end_turn

@dataclass(frozen=True)
class TopicSummaryDraft:
    """待写入的主题摘要；版本号由数据库在内容变化时递增。"""

    topic_index: int
    start_segment: int
    end_segment: int
    start_turn: int
    end_turn: int
    summary: str
    source_segment_indexes: list[int] = field(default_factory=list)
    source_segment_versions: dict[int, int] = field(default_factory=dict)
    summary_version: int = TOPIC_SCHEMA_VERSION

    def validate(self) -> None:
        if int(self.topic_index) < 1:
            raise ValueError(f"topic_index must be >= 1: {self.topic_index!r}")
        if int(self.start_segment) < 1:
            raise ValueError(f"start_segment must be >= 1: {self.start_segment!r}")
        if int(self.end_segment) < int(self.start_segment):
            raise ValueError(
                f"end_segment {self.end_segment!r} precedes "
                f"start_segment {self.start_segment!r}"
            )
        if int(self.start_turn) < 1:
            raise ValueError(f"start_turn must be >= 1: {self.start_turn!r}")
        if int(self.end_turn) < int(self.start_turn):
            raise ValueError(
                f"end_turn {self.end_turn!r} precedes start_turn {self.start_turn!r}"
            )
        body = str(self.summary or "").strip()
        if not body:
            raise ValueError("topic summary body is empty")
        if len(body) > MAX_TOPIC_SUMMARY_CHARS:
            raise ValueError(
                "topic summary exceeds "
                f"{MAX_TOPIC_SUMMARY_CHARS} chars: {len(body)}"
            )

def _json_values(values: Iterable[int]) -> str:
    return json.dumps([int(item) for item in values], ensure_ascii=False)

def _json_versions(values: dict[int, int]) -> str:
    return json.dumps(
        {str(int(key)): int(value) for key, value in values.items()},
        ensure_ascii=False,
    )

def upsert_topics(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    topics: Iterable[TopicSummaryDraft],
) -> int:
    """幂等写入主题摘要，返回实际插入/更新的行数。"""
    written = 0
    for draft in topics:
        draft.validate()
        result = db.execute(
            _UPSERT_TOPIC_SQL,
            {
                "id": str(uuid.uuid4()),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
                "conversation_id": str(conversation_id),
                "topic_index": int(draft.topic_index),
                "start_segment": int(draft.start_segment),
                "end_segment": int(draft.end_segment),
                "start_turn": int(draft.start_turn),
                "end_turn": int(draft.end_turn),
                "summary": str(draft.summary).strip(),
                "summary_version": int(draft.summary_version),
                "source_segment_indexes": _json_values(
                    draft.source_segment_indexes
                ),
                "source_segment_versions": _json_versions(
                    draft.source_segment_versions
                ),
            },
        )
        written += int(result.rowcount or 0)
    return written

def list_topics(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    status: str | None = TOPIC_STATUS_ACTIVE,
    valid_only: bool = True,
    rebuild_only: bool = False,
    order: str = "asc",
    limit: int = DEFAULT_TOPIC_LIST_LIMIT,
) -> list[dict[str, Any]]:
    """读取主题摘要。

    ``valid_only=True`` 时排除 ``needs_rebuild`` 的过期行；``rebuild_only=True``
    时只返回待重建行。``order='desc'`` 用于上下文组装只取最近的候选。
    """
    limit = max(1, min(int(limit), MAX_TOPIC_LIST_LIMIT))
    params: dict[str, Any] = {
        "conversation_id": str(conversation_id),
        "limit": limit,
    }
    where = " where conversation_id = :conversation_id"
    if status:
        value = str(status).strip().upper()
        if value not in TOPIC_STATUSES:
            raise ValueError(f"unknown topic summary status: {status!r}")
        where += " and status = :status"
        params["status"] = value
    if rebuild_only:
        where += " and needs_rebuild = true"
    elif valid_only:
        where += " and needs_rebuild = false"
    direction = "desc" if str(order).strip().lower() == "desc" else "asc"
    rows = db.execute(
        text(
            f"select {_SELECT_COLUMNS}"
            " from conversation_topic_summaries"
            + where
            + f" order by topic_index {direction}"
            " limit :limit"
        ),
        params,
    ).mappings().all()
    return [dict(row) for row in rows]

def latest_topic(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    valid_only: bool = True,
) -> dict[str, Any] | None:
    rows = list_topics(
        db,
        conversation_id,
        valid_only=valid_only,
        order="desc",
        limit=1,
    )
    return rows[0] if rows else None

def get_topic(
    db: Session,
    conversation_id: uuid.UUID,
    topic_index: int,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            f"select {_SELECT_COLUMNS}"
            " from conversation_topic_summaries"
            " where conversation_id = :conversation_id"
            "   and topic_index = :topic_index"
            " limit 1"
        ),
        {
            "conversation_id": str(conversation_id),
            "topic_index": max(1, int(topic_index)),
        },
    ).mappings().first()
    return dict(row) if row is not None else None

def topic_coverage(db: Session, conversation_id: uuid.UUID) -> int:
    """已生成有效主题摘要覆盖到的最后一个轮次。"""
    row = db.execute(
        text(
            "select coalesce(max(end_turn), 0) as covered"
            "  from conversation_topic_summaries"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
            "   and needs_rebuild = false"
        ),
        {"conversation_id": str(conversation_id)},
    ).first()
    if row is None:
        return 0
    value = row[0] if not hasattr(row, "covered") else row.covered
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0

def topics_needing_rebuild(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    limit: int = 2,
) -> list[dict[str, Any]]:
    return list_topics(
        db,
        conversation_id,
        valid_only=False,
        rebuild_only=True,
        order="asc",
        limit=max(1, min(int(limit), MAX_TOPIC_LIST_LIMIT)),
    )

def mark_topics_stale_for_segments(
    db: Session,
    conversation_id: uuid.UUID,
    segment_indexes: Iterable[int],
    *,
    reason: str = "source_segment_versions_changed",
) -> int:
    """L1 修订后，把引用旧版本子阶段的 L2 标记为待重建。

    只做状态标记：``needs_rebuild=true``，不删除任何子摘要或主题正文。
    使用 ``source_segment_versions`` 与当前 L1 ``summary_version`` 比对，
    只影响真正引用到这些阶段且版本不一致的主题。
    """
    indexes = sorted({max(1, int(item)) for item in segment_indexes or []})
    if not indexes:
        return 0
    result = db.execute(
        text(
            "update conversation_topic_summaries t"
            "   set needs_rebuild = true,"
            "       rebuild_reason = :reason,"
            "       updated_at = now()"
            " where t.conversation_id = :conversation_id"
            "   and t.status = 'ACTIVE'"
            "   and t.needs_rebuild = false"
            "   and exists ("
            "     select 1 from conversation_summary_segments s"
            "      where s.conversation_id = t.conversation_id"
            "        and s.segment_index = any(:segment_indexes)"
            "        and s.segment_index between t.start_segment and t.end_segment"
            "        and coalesce("
            "              (t.source_segment_versions ->> s.segment_index::text)::int,"
            "              -1"
            "            ) <> s.summary_version"
            "   )"
        ),
        {
            "conversation_id": str(conversation_id),
            "segment_indexes": indexes,
            "reason": str(reason or "")[:200],
        },
    )
    return int(result.rowcount or 0)

def invalidate_topics_from(
    db: Session,
    conversation_id: uuid.UUID,
    from_segment: int,
    *,
    reason: str | None = None,
) -> int:
    """失效从 ``from_segment`` 开始的主题摘要；只做状态流转，不物理删除。"""
    result = db.execute(
        text(
            "update conversation_topic_summaries"
            "   set status = 'INVALIDATED',"
            "       rebuild_reason = coalesce(:reason, rebuild_reason),"
            "       updated_at = now()"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
            "   and start_segment >= :from_segment"
        ),
        {
            "conversation_id": str(conversation_id),
            "from_segment": max(1, int(from_segment)),
            "reason": (str(reason)[:200] if reason else None),
        },
    )
    return int(result.rowcount or 0)
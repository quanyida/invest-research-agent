"""阶段摘要存储（两级摘要的 L1）。

本模块只负责 Agent DB 表 ``conversation_summary_segments`` 的读写原语，
不负责 LLM 生成、上下文组装或 API 侧调用。所有函数都要求传入已经设置好
``app.tenant_id`` / ``app.user_id`` 的 Agent DB Session（``agent_tenant_scope``）。

与 ``conversation_memories`` 的分工：

* ``conversation_memories.agent_state`` 保存 AgentState，总览摘要落
  ``AgentState.summary``；
* 本表按阶段保存详细研究过程，生成后不再与全部旧摘要反复合并压缩；
* 阶段正文不进入 AgentState JSONB，默认也不整体注入上下文。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

SEGMENT_STATUS_ACTIVE = "ACTIVE"
SEGMENT_STATUS_INVALIDATED = "INVALIDATED"
SEGMENT_STATUSES = frozenset({SEGMENT_STATUS_ACTIVE, SEGMENT_STATUS_INVALIDATED})

SEGMENT_SCHEMA_VERSION = 1
MAX_SEGMENT_SUMMARY_CHARS = 12000
MAX_SEGMENT_LIST_LIMIT = 500
DEFAULT_SEGMENT_LIST_LIMIT = 200

_UPSERT_SEGMENT_SQL = text(
    "insert into conversation_summary_segments ("
    "    id, tenant_id, user_id, conversation_id, segment_index,"
    "    start_turn, end_turn, summary, summary_version, status,"
    "    source_message_ids, source_run_ids, source_fingerprint"
    ") values ("
    "    :id, :tenant_id, :user_id, :conversation_id, :segment_index,"
    "    :start_turn, :end_turn, :summary, :summary_version, 'ACTIVE',"
    "    cast(:source_message_ids as jsonb), cast(:source_run_ids as jsonb),"
    "    :source_fingerprint"
    ") on conflict (conversation_id, segment_index) do update set"
    "    summary = excluded.summary,"
    "    summary_version = case"
    "        when conversation_summary_segments.summary = excluded.summary"
    "        then conversation_summary_segments.summary_version"
    "        else conversation_summary_segments.summary_version + 1"
    "    end,"
    "    start_turn = excluded.start_turn,"
    "    end_turn = excluded.end_turn,"
    "    status = 'ACTIVE',"
    "    source_message_ids = excluded.source_message_ids,"
    "    source_run_ids = excluded.source_run_ids,"
    "    source_fingerprint = excluded.source_fingerprint,"
    "    updated_at = now()"
)

_SELECT_COLUMNS = (
    "id, tenant_id, user_id, conversation_id, segment_index,"
    " start_turn, end_turn, summary, summary_version, status,"
    " source_message_ids, source_run_ids, source_fingerprint,"
    " created_at, updated_at"
)


def _uuid(value: Any) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


@dataclass(frozen=True)
class SummarySegmentDraft:
    """待写入的阶段摘要；版本号由数据库在内容变化时递增。"""

    segment_index: int
    start_turn: int
    end_turn: int
    summary: str
    source_message_ids: list[uuid.UUID] = field(default_factory=list)
    source_run_ids: list[uuid.UUID] = field(default_factory=list)
    summary_version: int = SEGMENT_SCHEMA_VERSION
    source_fingerprint: str | None = None

    def validate(self) -> None:
        if int(self.segment_index) < 1:
            raise ValueError(f"segment_index must be >= 1: {self.segment_index!r}")
        if int(self.start_turn) < 1:
            raise ValueError(f"start_turn must be >= 1: {self.start_turn!r}")
        if int(self.end_turn) < int(self.start_turn):
            raise ValueError(
                f"end_turn {self.end_turn!r} precedes start_turn {self.start_turn!r}"
            )
        body = str(self.summary or "").strip()
        if not body:
            raise ValueError("summary segment body is empty")
        if len(body) > MAX_SEGMENT_SUMMARY_CHARS:
            raise ValueError(
                "summary segment exceeds "
                f"{MAX_SEGMENT_SUMMARY_CHARS} chars: {len(body)}"
            )


def _json_ids(values: Iterable[uuid.UUID]) -> str:
    return json.dumps([str(item) for item in values], ensure_ascii=False)


def upsert_segments(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    segments: Iterable[SummarySegmentDraft],
) -> int:
    """幂等写入阶段摘要，返回实际插入/更新的行数。

    ``(conversation_id, segment_index)`` 冲突时更新同一行：内容不同才递增
    ``summary_version``，相同内容重复执行不改变版本。
    """
    written = 0
    for draft in segments:
        draft.validate()
        result = db.execute(
            _UPSERT_SEGMENT_SQL,
            {
                "id": str(uuid.uuid4()),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
                "conversation_id": str(conversation_id),
                "segment_index": int(draft.segment_index),
                "start_turn": int(draft.start_turn),
                "end_turn": int(draft.end_turn),
                "summary": str(draft.summary).strip(),
                "summary_version": int(draft.summary_version),
                "source_message_ids": _json_ids(draft.source_message_ids),
                "source_run_ids": _json_ids(draft.source_run_ids),
                "source_fingerprint": draft.source_fingerprint,
            },
        )
        written += int(result.rowcount or 0)
    return written


def list_segments(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    status: str | None = SEGMENT_STATUS_ACTIVE,
    limit: int = DEFAULT_SEGMENT_LIST_LIMIT,
) -> list[dict[str, Any]]:
    """按阶段顺序读取摘要，供独立的阶段读取接口使用。"""
    limit = max(1, min(int(limit), MAX_SEGMENT_LIST_LIMIT))
    params: dict[str, Any] = {
        "conversation_id": str(conversation_id),
        "limit": limit,
    }
    where = " where conversation_id = :conversation_id"
    if status:
        value = str(status).strip().upper()
        if value not in SEGMENT_STATUSES:
            raise ValueError(f"unknown summary segment status: {status!r}")
        where += " and status = :status"
        params["status"] = value
    rows = db.execute(
        text(
            f"select {_SELECT_COLUMNS}"
            " from conversation_summary_segments"
            + where
            + " order by segment_index asc"
            " limit :limit"
        ),
        params,
    ).mappings().all()
    return [dict(row) for row in rows]


def get_segments(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    indexes: Iterable[int] | None = None,
    start_index: int | None = None,
    end_index: int | None = None,
    status: str | None = SEGMENT_STATUS_ACTIVE,
    limit: int = MAX_SEGMENT_LIST_LIMIT,
) -> list[dict[str, Any]]:
    """按段号或连续范围读取阶段摘要（有界查询，供 L2 重建/上下文组装）。"""
    limit = max(1, min(int(limit), MAX_SEGMENT_LIST_LIMIT))
    params: dict[str, Any] = {
        "conversation_id": str(conversation_id),
        "limit": limit,
    }
    where = " where conversation_id = :conversation_id"
    values = sorted({max(1, int(item)) for item in indexes or []})
    if values:
        where += " and segment_index = any(:indexes)"
        params["indexes"] = values
    if start_index is not None:
        where += " and segment_index >= :start_index"
        params["start_index"] = max(1, int(start_index))
    if end_index is not None:
        where += " and segment_index <= :end_index"
        params["end_index"] = max(1, int(end_index))
    if status:
        value = str(status).strip().upper()
        if value not in SEGMENT_STATUSES:
            raise ValueError(f"unknown summary segment status: {status!r}")
        where += " and status = :status"
        params["status"] = value
    rows = db.execute(
        text(
            f"select {_SELECT_COLUMNS}"
            " from conversation_summary_segments"
            + where
            + " order by segment_index asc"
            " limit :limit"
        ),
        params,
    ).mappings().all()
    return [dict(row) for row in rows]

def latest_segment(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    status: str = SEGMENT_STATUS_ACTIVE,
) -> dict[str, Any] | None:
    rows = list_segments(db, conversation_id, status=status, limit=MAX_SEGMENT_LIST_LIMIT)
    if not rows:
        return None
    return max(rows, key=lambda item: int(item.get("end_turn") or 0))


def segment_coverage(db: Session, conversation_id: uuid.UUID) -> int:
    """已生成 ACTIVE 阶段摘要覆盖到的最后一个轮次。"""
    row = db.execute(
        text(
            "select coalesce(max(end_turn), 0) as covered"
            "  from conversation_summary_segments"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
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


def invalidate_segments_from(
    db: Session,
    conversation_id: uuid.UUID,
    from_turn: int,
    *,
    reason: str | None = None,
) -> int:
    """失效从 ``from_turn`` 开始的阶段摘要；只做状态流转，不物理删除。"""
    result = db.execute(
        text(
            "update conversation_summary_segments"
            "   set status = 'INVALIDATED', updated_at = now()"
            " where conversation_id = :conversation_id"
            "   and status = 'ACTIVE'"
            "   and start_turn >= :from_turn"
        ),
        {
            "conversation_id": str(conversation_id),
            "from_turn": max(1, int(from_turn)),
        },
    )
    return int(result.rowcount or 0)
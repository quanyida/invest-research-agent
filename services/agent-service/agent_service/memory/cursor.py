"""业务记忆水位（``conversation_memory_cursor``）读写原语。

四部分记忆（结构化条目、L1 阶段摘要、L2 主题摘要、会话总览）各自持有一个
单调递增的水位。对话线程只在每轮结束时投递任务，不写本表；worker 任务按
水位增量推进。水位可从各自的表重建，因此本表不是唯一真相。

本模块不调用 LLM，也不 depend on agentscope。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class MemoryCursor:
    conversation_id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    item_through_turn: int = 0
    segment_through: int = 0
    topic_through_segment: int = 0
    overview_covered_turn: int = 0
    last_task_turn: int = 0
    # ACTIVE：记忆与历史一致；DIRTY：有消息被删除/修改，尚未重算完成。
    status: str = "ACTIVE"
    dirty_reason: str | None = None

    def lag(self) -> int:
        return max(0, int(self.last_task_turn) - int(self.segment_through))


_SELECT_SQL = text(
    "select conversation_id, tenant_id, user_id,"
    "       item_through_turn, segment_through, topic_through_segment,"
    "       overview_covered_turn, last_task_turn, status, dirty_reason"
    "  from conversation_memory_cursor"
    " where conversation_id = :conversation_id"
)


def _row_to_cursor(row: Any) -> MemoryCursor:
    data = dict(row)
    return MemoryCursor(
        conversation_id=uuid.UUID(str(data["conversation_id"])),
        tenant_id=uuid.UUID(str(data["tenant_id"])),
        user_id=uuid.UUID(str(data["user_id"])),
        item_through_turn=int(data.get("item_through_turn") or 0),
        segment_through=int(data.get("segment_through") or 0),
        topic_through_segment=int(data.get("topic_through_segment") or 0),
        overview_covered_turn=int(data.get("overview_covered_turn") or 0),
        last_task_turn=int(data.get("last_task_turn") or 0),
        status=str(data.get("status") or "ACTIVE"),
        dirty_reason=data.get("dirty_reason"),
    )


def get_cursor(db: Session, conversation_id: uuid.UUID) -> MemoryCursor | None:
    row = db.execute(
        _SELECT_SQL, {"conversation_id": str(conversation_id)}
    ).mappings().first()
    return _row_to_cursor(row) if row else None


def ensure_cursor(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> MemoryCursor:
    """幂等建档并返回当前水位。"""
    db.execute(
        text(
            "insert into conversation_memory_cursor"
            "  (conversation_id, tenant_id, user_id)"
            " values (:conversation_id, :tenant_id, :user_id)"
            " on conflict (conversation_id) do nothing"
        ),
        {
            "conversation_id": str(conversation_id),
            "tenant_id": str(tenant_id),
            "user_id": str(user_id),
        },
    )
    cursor = get_cursor(db, conversation_id)
    if cursor is None:
        raise RuntimeError(
            f"memory cursor missing after ensure: {conversation_id}"
        )
    return cursor


# 每个水位只允许前进：:value 小于当前值时保持原值。
_ADVANCE_SQL = (
    "update conversation_memory_cursor"
    "   set {column} = greatest({column}, :value),"
    "       updated_at = now()"
    " where conversation_id = :conversation_id"
)

_ALLOWED_COLUMNS = frozenset(
    {
        "item_through_turn",
        "segment_through",
        "topic_through_segment",
        "overview_covered_turn",
        "last_task_turn",
    }
)


def advance(
    db: Session,
    conversation_id: uuid.UUID,
    column: str,
    value: int,
) -> None:
    if column not in _ALLOWED_COLUMNS:
        raise ValueError(f"unknown memory watermark: {column!r}")
    db.execute(
        text(_ADVANCE_SQL.format(column=column)),
        {
            "conversation_id": str(conversation_id),
            "value": max(0, int(value)),
        },
    )


def advance_many(
    db: Session,
    conversation_id: uuid.UUID,
    **watermarks: int,
) -> None:
    for column, value in watermarks.items():
        advance(db, conversation_id, column, value)


def record_task(db: Session, conversation_id: uuid.UUID, turn: int) -> None:
    """每轮结束投递任务时调用：只抬 ``last_task_turn``。"""
    advance(db, conversation_id, "last_task_turn", turn)


def rewind(
    db: Session,
    conversation_id: uuid.UUID,
    **watermarks: int,
) -> None:
    """把水位退回到指定值，用于删除消息后的局部重建。

    与 ``advance`` 相反，只降不升：``least(col, :value)``。调用方负责给出
    正确的回退点（被删轮次之前、或第一个失效段之前）。
    """
    for column, value in watermarks.items():
        if column not in _ALLOWED_COLUMNS:
            raise ValueError(f"unknown memory watermark: {column!r}")
        db.execute(
            text(
                "update conversation_memory_cursor"
                "   set {column} = least({column}, :value),"
                "       updated_at = now()"
                " where conversation_id = :conversation_id".format(column=column)
            ),
            {
                "conversation_id": str(conversation_id),
                "value": max(0, int(value)),
            },
        )


def set_status(
    db: Session,
    conversation_id: uuid.UUID,
    status: str,
    reason: str | None = None,
) -> None:
    """标记记忆状态。``ACTIVE`` 只在确实追平后由修复任务写回。"""
    normalized = str(status or "").upper()
    if normalized not in {"ACTIVE", "DIRTY"}:
        raise ValueError(f"unknown memory status: {status!r}")
    db.execute(
        text(
            "update conversation_memory_cursor"
            "   set status = :status,"
            "       dirty_reason = case when :status = 'DIRTY'"
            "                          then :reason else null end,"
            "       dirty_since = case when :status = 'DIRTY'"
            "                          then coalesce(dirty_since, now()) else null end,"
            "       updated_at = now()"
            " where conversation_id = :conversation_id"
        ),
        {
            "conversation_id": str(conversation_id),
            "status": normalized,
            "reason": reason,
        },
    )


def conversations_needing_backfill(
    db: Session,
    *,
    lag_turns: int = 10,
    stale_seconds: int = 120,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """兜底扫描：任务停摆且水位落后的会话。

    条件：``last_task_turn - segment_through > lag_turns`` 且最近
    ``stale_seconds`` 秒没有推进。用于会话停止发问、或 worker 重启后补投。
    """
    rows = db.execute(
        text(
            "select conversation_id, tenant_id, user_id,"
            "       segment_through, last_task_turn"
            "  from conversation_memory_cursor"
            " where last_task_turn - segment_through > :lag_turns"
            "   and updated_at < now() - make_interval(secs => :stale_seconds)"
            " order by (last_task_turn - segment_through) desc"
            " limit :limit"
        ),
        {
            "lag_turns": max(1, int(lag_turns)),
            "stale_seconds": max(1, int(stale_seconds)),
            "limit": max(1, int(limit)),
        },
    ).mappings().all()
    return [dict(row) for row in rows]


def rebuild_watermarks(db: Session, conversation_id: uuid.UUID) -> MemoryCursor:
    """从各表重建水位；用于修复漂移或人工排查。"""
    data = db.execute(
        text(
            "select"
            "  coalesce((select max(end_turn) from conversation_summary_segments"
            "             where conversation_id = :cid and status = 'ACTIVE'), 0)"
            "    as segment_through,"
            "  coalesce((select max(source_turn) from conversation_memory_items"
            "             where conversation_id = :cid and status = 'ACTIVE'), 0)"
            "    as item_through_turn,"
            "  coalesce((select max(end_segment) from conversation_topic_summaries"
            "             where conversation_id = :cid and status = 'ACTIVE'), 0)"
            "    as topic_through_segment,"
            "  coalesce((select max(end_turn) from conversation_summary_segments"
            "             where conversation_id = :cid and status = 'ACTIVE'), 0)"
            "    as overview_covered_turn"
        ),
        {"cid": str(conversation_id)},
    ).mappings().first()
    if data is None:
        raise RuntimeError(f"cursor rebuild failed: {conversation_id}")
    advance_many(
        db,
        conversation_id,
        item_through_turn=int(data.get("item_through_turn") or 0),
        segment_through=int(data.get("segment_through") or 0),
        topic_through_segment=int(data.get("topic_through_segment") or 0),
        overview_covered_turn=int(data.get("overview_covered_turn") or 0),
    )
    cursor = get_cursor(db, conversation_id)
    if cursor is None:
        raise RuntimeError(f"cursor missing after rebuild: {conversation_id}")
    return cursor


def try_advisory_lock(db: Session, conversation_id: uuid.UUID) -> bool:
    """会话级互斥；同一会话的 memory_task 串行执行。"""
    locked = db.execute(
        text("select pg_try_advisory_xact_lock(hashtext(:key))"),
        {"key": f"memory_task:{conversation_id}"},
    ).scalar()
    return bool(locked)


_CLAIM_SQL = text(
    "update conversation_memory_queue q"
    "   set claimed_until = now() + make_interval(secs => :lease_seconds),"
    "       updated_at = now()"
    " where q.conversation_id = ("
    "   select conversation_id"
    "     from conversation_memory_queue"
    "    where claimed_until is null or claimed_until < now()"
    "    order by updated_at asc"
    "    limit 1"
    "    for update skip locked"
    " )"
    " returning q.conversation_id, q.tenant_id, q.user_id, q.target_turn,"
    "           q.rebuild_requested"
)


@dataclass(frozen=True)
class ClaimedTask:
    conversation_id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    target_turn: int
    rebuild_requested: bool = False


def claim_next(db: Session, *, lease_seconds: int = 90) -> ClaimedTask | None:
    """领取一个待补会话；多进程靠 SKIP LOCKED 协作，不会重复领取。"""
    row = db.execute(
        _CLAIM_SQL, {"lease_seconds": max(10, int(lease_seconds))}
    ).mappings().first()
    if not row:
        return None
    return ClaimedTask(
        conversation_id=uuid.UUID(str(row["conversation_id"])),
        tenant_id=uuid.UUID(str(row["tenant_id"])),
        user_id=uuid.UUID(str(row["user_id"])),
        target_turn=int(row["target_turn"]),
        rebuild_requested=bool(row.get("rebuild_requested")),
    )


def finish_task(
    db: Session,
    conversation_id: uuid.UUID,
    *,
    still_pending: bool,
) -> None:
    """任务收尾：补完则出队；未补完则清租约、留给下一轮。"""
    if still_pending:
        db.execute(
            text(
                "update conversation_memory_queue"
                "   set claimed_until = null, updated_at = now()"
                " where conversation_id = :conversation_id"
            ),
            {"conversation_id": str(conversation_id)},
        )
        return
    db.execute(
        text(
            "delete from conversation_memory_queue"
            " where conversation_id = :conversation_id"
        ),
        {"conversation_id": str(conversation_id)},
    )


def enqueue_task(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn: int,
    *,
    rebuild: bool = False,
) -> None:
    """并入队：同一会话只保留一行，目标任务轮次取最大值。

    ``rebuild`` 是显式的完整重建标记，与正常增量任务区分；一旦置位，要等到
    重建真正走完（任务完成并出队）才会清除。
    """
    db.execute(
        text(
            "insert into conversation_memory_queue ("
            "    conversation_id, tenant_id, user_id, target_turn, rebuild_requested"
            ") values ("
            "    :conversation_id, :tenant_id, :user_id, :turn, :rebuild"
            ") on conflict (conversation_id) do update set"
            "    target_turn = greatest("
            "        conversation_memory_queue.target_turn, excluded.target_turn),"
            "    rebuild_requested = ("
            "        conversation_memory_queue.rebuild_requested"
            "        or excluded.rebuild_requested),"
            "    updated_at = now()"
        ),
        {
            "conversation_id": str(conversation_id),
            "tenant_id": str(tenant_id),
            "user_id": str(user_id),
            "turn": max(0, int(turn)),
            "rebuild": bool(rebuild),
        },
    )

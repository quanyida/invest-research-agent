"""记忆 Worker 的积压与延迟指标。

只读现有表与进程内计数，不新建明细表、不引入监控基础设施：

* 队列侧：待处理数、最老等待时长、在租约内执行数、租约过期数；
* 会话侧：四个水位各自的差值。轮次水位和段水位单位不同，分开表达，
  不把 ``last_task_turn - topic_through_segment`` 这类跨单位相减算成一个数；
* Worker 侧：成功/失败/重试次数与耗时直方（进程内，重启清零）。

指标只用于发现"长期记忆落后于实际对话"，不参与业务判断。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

# 水位差超过这个阈值视为"落后"，用于告警日志。
LAG_WARN_TURNS = 30
LAG_WARN_SEGMENTS = 3


@dataclass
class WorkerCounters:
    """进程内计数；多副本时各自独立，聚合交给日志/外部采集。"""

    started: int = 0
    succeeded: int = 0
    failed: int = 0
    partial: int = 0
    deferred: int = 0
    total_seconds: float = 0.0
    max_seconds: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def observe(
        self,
        status: str,
        elapsed_seconds: float,
        *,
        reason: str = "",
    ) -> None:
        with self._lock:
            self.started += 1
            self.total_seconds += max(0.0, float(elapsed_seconds))
            self.max_seconds = max(self.max_seconds, float(elapsed_seconds))
            if status == "ok":
                self.succeeded += 1
            elif status == "deferred":
                self.deferred += 1
            elif status in ("failed", "skipped"):
                self.failed += 1
            else:
                self.partial += 1

    @property
    def average_seconds(self) -> float:
        if self.started <= 0:
            return 0.0
        return round(self.total_seconds / self.started, 3)

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "started": self.started,
                "succeeded": self.succeeded,
                "failed": self.failed,
                "partial": self.partial,
                "deferred": self.deferred,
                "average_seconds": self.average_seconds,
                "max_seconds": round(self.max_seconds, 3),
            }


COUNTERS = WorkerCounters()
_LAST_LOG_AT = 0.0
_LOG_EVERY_SECONDS = 60.0


_QUEUE_SQL = text(
    "select"
    "  count(*) filter (where claimed_until is null) as pending,"
    "  coalesce(max(extract(epoch from (now() - updated_at)))"
    "           filter (where claimed_until is null), 0) as oldest_wait_seconds,"
    "  count(*) filter (where claimed_until is not null"
    "                   and claimed_until >= now()) as in_flight,"
    "  count(*) filter (where claimed_until is not null"
    "                   and claimed_until < now()) as expired_leases"
    " from conversation_memory_queue"
)


def queue_metrics(db: Session) -> dict[str, Any]:
    """队列积压快照（不需要租户上下文：队列本身不含 RLS）。"""
    row = db.execute(_QUEUE_SQL).mappings().first()
    data = dict(row or {})
    return {
        "pending": int(data.get("pending") or 0),
        "oldest_wait_seconds": round(float(data.get("oldest_wait_seconds") or 0), 1),
        "in_flight": int(data.get("in_flight") or 0),
        "expired_leases": int(data.get("expired_leases") or 0),
    }


@dataclass(frozen=True)
class ConversationLag:
    conversation_id: str
    last_task_turn: int
    item_lag_turns: int
    segment_lag_turns: int
    topic_lag_segments: int
    overview_lag_turns: int
    segment_total: int

    @property
    def behind(self) -> bool:
        return (
            self.segment_lag_turns > LAG_WARN_TURNS
            or self.topic_lag_segments > LAG_WARN_SEGMENTS
            or self.overview_lag_turns > LAG_WARN_TURNS
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "last_task_turn": self.last_task_turn,
            "item_lag_turns": self.item_lag_turns,
            "segment_lag_turns": self.segment_lag_turns,
            "topic_lag_segments": self.topic_lag_segments,
            "overview_lag_turns": self.overview_lag_turns,
            "segment_total": self.segment_total,
            "behind": self.behind,
        }


_LAG_SQL = text(
    "select c.conversation_id, c.last_task_turn, c.item_through_turn,"
    "       c.segment_through, c.topic_through_segment, c.overview_covered_turn,"
    "       (select count(*) from conversation_summary_segments s"
    "         where s.conversation_id = c.conversation_id"
    "           and s.status = 'ACTIVE') as segment_total"
    "  from conversation_memory_cursor c"
    " where c.conversation_id = :conversation_id"
)


def conversation_lag(db: Session, conversation_id: Any) -> ConversationLag | None:
    """各记忆模块相对最新一轮的水位差，单位各自标注。"""
    row = db.execute(
        _LAG_SQL, {"conversation_id": str(conversation_id)}
    ).mappings().first()
    if row is None:
        return None
    data = dict(row)
    last = int(data.get("last_task_turn") or 0)
    item = int(data.get("item_through_turn") or 0)
    segment = int(data.get("segment_through") or 0)
    topic = int(data.get("topic_through_segment") or 0)
    overview = int(data.get("overview_covered_turn") or 0)
    total = int(data.get("segment_total") or 0)
    return ConversationLag(
        conversation_id=str(data["conversation_id"]),
        last_task_turn=last,
        item_lag_turns=max(0, last - item),
        # 阶段只吃已抽条目的轮次，所以它相对条目水位算差。
        segment_lag_turns=max(0, item - segment),
        topic_lag_segments=max(0, total - topic),
        overview_lag_turns=max(0, last - overview),
        segment_total=total,
    )


_BEHIND_SQL = text(
    "select c.conversation_id, c.last_task_turn, c.item_through_turn,"
    "       c.segment_through, c.overview_covered_turn"
    "  from conversation_memory_cursor c"
    " where (c.last_task_turn - c.item_through_turn) > :turns"
    "    or (c.item_through_turn - c.segment_through) > :turns"
    "    or (c.last_task_turn - c.overview_covered_turn) > :turns"
    " order by (c.last_task_turn - c.segment_through) desc"
    " limit :limit"
)


def conversations_behind(
    db: Session, *, turns: int = LAG_WARN_TURNS, limit: int = 20
) -> list[dict[str, Any]]:
    """落后超过阈值的会话（全局扫描，用于告警日志）。"""
    rows = db.execute(
        _BEHIND_SQL, {"turns": max(1, int(turns)), "limit": max(1, int(limit))}
    ).mappings().all()
    return [dict(row) for row in rows]


def log_worker_tick(metrics: dict[str, Any], *, force: bool = False) -> None:
    """把队列指标与计数按分钟级频率打到日志，避免每任务刷屏。"""
    global _LAST_LOG_AT
    now = time.monotonic()
    if not force and now - _LAST_LOG_AT < _LOG_EVERY_SECONDS:
        return
    _LAST_LOG_AT = now
    import logging

    logging.getLogger(__name__).info(
        "memory worker metrics: %s",
        {"queue": metrics, "worker": COUNTERS.as_dict()},
    )

"""消息删除/修改后的记忆失效与局部重建。

删除一条消息会让三类记忆同时不可信：

* Memory Items：直接引用该消息/该轮的条目 → ``INVALIDATED``；
* L1 段：覆盖范围与删除轮次相交的段 → ``INVALIDATED``，水位退回到第一个
  失效段之前，下次任务重算这一段及之后；
* L2 主题：引用失效段 → ``needs_rebuild=true``；
* 会话总览：覆盖范围跨过删除轮次 → ``overview_covered_turn`` 回退。

同时把会话标成 ``DIRTY``：读取路径只注入 ACTIVE 记忆，不会把已确认失效的
内容当依据；重建任务成功追平水位后才写回 ``ACTIVE``。修复失败保持 DIRTY，
下一轮任务继续重试。

本模块只改状态和水位，不物理删除任何行（审计可查）。
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from agent_service.memory import cursor as cursor_store

logger = logging.getLogger(__name__)

_ITEMS_INVALIDATE_SQL = text(
    "update conversation_memory_items"
    "   set status = 'INVALIDATED',"
    "       invalidated_reason = :reason,"
    "       updated_at = now()"
    " where conversation_id = :conversation_id"
    "   and status = 'ACTIVE'"
    "   and ("
    "        (:has_messages and source_message_id = any(:message_ids))"
    "     or (:has_turns and source_turn = any(:turns))"
    "   )"
)

_SEGMENTS_INVALIDATE_SQL = text(
    "update conversation_summary_segments"
    "   set status = 'INVALIDATED',"
    "       updated_at = now()"
    " where conversation_id = :conversation_id"
    "   and status = 'ACTIVE'"
    "   and start_turn <= :max_turn"
    "   and end_turn >= :min_turn"
    " returning segment_index, start_turn"
)

_TOPICS_INVALIDATE_SQL = text(
    "update conversation_topic_summaries"
    "   set needs_rebuild = true,"
    "       rebuild_reason = :reason,"
    "       updated_at = now()"
    " where conversation_id = :conversation_id"
    "   and status = 'ACTIVE'"
    "   and needs_rebuild = false"
    "   and start_segment <= :max_segment"
    "   and end_segment >= :min_segment"
)

_TURNS_FOR_MESSAGES_SQL = text(
    "select distinct source_turn"
    "  from conversation_memory_items"
    " where conversation_id = :conversation_id"
    "   and source_message_id = any(:message_ids)"
    "   and source_turn is not null"
)


@dataclass
class InvalidationResult:
    conversation_id: str
    items_invalidated: int = 0
    segments_invalidated: int = 0
    topics_marked: int = 0
    rewound: dict[str, int] = field(default_factory=dict)
    status: str = "DIRTY"
    turns: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "items_invalidated": self.items_invalidated,
            "segments_invalidated": self.segments_invalidated,
            "topics_marked": self.topics_marked,
            "rewound": dict(self.rewound),
            "status": self.status,
            "turns": list(self.turns),
        }


def _clean_turns(turns: Iterable[Any]) -> list[int]:
    return sorted({int(item) for item in turns if int(item) > 0})


def _clean_message_ids(message_ids: Iterable[Any]) -> list[str]:
    cleaned: list[str] = []
    for item in message_ids or []:
        try:
            cleaned.append(str(uuid.UUID(str(item))))
        except (TypeError, ValueError):
            continue
    return sorted(set(cleaned))


def invalidate_memory(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_ids: Sequence[Any] = (),
    turns: Sequence[Any] = (),
    reason: str = "message_deleted",
) -> InvalidationResult:
    """把受删除影响的三类记忆标为失效，并把水位退回到可重算的位置。"""
    cleaned_ids = _clean_message_ids(message_ids)
    cleaned_turns = _clean_turns(turns)
    if not cleaned_ids and not cleaned_turns:
        raise ValueError("invalidate_memory requires message_ids or turns")

    cursor_store.ensure_cursor(db, tenant_id, user_id, conversation_id)

    if not cleaned_turns and cleaned_ids:
        # 从条目反查这些消息属于哪一轮；查不到说明删的消息没产出条目，
        # 只做条目失效，不动水位。
        rows = db.execute(
            _TURNS_FOR_MESSAGES_SQL,
            {
                "conversation_id": str(conversation_id),
                "message_ids": cleaned_ids,
            },
        ).scalars().all()
        cleaned_turns = _clean_turns(rows)

    result = InvalidationResult(
        conversation_id=str(conversation_id), turns=list(cleaned_turns)
    )

    updated = db.execute(
        _ITEMS_INVALIDATE_SQL,
        {
            "conversation_id": str(conversation_id),
            "reason": reason,
            "has_messages": bool(cleaned_ids),
            "message_ids": cleaned_ids or ["00000000-0000-0000-0000-000000000000"],
            "has_turns": bool(cleaned_turns),
            "turns": cleaned_turns or [-1],
        },
    )
    result.items_invalidated = max(0, int(updated.rowcount or 0))

    if not cleaned_turns:
        # 定位不到轮次：条目已失效，但没有可靠的重算范围，不臆测水位。
        cursor_store.set_status(db, conversation_id, "DIRTY", reason)
        logger.warning(
            "memory invalidated without turn range: conversation=%s ids=%s",
            conversation_id,
            cleaned_ids,
        )
        return result

    min_turn = min(cleaned_turns)
    max_turn = max(cleaned_turns)

    segments = db.execute(
        _SEGMENTS_INVALIDATE_SQL,
        {
            "conversation_id": str(conversation_id),
            "min_turn": min_turn,
            "max_turn": max_turn,
        },
    ).mappings().all()
    result.segments_invalidated = len(segments)

    if segments:
        min_segment = min(int(row["segment_index"]) for row in segments)
        # 回退到第一个失效段的起点之前：那一段及之后都会重算。
        rewind_segment_to = min(int(row["start_turn"]) for row in segments) - 1
        topics = db.execute(
            _TOPICS_INVALIDATE_SQL,
            {
                "conversation_id": str(conversation_id),
                "reason": reason,
                "min_segment": min_segment,
                "max_segment": max(int(row["segment_index"]) for row in segments),
            },
        )
        result.topics_marked = max(0, int(topics.rowcount or 0))
    else:
        rewind_segment_to = min_turn - 1

    rewind = {
        "item_through_turn": min_turn - 1,
        "segment_through": max(0, rewind_segment_to),
        "overview_covered_turn": min_turn - 1,
    }
    cursor_store.rewind(db, conversation_id, **rewind)
    result.rewound = rewind

    cursor_store.set_status(db, conversation_id, "DIRTY", reason)
    logger.info("memory invalidated: %s", result.as_dict())
    return result


def mark_active_after_repair(
    db: Session, conversation_id: uuid.UUID
) -> bool:
    """修复任务追平后写回 ACTIVE；只清 DIRTY，不动其他状态。"""
    cursor = cursor_store.get_cursor(db, conversation_id)
    if cursor is None or cursor.status != "DIRTY":
        return False
    cursor_store.set_status(db, conversation_id, "ACTIVE", None)
    return True

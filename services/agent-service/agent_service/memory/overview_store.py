"""会话总览的独立存储（``conversation_memory_overview``）。

总览不再写进 ``conversation_memories.agent_state``：worker 异步刷新时，
agent 可能正在写同一份 AgentState JSONB，两者会互相覆盖。总览是派生数据，
独立成表后读写都不需要参与 AgentState 的版本竞争。
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def get_overview(db: Session, conversation_id: uuid.UUID) -> dict[str, Any] | None:
    row = db.execute(
        text(
            "select conversation_id, body, covered_turn, version,"
            "       source_segment_through"
            "  from conversation_memory_overview"
            " where conversation_id = :conversation_id"
        ),
        {"conversation_id": str(conversation_id)},
    ).mappings().first()
    return dict(row) if row else None


def upsert_overview(
    db: Session,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    body: str,
    covered_turn: int,
    source_segment_through: int,
) -> None:
    db.execute(
        text(
            "insert into conversation_memory_overview ("
            "    conversation_id, tenant_id, user_id, body,"
            "    covered_turn, source_segment_through, version"
            ") values ("
            "    :conversation_id, :tenant_id, :user_id, :body,"
            "    :covered_turn, :source_segment_through, 1"
            ") on conflict (conversation_id) do update set"
            "    body = excluded.body,"
            "    covered_turn = greatest("
            "        conversation_memory_overview.covered_turn,"
            "        excluded.covered_turn),"
            "    source_segment_through = greatest("
            "        conversation_memory_overview.source_segment_through,"
            "        excluded.source_segment_through),"
            "    version = conversation_memory_overview.version + 1,"
            "    updated_at = now()"
        ),
        {
            "conversation_id": str(conversation_id),
            "tenant_id": str(tenant_id),
            "user_id": str(user_id),
            "body": str(body or "").strip(),
            "covered_turn": max(0, int(covered_turn)),
            "source_segment_through": max(0, int(source_segment_through)),
        },
    )

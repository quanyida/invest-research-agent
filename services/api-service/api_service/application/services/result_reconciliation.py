"""按 message_id 把 Agent 最新尝试的最终结果幂等回填进 API 侧的消息。

跨库没有共享事务：Agent 只保证 ``run_results`` 可重复读取，API 负责把结果
写进消息，并且重复执行不会重复计数。这些测试覆盖成功 / 降级 / 失败 /
未就绪 / Agent 不可用几条分支。
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select, text

from api_service.application.services import message_state
from api_service.clients.agent_client import AgentServiceError, get_agent_client
from api_service.core.config import get_settings
from api_service.infrastructure.database.models import Message
from api_service.infrastructure.database.session import (
    api_session_scope as session_scope,
    api_tenant_scope as tenant_scope,
)
from packages.contracts import RunResult

logger = logging.getLogger(__name__)

SUCCESS_STATUSES = message_state.SUCCESS_STATUSES
FAILURE_STATUSES = message_state.FAILURE_STATUSES
PENDING_STATUSES = message_state.PENDING_STATUSES


def _merge_meta(message: Message, result: RunResult) -> dict[str, Any]:
    return message_state.merge_meta(message, result)


def apply_run_result(db: Any, message: Message | None, result: RunResult) -> bool:
    return message_state.apply_run_result(db, message, result)


def _fetch_result(
    agent: Any,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
) -> RunResult | None:
    return agent.get_result_by_message(tenant_id, user_id, message_id)
def reconcile_message(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    client: Any | None = None,
) -> bool:
    """取回一条消息对应 run 的结果并回填；Agent 不可用时返回 False。"""
    agent = client or get_agent_client()
    with tenant_scope(tenant_id, user_id) as db:
        message = db.scalar(select(Message).where(Message.id == message_id))
        if message is None or message.status not in PENDING_STATUSES:
            return False

    try:
        # 网络调用放在事务外：不要握着行锁等 Agent。
        result = _fetch_result(agent, tenant_id, user_id, message_id)
    except AgentServiceError as exc:
        logger.warning("skip reconcile for message %s: %s", message_id, exc)
        return False
    if result is None:
        return False

    with tenant_scope(tenant_id, user_id) as db:
        message = db.scalar(
            select(Message).where(Message.id == message_id).with_for_update()
        )
        return apply_run_result(db, message, result)

def pending_reconcile_messages(limit: int = 50) -> list[dict[str, Any]]:
    """跨租户列出仍停在 queued/running 的助手消息（messages 是 FORCE RLS）。"""
    with session_scope() as db:
        rows = db.execute(
            text(
                "select tenant_id, user_id, message_id"
                "  from pending_reconcile_messages(:limit)"
            ),
            {"limit": max(1, int(limit))},
        ).mappings().all()
    return [dict(row) for row in rows]

def pending_orphan_messages(
    limit: int = 50,
    threshold_seconds: float = 90,
) -> list[dict[str, Any]]:
    with session_scope() as db:
        rows = db.execute(
            text(
                "select tenant_id, user_id, message_id, request_id"
                "  from pending_orphan_messages(:limit, :threshold)"
            ),
            {
                "limit": max(1, int(limit)),
                "threshold": max(0.0, float(threshold_seconds)),
            },
        ).mappings().all()
    return [dict(row) for row in rows]


def reconcile_orphans(limit: int = 50, threshold_seconds: float = 90) -> int:
    """只把 Agent 确认不存在的超时 running 消息标为异常。"""
    agent = get_agent_client()
    marked = 0
    for row in pending_orphan_messages(limit, threshold_seconds):
        try:
            if reconcile_message(
                row["tenant_id"], row["user_id"], row["message_id"], client=agent
            ):
                continue
            run = agent.run_for_message(
                row["tenant_id"], row["user_id"], row["message_id"]
            )
            if run is not None:
                continue
            if message_state.mark_orphaned(
                row["tenant_id"],
                row["user_id"],
                row["message_id"],
                row["request_id"],
            ):
                marked += 1
        except AgentServiceError:
            logger.warning(
                "agent service unavailable; skip orphan check for %s",
                row["message_id"],
                exc_info=True,
            )
        except Exception:
            logger.exception("orphan reconcile failed for %s", row["message_id"])
    return marked


def reconcile_pending_results(
    limit: int = 50,
    *,
    orphan_threshold_seconds: float | None = None,
) -> int:
    """先恢复投递，再补偿结果，最后确认并处理孤儿消息。"""
    from api_service.application.services.submission_recovery import recover_pending_submissions

    reconciled = recover_pending_submissions(limit)
    for row in pending_reconcile_messages(limit):
        try:
            if reconcile_message(row["tenant_id"], row["user_id"], row["message_id"]):
                reconciled += 1
        except Exception:
            logger.exception("reconcile message %s failed", row["message_id"])
    threshold = (
        float(get_settings().orphan_threshold_seconds)
        if orphan_threshold_seconds is None
        else float(orphan_threshold_seconds)
    )
    reconciled += reconcile_orphans(limit, threshold)
    return reconciled

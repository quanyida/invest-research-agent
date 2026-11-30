"""按 message_id 把 Agent 最新尝试的最终结果幂等回填进 API 侧的消息。

跨库没有共享事务：Agent 只保证 ``run_results`` 可重复读取，API 负责把结果
写进消息，并且重复执行不会重复计数。这些测试覆盖成功 / 降级 / 失败 /
未就绪 / Agent 不可用几条分支。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text

from api_service.clients.agent_client import AgentServiceError, get_agent_client
from api_service.infrastructure.database.session import api_session_scope as session_scope, api_tenant_scope as tenant_scope
from api_service.infrastructure.database.models import Message
from api_service.domain.message_status import apply_failed_status
from api_service.domain.message_text import message_preview
from packages.contracts import RunResult

logger = logging.getLogger(__name__)

SUCCESS_STATUSES = {"done", "degraded"}
FAILURE_STATUSES = {"failed", "error", "cancelled"}
PENDING_STATUSES = {"queued", "running"}

def _usage_counts(result: RunResult) -> dict[str, int]:
    usage = result.usage if isinstance(result.usage, dict) else {}
    return {
        "tool_calls": int(usage.get("tool_calls") or 0),
        "llm_calls": int(usage.get("llm_calls") or 0),
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "elapsed_ms": int(usage.get("elapsed_ms") or 0),
    }

def _merge_meta(message: Message, result: RunResult) -> dict[str, Any]:
    previous = message.meta if isinstance(message.meta, dict) else {}
    merged = {**previous, **(result.meta or {})}
    merged.pop("queued", None)
    merged.pop("run_id", None)
    merged.pop("previous_run_id", None)
    merged["run_type"] = result.run_type
    if result.turn is not None:
        merged["turn"] = int(result.turn)
    return merged
def _touch_conversation(db: Any, message: Message, preview: str) -> None:
    """会话列表的摘要列没有 ORM 映射（008 才加的列），只能走原生 SQL。"""
    db.execute(
        text(
            "update conversations "
            "set updated_at = now(), "
            "    last_message_preview = coalesce(nullif(:preview, ''), last_message_preview), "
            "    message_count = (select count(*) from messages where conversation_id = :id) "
            "where id = :id"
        ),
        {"preview": preview, "id": str(message.conversation_id)},
    )

def _touch_usage(db: Any, message: Message, result: RunResult, failed: bool) -> None:
    counts = _usage_counts(result)
    db.execute(
        text(
            "insert into usage_daily (tenant_id, user_id, day, questions, tool_calls, llm_calls, failed, prompt_tokens, completion_tokens, total_latency_ms) "
            "values (:tenant_id, :user_id, current_date, 1, :tool_calls, :llm_calls, :failed, :prompt_tokens, :completion_tokens, :total_latency_ms) "
            "on conflict (tenant_id, user_id, day) do update set "
            "questions = usage_daily.questions + 1, "
            "tool_calls = usage_daily.tool_calls + excluded.tool_calls, "
            "llm_calls = usage_daily.llm_calls + excluded.llm_calls, "
            "failed = usage_daily.failed + excluded.failed, "
            "prompt_tokens = usage_daily.prompt_tokens + excluded.prompt_tokens, "
            "completion_tokens = usage_daily.completion_tokens + excluded.completion_tokens, "
            "total_latency_ms = usage_daily.total_latency_ms + excluded.total_latency_ms"
        ),
        {
            "tenant_id": str(message.tenant_id),
            "user_id": str(message.user_id),
            "tool_calls": counts["tool_calls"],
            "llm_calls": counts["llm_calls"],
            "failed": 1 if failed else 0,
            "prompt_tokens": counts["prompt_tokens"],
            "completion_tokens": counts["completion_tokens"],
            "total_latency_ms": counts["elapsed_ms"],
        },
    )
def apply_run_result(db: Any, message: Message | None, result: RunResult) -> bool:
    """在调用方事务内把一条终态结果写进消息；已终态的消息不动。

    返回 True 表示消息状态确实推进了（调用方据此累加补偿计数）。
    """
    if message is None or message.status not in PENDING_STATUSES:
        return False
    if str(result.request_id) != str(message.request_id):
        return False

    if result.status in SUCCESS_STATUSES and not result.result_ready:
        # run 已终态但 run_results 还没写：只推进排队态，不能把空 answer 当完成。
        if message.status == "queued":
            message.status = "running"
            message.updated_at = datetime.now(timezone.utc)
            return True
        return False

    if result.status in FAILURE_STATUSES:
        error = result.error or {}
        code = str(error.get("code") or "RUN_FAILED")
        detail = str(error.get("message") or "回答生成失败，请重试。")
        if not apply_failed_status(message, result.status, code, detail):
            return False
        message.meta = _merge_meta(message, result)
        failed = True
    elif result.status in SUCCESS_STATUSES:
        message.content = result.answer
        message.status = result.status
        message.meta = _merge_meta(message, result)
        message.updated_at = datetime.now(timezone.utc)
        failed = result.status != "done"
    else:
        # 仍在执行，或已终态但结果行没写成：只能把排队态推进到 running。
        if message.status == "queued":
            message.status = "running"
            message.updated_at = datetime.now(timezone.utc)
            return True
        return False

    _touch_conversation(db, message, message_preview(message.content))
    _touch_usage(db, message, result, failed)
    return True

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

def reconcile_pending_results(limit: int = 50) -> int:
    """先恢复投递，再补偿结果；返回本轮真正推进状态的消息条数。"""
    from api_service.application.services.submission_recovery import recover_pending_submissions

    reconciled = recover_pending_submissions(limit)
    for row in pending_reconcile_messages(limit):
        try:
            if reconcile_message(row["tenant_id"], row["user_id"], row["message_id"]):
                reconciled += 1
        except Exception:
            logger.exception("reconcile message %s failed", row["message_id"])
    return reconciled
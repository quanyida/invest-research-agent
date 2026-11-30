from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text

from api_service.domain.message_status import (
    FAILURE_STATUSES,
    PENDING_STATUSES,
    SUCCESS_STATUSES,
    apply_run_result as apply_result_to_row,
    apply_submission_delivered as apply_delivered_to_row,
    apply_submission_unknown as apply_unknown_to_row,
    fail_current_attempt,
    mark_orphaned as mark_orphaned_on_row,
    merge_meta,
    reset_for_retry as reset_row_for_retry,
)
from api_service.domain.message_text import message_preview
from api_service.infrastructure.database.models import Message
from api_service.infrastructure.database.session import api_tenant_scope as tenant_scope
from packages.contracts import RunResult


def retry_at(attempts: int) -> datetime:
    return datetime.now(timezone.utc) + timedelta(
        seconds=min(300, 2 ** min(max(1, attempts), 8))
    )


def build_assistant_message(
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    run_type: str,
    turn: int,
    user_message_id: uuid.UUID,
    created_at: datetime,
) -> Message:
    return Message(
        id=message_id,
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_id=conversation_id,
        request_id=request_id,
        client_request_id=None,
        role="assistant",
        content="",
        status="queued",
        submission_status="pending",
        meta={
            "run_type": run_type,
            "run_creation_reason": "new_turn",
            "turn": int(turn),
            "queued": True,
            "user_message_id": str(user_message_id),
        },
        created_at=created_at,
    )


def _locked_message(
    db: Any,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
) -> Message | None:
    return db.scalar(
        select(Message)
        .where(
            Message.tenant_id == tenant_id,
            Message.user_id == user_id,
            Message.id == message_id,
            Message.role == "assistant",
        )
        .with_for_update()
    )


def reset_for_retry(
    db: Any,
    message: Message,
    request_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> bool:
    return reset_row_for_retry(message, request_id, now or datetime.now(timezone.utc))


def _usage_counts(result: RunResult) -> dict[str, int]:
    usage = result.usage if isinstance(result.usage, dict) else {}
    return {
        "tool_calls": int(usage.get("tool_calls") or 0),
        "llm_calls": int(usage.get("llm_calls") or 0),
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "elapsed_ms": int(usage.get("elapsed_ms") or 0),
    }


def _touch_conversation(db: Any, message: Message) -> None:
    db.execute(
        text(
            "update conversations "
            "set updated_at = now(), "
            "    last_message_preview = coalesce(nullif(:preview, ''), last_message_preview), "
            "    message_count = (select count(*) from messages where conversation_id = :id) "
            "where id = :id"
        ),
        {
            "preview": message_preview(message.content),
            "id": str(message.conversation_id),
        },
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


def apply_run_result(
    db: Any,
    message: Message | None,
    result: RunResult,
    *,
    now: datetime | None = None,
) -> bool:
    changed = apply_result_to_row(message, result, now or datetime.now(timezone.utc))
    if not changed or message is None:
        return False
    terminal = result.status in FAILURE_STATUSES or (
        result.status in SUCCESS_STATUSES and result.result_ready
    )
    if terminal:
        _touch_conversation(db, message)
        _touch_usage(db, message, result, result.status != "done")
    return True


def mark_submission_unknown(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    error: str,
) -> bool:
    with tenant_scope(tenant_id, user_id) as db:
        message = _locked_message(db, tenant_id, user_id, message_id)
        if message is None:
            return False
        now = datetime.now(timezone.utc)
        attempts = int(message.submission_attempts or 0) + 1
        return apply_unknown_to_row(
            message,
            request_id,
            error,
            retry_at(attempts),
            now,
        )


def mark_submission_delivered(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    *,
    run_status: str | None = None,
) -> bool:
    with tenant_scope(tenant_id, user_id) as db:
        message = _locked_message(db, tenant_id, user_id, message_id)
        if message is None:
            return False
        return apply_delivered_to_row(
            message,
            request_id,
            datetime.now(timezone.utc),
            run_status,
        )


def mark_failed(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    status: str,
    code: str,
    message: str,
) -> bool:
    with tenant_scope(tenant_id, user_id) as db:
        row = _locked_message(db, tenant_id, user_id, message_id)
        changed = fail_current_attempt(
            row,
            request_id,
            status,
            code,
            message,
            datetime.now(timezone.utc),
        )
        if changed and row is not None:
            _touch_conversation(db, row)
        return changed


def mark_orphaned(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
) -> bool:
    with tenant_scope(tenant_id, user_id) as db:
        row = _locked_message(db, tenant_id, user_id, message_id)
        changed = mark_orphaned_on_row(
            row,
            request_id,
            datetime.now(timezone.utc),
        )
        if changed and row is not None:
            _touch_conversation(db, row)
        return changed


__all__ = [
    "PENDING_STATUSES",
    "apply_run_result",
    "build_assistant_message",
    "mark_failed",
    "mark_orphaned",
    "mark_submission_delivered",
    "mark_submission_unknown",
    "merge_meta",
    "reset_for_retry",
    "retry_at",
]

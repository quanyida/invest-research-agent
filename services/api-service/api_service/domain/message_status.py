from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol

from api_service.domain.message_text import failed_message_payload

PENDING_STATUSES = {"queued", "running"}
SUCCESS_STATUSES = {"done"}
FAILURE_STATUSES = {"failed", "error", "cancelled"}


class _MessageLike(Protocol):
    status: str
    content: str
    meta: Any
    request_id: Any
    submission_status: str
    submission_attempts: int
    submission_last_error: str | None
    submission_next_retry_at: datetime | None
    submission_lease_until: datetime | None
    submission_lease_owner: str | None
    updated_at: datetime


def _same_request(row: _MessageLike | None, request_id: Any) -> bool:
    return row is not None and str(row.request_id) == str(request_id)


def apply_failed_status(
    row: _MessageLike | None,
    status: str,
    code: str,
    message: str,
) -> bool:
    if row is None or row.status not in PENDING_STATUSES:
        return False
    content, meta = failed_message_payload(code, message)
    row.content = content
    row.status = status
    previous = row.meta if isinstance(row.meta, dict) else {}
    row.meta = {**previous, **meta}
    row.updated_at = datetime.now(timezone.utc)
    return True


def fail_current_attempt(
    row: _MessageLike | None,
    request_id: Any,
    status: str,
    code: str,
    message: str,
    now: datetime,
) -> bool:
    if not _same_request(row, request_id):
        return False
    if not apply_failed_status(row, status, code, message):
        return False
    row.updated_at = now
    return True


def apply_submission_unknown(
    row: _MessageLike | None,
    request_id: Any,
    error: str,
    next_retry_at: datetime,
    now: datetime,
) -> bool:
    if not _same_request(row, request_id):
        return False
    if row.submission_status == "delivered":
        return False
    row.submission_status = "unknown"
    row.submission_attempts = int(row.submission_attempts or 0) + 1
    row.submission_last_error = error[:500]
    row.submission_next_retry_at = next_retry_at
    row.updated_at = now
    return True


def apply_submission_delivered(
    row: _MessageLike | None,
    request_id: Any,
    now: datetime,
    run_status: str | None = None,
) -> bool:
    if not _same_request(row, request_id):
        return False
    if row.submission_status not in {"pending", "unknown", "delivered"}:
        return False
    row.submission_status = "delivered"
    row.submission_last_error = None
    row.submission_next_retry_at = None
    row.submission_lease_until = None
    row.submission_lease_owner = None
    if run_status == "running" and row.status == "queued":
        row.status = "running"
    row.updated_at = now
    return True


def merge_meta(row: _MessageLike, result: Any) -> dict[str, Any]:
    previous = row.meta if isinstance(row.meta, dict) else {}
    merged = {**previous, **(result.meta or {})}
    merged.pop("queued", None)
    merged.pop("run_id", None)
    merged.pop("previous_run_id", None)
    if "research_progress" not in (result.meta or {}):
        merged.pop("research_progress", None)
    merged["run_type"] = result.run_type
    if result.turn is not None:
        merged["turn"] = int(result.turn)
    return merged


def apply_run_result(row: _MessageLike | None, result: Any, now: datetime) -> bool:
    if row is None or row.status not in PENDING_STATUSES:
        return False
    if str(result.request_id) != str(row.request_id):
        return False

    if result.status in SUCCESS_STATUSES and not result.result_ready:
        if row.status != "queued":
            return False
        row.status = "running"
        row.updated_at = now
        return True

    if result.status in FAILURE_STATUSES:
        error = result.error or {}
        code = str(error.get("code") or "RUN_FAILED")
        detail = str(error.get("message") or "回答生成失败，请重试。")
        if not apply_failed_status(row, result.status, code, detail):
            return False
        row.meta = merge_meta(row, result)
        row.updated_at = now
        return True

    if result.status in SUCCESS_STATUSES:
        row.content = result.answer
        row.status = result.status
        row.meta = merge_meta(row, result)
        row.updated_at = now
        return True

    if row.status == "queued":
        row.status = "running"
        row.updated_at = now
        return True
    return False


def reset_for_retry(
    row: _MessageLike | None,
    request_id: Any,
    now: datetime,
) -> bool:
    if row is None or row.status not in FAILURE_STATUSES:
        return False
    meta = row.meta if isinstance(row.meta, dict) else {}
    row.request_id = request_id
    row.status = "queued"
    row.content = ""
    row.submission_status = "pending"
    row.submission_attempts = 0
    row.submission_last_error = None
    row.submission_next_retry_at = None
    row.submission_lease_until = None
    row.submission_lease_owner = None
    row.meta = {
        **{key: value for key, value in meta.items() if key not in {"run_id", "previous_run_id", "research_progress"}},
        "run_type": str(meta.get("run_type") or "chat"),
        "run_creation_reason": "user_retry",
        "turn": int(meta.get("turn") or 1),
        "queued": True,
        "retry_count": int(meta.get("retry_count") or 0) + 1,
    }
    row.meta.pop("error", None)
    row.updated_at = now
    return True


def mark_orphaned(
    row: _MessageLike | None,
    request_id: Any,
    now: datetime,
) -> bool:
    if not _same_request(row, request_id) or row.status != "running":
        return False
    return fail_current_attempt(
        row,
        request_id,
        "failed",
        "CHAT_ORPHANED",
        "执行中断，请重试。",
        now,
    )

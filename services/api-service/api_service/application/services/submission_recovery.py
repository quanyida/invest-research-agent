from __future__ import annotations

import logging
import uuid
from datetime import datetime

from sqlalchemy import select, text

from api_service.application.services import message_state
from api_service.clients.agent_client import AgentServiceError, get_agent_client
from api_service.infrastructure.database.models import Message
from api_service.infrastructure.database.session import (
    api_session_scope as session_scope,
    api_tenant_scope as tenant_scope,
)
from packages.contracts import RunCreateRequest

logger = logging.getLogger(__name__)


def retry_at(attempts: int) -> datetime:
    return message_state.retry_at(attempts)


def mark_submission_unknown(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    error: str,
) -> bool:
    return message_state.mark_submission_unknown(
        tenant_id, user_id, message_id, request_id, error
    )


def mark_submission_delivered(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    *,
    run_status: str | None = None,
) -> bool:
    return message_state.mark_submission_delivered(
        tenant_id,
        user_id,
        message_id,
        request_id,
        run_status=run_status,
    )


def _submission_payload(db, tenant_id, user_id, message):
    meta = message.meta if isinstance(message.meta, dict) else {}
    user_message_id = meta.get("user_message_id")
    if not user_message_id:
        return None
    user_message = db.scalar(
        select(Message).where(
            Message.tenant_id == tenant_id,
            Message.user_id == user_id,
            Message.id == uuid.UUID(str(user_message_id)),
            Message.role == "user",
        )
    )
    if user_message is None:
        return None
    run_type = str(meta.get("run_type") or "chat")
    creation_reason = meta.get("run_creation_reason")
    if creation_reason not in {"new_turn", "regenerate", "user_retry"}:
        creation_reason = "user_retry" if int(meta.get("retry_count") or 0) > 0 else "new_turn"
    return RunCreateRequest(
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_id=message.conversation_id,
        message_id=message.id,
        request_id=message.request_id,
        creation_reason=creation_reason,
        question=user_message.content,
        turn=int(meta["turn"]) if meta.get("turn") else None,
        client_request_id=user_message.client_request_id,
    ), run_type


def recover_submission(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    client=None,
) -> bool:
    agent = client or get_agent_client()
    with tenant_scope(tenant_id, user_id) as db:
        message = db.scalar(select(Message).where(Message.id == message_id))
        if message is None or message.submission_status not in {"pending", "unknown"}:
            return False
        loaded = _submission_payload(db, tenant_id, user_id, message)
        if loaded is None:
            return False
        payload, run_type = loaded

    try:
        run = agent.create_run(run_type, payload)
    except AgentServiceError as exc:
        message_state.mark_submission_unknown(
            tenant_id, user_id, message_id, payload.request_id, exc.message
        )
        return False

    if not message_state.mark_submission_delivered(
        tenant_id,
        user_id,
        message_id,
        payload.request_id,
        run_status=run.status if run is not None else None,
    ):
        return False
    if run is not None and run.status in {"done", "degraded", "failed", "error", "cancelled"}:
        from api_service.application.services.result_reconciliation import reconcile_message

        reconcile_message(tenant_id, user_id, message_id, client=agent)
    return True


def claim_submission_recoveries(limit: int = 50, lease_seconds: int = 60) -> list[dict]:
    owner = uuid.uuid4().hex
    with session_scope() as db:
        rows = db.execute(
            text("select * from claim_submission_recoveries(:limit, :owner, :lease)"),
            {"limit": max(1, int(limit)), "owner": owner, "lease": max(1, int(lease_seconds))},
        ).mappings().all()
    return [dict(row) for row in rows]


def recover_pending_submissions(limit: int = 50) -> int:
    recovered = 0
    for row in claim_submission_recoveries(limit):
        try:
            if recover_submission(row["tenant_id"], row["user_id"], row["message_id"]):
                recovered += 1
        except Exception:
            logger.exception("submission recovery failed for %s", row["message_id"])
    return recovered

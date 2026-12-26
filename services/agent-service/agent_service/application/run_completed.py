"""Consume RunCompleted. Neither handler runs on the answer delivery path."""
from __future__ import annotations

import asyncio
import logging

import psycopg
from sqlalchemy import text
from sqlalchemy.engine import make_url

from agent_service.agents import summary_service as summary
from agent_service.agents.memory_service import memory_writer_from_settings
from agent_service.infrastructure.database.session import agent_tenant_scope
from agent_service.infrastructure.events import outbox

logger = logging.getLogger(__name__)
POLL_SECONDS = 2


def _summary_job(settings, event: dict):
    if not (settings.conversation_summary_enabled and settings.llm_api_key):
        return None
    scope = {k: event[k] for k in ("tenant_id", "user_id", "conversation_id")}
    export = summary._client_for(settings).fetch_rows(**scope)
    if not export.complete:
        raise summary.NotReady("API pagination incomplete")
    turns = summary.schema.complete_turns(export.rows)
    target = next((t for t in turns if t["message_id"] == str(event["message_id"])), None)
    if target is None:
        raise summary.NotReady("API has not projected the completed turn")
    if target["request_id"] != str(event["request_id"]):
        # An earlier result may still be displayed during regeneration; a genuinely
        # newer canonical result is handled by its own RunCompleted, not this one.
        with agent_tenant_scope(scope["tenant_id"], scope["user_id"]) as db:
            superseded = db.execute(text("""
                select exists(select 1 from chat_runs where conversation_id=:conversation_id
                    and message_id=:message_id and cast(request_id as text)=:canonical_request
                    and status='done' and finished_at > :completed_at)
            """), {**scope, "message_id": event["message_id"],
                    "canonical_request": target["request_id"], "completed_at": event["completed_at"]}).scalar()
        if superseded:
            return None
        raise summary.NotReady("API still has the previous result for this message")
    parts = summary.schema.partition(turns)
    if not parts:
        return None
    latest = turns[-1]

    def apply(db) -> None:
        existing = {r["source_digest"] for r in summary._segments(db, scope, parts)}
        invalid = summary._invalid_digests(db, scope, str(settings.llm_model))
        if all(p.fingerprint in existing or p.fingerprint in invalid for p in parts):
            return
        db.execute(text("""
            insert into conversation_summary_jobs (
                tenant_id, user_id, conversation_id, target_message_id, target_request_id
            ) values (:tenant_id, :user_id, :conversation_id, :message_id, :request_id)
            on conflict (tenant_id, user_id, conversation_id) do update
            set target_message_id=excluded.target_message_id,
                target_request_id=excluded.target_request_id,
                revision=conversation_summary_jobs.revision+1, attempts=0, available_at=now()
            where conversation_summary_jobs.target_request_id
                is distinct from excluded.target_request_id
        """), {**scope, "message_id": latest["message_id"], "request_id": latest["request_id"]})
    return apply


async def _submit_memory(settings, event: dict) -> None:
    if not event["memory_eligible"]:
        return
    writer = memory_writer_from_settings(
        settings, user_id=str(event["user_id"]), tenant_id=str(event["tenant_id"]),
        conversation_id_provider=lambda: str(event["conversation_id"]),
        request_id_provider=lambda: str(event["request_id"]),
        turn_provider=lambda: event["turn"],
    )
    if writer is not None:
        # The existing /turns protocol sends references only; request_id is a
        # durable idempotency key verified by the Memory Service DB.
        # HTTP is outside the Agent DB transaction, including on retry.
        if await writer.write_turn(str(event["user_id"]), "", "") is None:
            raise RuntimeError("Memory Service did not acknowledge the turn")


async def dispatch_one(settings) -> bool:
    event = await asyncio.to_thread(outbox.claim)
    if event is None:
        return False
    errors = []
    if (event["event_type"], event["payload_version"]) != ("RunCompleted", 1):
        await asyncio.to_thread(outbox.finish, event, "UnsupportedEventVersion")
        return True
    for name in ("memory", "summary"):
        try:
            if await asyncio.to_thread(outbox.consumed, event, name):
                continue
            apply = None
            if name == "memory":
                await _submit_memory(settings, event)
            else:
                apply = await asyncio.to_thread(_summary_job, settings, event)
            if not await asyncio.to_thread(outbox.record_consumption, event, name, apply):
                return True  # A newer claimant owns the event; do not mark it failed.
        except summary.NotReady as exc:
            errors.append(f"{name}:NotReady")
            logger.debug("outbox summary not ready for %s (%s)", event["event_id"], exc)
        except Exception as exc:
            errors.append(f"{name}:{type(exc).__name__}")
            logger.warning("outbox consumer %s failed for %s (%s)", name, event["event_id"], type(exc).__name__)
    await asyncio.to_thread(outbox.finish, event, ",".join(errors) or None)
    return True


async def outbox_loop(settings, stopping: asyncio.Event) -> None:
    dsn = make_url(settings.agent_database_url).set(drivername="postgresql").render_as_string(hide_password=False)
    listener = None
    try:
        while not stopping.is_set():
            try:
                if listener is None and getattr(settings, "event_listen_enabled", True):
                    try:
                        listener = await psycopg.AsyncConnection.connect(
                            dsn, autocommit=True, connect_timeout=POLL_SECONDS)
                        await listener.execute(f"LISTEN {outbox.CHANNEL}")
                    except (psycopg.Error, OSError):
                        if listener is not None:
                            await listener.close()
                        listener = None
                if await dispatch_one(settings):
                    continue
                if listener is not None:
                    notifications = listener.notifies(timeout=POLL_SECONDS, stop_after=1)
                    try:
                        await anext(notifications, None)
                    finally:
                        await notifications.aclose()
                    continue
            except (psycopg.Error, OSError):
                if listener is not None:
                    await listener.close()
                listener = None
            except Exception as exc:
                logger.warning("outbox queue unavailable (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stopping.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                pass
    finally:
        if listener is not None:
            await listener.close()

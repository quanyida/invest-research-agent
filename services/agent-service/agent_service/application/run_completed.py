"""Consume RunCompleted. Neither handler runs on the answer delivery path."""
from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlsplit

import psycopg
from sqlalchemy import text
from sqlalchemy.engine import make_url

from agent_service.agents import handoff
from agent_service.agents.canonical_turns import complete_turns
from agent_service.clients.history_client import _client_for
from agent_service.infrastructure.database import handoff_store
from agent_service.agents.memory_service import memory_writer_from_settings
from agent_service.infrastructure.database.session import agent_tenant_scope
from agent_service.infrastructure.events import outbox

logger = logging.getLogger(__name__)
POLL_SECONDS = 2


class HistoryNotReady(RuntimeError):
    pass


class ConsumerConfigurationError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _consumer_is_active(settings, event: dict, name: str) -> bool:
    # Shared Agent DB policy is authoritative for skipping. Local settings can
    # prevent a replica from delivering, but can never retire a required event.
    if not event[f"{name}_enabled"]:
        return False
    if name == "memory":
        if not event["memory_eligible"]:
            return False
        if not settings.memory_service_enabled:
            raise ConsumerConfigurationError("ReplicaDisabled")
        required = (("MEMORY_SERVICE_URL", settings.memory_service_url),)
    else:
        if not getattr(settings, "context_handoff_enabled", True):
            raise ConsumerConfigurationError("ReplicaDisabled")
        required = (("LLM_API_KEY", settings.llm_api_key),
                    ("LLM_BASE_URL", settings.llm_base_url),
                    ("LLM_MODEL", settings.llm_model),
                    ("API_SERVICE_URL", settings.api_service_url),
                    ("AGENT_INTERNAL_TOKEN", settings.agent_internal_token))
    for key, value in required:
        if not str(value or "").strip():
            raise ConsumerConfigurationError(f"Missing_{key}")
        if key.endswith("_URL"):
            try:
                url = urlsplit(value)
                valid = url.scheme in ("http", "https") and bool(url.hostname)
                _ = url.port
            except ValueError:
                valid = False
            if not valid:
                raise ConsumerConfigurationError(f"Invalid_{key}")
    return True


def _canonical_projection(settings, event: dict):
    scope = {k: event[k] for k in ("tenant_id", "user_id", "conversation_id")}
    export = _client_for(settings).fetch_rows(**scope)
    if not export.complete:
        raise HistoryNotReady("API pagination incomplete")
    turns = complete_turns(export.rows)
    target = next((t for t in turns if t["message_id"] == str(event["message_id"])), None)
    if target is None:
        raise HistoryNotReady("API has not projected the completed turn")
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
        raise HistoryNotReady("API still has the previous result for this message")
    return turns


async def _summary_update(settings, event: dict):
    turns = await asyncio.to_thread(_canonical_projection, settings, event)
    if not turns:
        return None
    scope = handoff_store.scope_of(event)
    current = await asyncio.to_thread(handoff_store.load, scope)
    covered = handoff_store.covered_prefix(current, turns)
    # A stale snapshot cannot shorten the previously committed cursor. If a
    # genuinely edited prefix is encountered, rebuild from authority (no old text).
    if current and not covered and turns[-1]["turn"] <= current["covered_through_turn"]:
        raise HistoryNotReady("history snapshot is older than the durable handoff")
    draft = await handoff.compact(settings, current["summary_text"] if covered else "", turns[covered:])
    if draft is None:
        return None
    prefix = turns[:covered + draft.covered_count]
    latest = prefix[-1]
    if current and latest["turn"] < current["covered_through_turn"]:
        raise HistoryNotReady("rebuild did not reach the durable cursor")
    digest = handoff_store.prefix_digest(prefix)
    # Read API authority again after inference: the consumed prefix may have
    # changed while the model was running. New suffix messages do not invalidate it.
    refreshed = await asyncio.to_thread(_canonical_projection, settings, event)
    if not refreshed or handoff_store.prefix_digest(refreshed[:len(prefix)]) != digest:
        raise HistoryNotReady("history changed during compaction")
    version = current["version"] if current else 0
    params = dict(**scope, summary_text=draft.summary_text,
                  covered_through_message_id=latest["message_id"],
                  covered_through_turn=latest["turn"], source_digest=digest,
                  model=settings.llm_model, token_count=draft.token_count)

    def apply(db):
        handoff_store.save(db, params, version=version)
    return apply


async def _submit_memory(settings, event: dict) -> None:
    writer = memory_writer_from_settings(
        settings, user_id=str(event["user_id"]), tenant_id=str(event["tenant_id"]),
        conversation_id_provider=lambda: str(event["conversation_id"]),
        request_id_provider=lambda: str(event["request_id"]),
        turn_provider=lambda: event["turn"],
    )
    # HTTP stays outside the Agent DB transaction. A request already accepted
    # remotely is safe to replay with the same durable idempotency key.
    if writer is None or await writer.write_turn(str(event["user_id"]), "", "") is None:
        raise RuntimeError("Memory Service did not acknowledge the turn")


async def _lease_heartbeat(event: dict) -> None:
    while True:
        await asyncio.sleep(outbox.LEASE_SECONDS / 3)
        if not await asyncio.to_thread(outbox.renew, event):
            raise outbox.LeaseLost


async def _deliver(settings, event: dict) -> tuple[str | None, bool]:
    errors = []
    config_errors = 0
    if (event["event_type"], event["payload_version"]) != ("RunCompleted", 1):
        return "UnsupportedEventVersion", False
    for name in ("memory", "summary"):
        try:
            if await asyncio.to_thread(outbox.consumed, event, name):
                continue
            if not await asyncio.to_thread(outbox.renew, event):
                raise outbox.LeaseLost
            apply = None
            if _consumer_is_active(settings, event, name):
                if name == "memory":
                    await _submit_memory(settings, event)
                else:
                    apply = await _summary_update(settings, event)
            if not await asyncio.to_thread(outbox.record_consumption, event, name, apply):
                raise outbox.LeaseLost
        except outbox.LeaseLost:
            raise
        except ConsumerConfigurationError as exc:
            errors.append(f"{name}:{exc.code}")
            config_errors += 1
            logger.warning("outbox consumer %s configuration for %s (%s)", name, event["event_id"], exc.code)
        except (HistoryNotReady, handoff_store.VersionConflict) as exc:
            errors.append(f"{name}:NotReady")
            logger.debug("outbox summary not ready for %s (%s)", event["event_id"], exc)
        except Exception as exc:
            errors.append(f"{name}:{type(exc).__name__}")
            logger.warning("outbox consumer %s failed for %s (%s)", name, event["event_id"], type(exc).__name__)
    return ",".join(errors) or None, bool(errors) and config_errors == len(errors)


async def dispatch_one(settings) -> bool:
    event = await asyncio.to_thread(outbox.claim)
    if event is None:
        return False
    delivery = asyncio.create_task(_deliver(settings, event))
    heartbeat = asyncio.create_task(_lease_heartbeat(event))
    try:
        done, _ = await asyncio.wait((delivery, heartbeat), return_when=asyncio.FIRST_COMPLETED)
        if heartbeat in done:
            heartbeat.result()
        error, configuration_only = delivery.result()
    except outbox.LeaseLost:
        logger.info("outbox lease lost for %s", event["event_id"])
        return True
    finally:
        for task in (delivery, heartbeat):
            if not task.done():
                task.cancel()
        await asyncio.gather(delivery, heartbeat, return_exceptions=True)
    await asyncio.to_thread(outbox.finish, event, error, configuration_only=configuration_only)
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

"""Deliver RunCompleted to Memory outside the answer delivery path."""
from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlsplit

import psycopg
from sqlalchemy.engine import make_url

from agent_service.agents.memory_service import memory_writer_from_settings
from agent_service.infrastructure.events import outbox

logger = logging.getLogger(__name__)
POLL_SECONDS = 2


class ConsumerConfigurationError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _memory_is_active(settings, event: dict) -> bool:
    if not event["memory_enabled"] or not event["memory_eligible"]:
        return False
    if not settings.memory_service_enabled:
        raise ConsumerConfigurationError("ReplicaDisabled")
    required = (("MEMORY_SERVICE_URL", settings.memory_service_url),)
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
    if (event["event_type"], event["payload_version"]) != ("RunCompleted", 1):
        return "UnsupportedEventVersion", False
    try:
        if await asyncio.to_thread(outbox.consumed, event, "memory"):
            return None, False
        if not await asyncio.to_thread(outbox.renew, event):
            raise outbox.LeaseLost
        if _memory_is_active(settings, event):
            await _submit_memory(settings, event)
        if not await asyncio.to_thread(outbox.record_consumption, event, "memory"):
            raise outbox.LeaseLost
    except outbox.LeaseLost:
        raise
    except ConsumerConfigurationError as exc:
        logger.warning("outbox Memory configuration for %s (%s)", event["event_id"], exc.code)
        return f"memory:{exc.code}", True
    except Exception as exc:
        code = type(exc).__name__
        logger.warning("outbox Memory failed for %s (%s)", event["event_id"], code)
        return f"memory:{code}", False
    return None, False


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

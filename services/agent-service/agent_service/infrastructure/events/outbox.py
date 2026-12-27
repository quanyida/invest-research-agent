"""Short Agent DB transactions for PostgreSQL RunCompleted delivery."""
from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope

CHANNEL = "agent_outbox"
MAX_ATTEMPTS = 8
LEASE_SECONDS = 120


def claim() -> dict | None:
    with agent_session_scope() as db:
        # A process may crash during its final permitted attempt. Sweep bounded
        # batches of exhausted leases without blocking another dispatcher's claims.
        db.execute(text("""
            with expired as (
                select event_id from outbox_events
                where status='processing' and lease_until <= now() and attempts >= :max
                order by lease_until limit 20 for update skip locked
            )
            update outbox_events e set status='failed', claim_token=null, lease_until=null,
                last_error='LeaseExpired' from expired where e.event_id=expired.event_id
        """), {"max": MAX_ATTEMPTS})
        row = db.execute(text("""
            with next_event as (
                select event_id from outbox_events
                where attempts < :max and (
                    (status in ('pending','retry') and available_at <= now())
                    or (status='processing' and lease_until <= now())
                )
                order by available_at, completed_at, event_id
                limit 1 for update skip locked
            )
            update outbox_events e set status='processing', attempts=e.attempts+1,
                claim_token=:token, lease_until=now() + :lease * interval '1 second'
            from next_event where e.event_id=next_event.event_id
            returning e.*,
                coalesce(nullif(current_setting('app.outbox_memory_enabled', true), '')::boolean, true)
                    as memory_enabled,
                coalesce(nullif(current_setting('app.outbox_summary_enabled', true), '')::boolean, true)
                    as summary_enabled
        """), {"max": MAX_ATTEMPTS, "lease": LEASE_SECONDS, "token": uuid.uuid4()}).mappings().first()
        return dict(row) if row else None


_OWNED = """event_id=:event_id and status='processing' and claim_token=:claim_token
            and lease_until > clock_timestamp()"""


class LeaseLost(RuntimeError):
    pass


def renew(event: dict) -> bool:
    with agent_session_scope() as db:
        return db.execute(text(f"""
            update outbox_events set lease_until=clock_timestamp() + :lease * interval '1 second'
            where {_OWNED}
        """), {"event_id": event["event_id"], "claim_token": event["claim_token"],
                "lease": LEASE_SECONDS}).rowcount == 1


def consumed(event: dict, name: str) -> bool:
    with agent_tenant_scope(event["tenant_id"], event["user_id"]) as db:
        return db.execute(text("""
            select 1 from event_consumptions where event_id=:event_id and consumer_name=:name
        """), {"event_id": event["event_id"], "name": name}).scalar() == 1


def record_consumption(
    event: dict, name: str, apply: Callable[[Session], None] | None = None,
) -> bool:
    """For local handlers the job write and receipt commit (or roll back) together."""
    ids = {key: event[key] for key in ("event_id", "claim_token")}
    try:
        with agent_tenant_scope(event["tenant_id"], event["user_id"]) as db:
            if db.execute(text(f"select 1 from outbox_events where {_OWNED} for update"), ids).scalar() != 1:
                return False
            inserted = db.execute(text("""
                insert into event_consumptions (consumer_name, event_id)
                values (:name, :event_id) on conflict do nothing
            """), {"event_id": ids["event_id"], "name": name}).rowcount == 1
            if inserted and apply is not None:
                apply(db)
            if db.execute(text(f"select 1 from outbox_events where {_OWNED}"), ids).scalar() != 1:
                raise LeaseLost
            return True
    except LeaseLost:
        return False


def finish(event: dict, error: str | None = None, *, configuration_only: bool = False) -> bool:
    status = ("failed" if event["attempts"] >= MAX_ATTEMPTS and not configuration_only else "retry") if error else "published"
    with agent_session_scope() as db:
        return db.execute(text(f"""
            update outbox_events set status=:status, claim_token=null, lease_until=null,
                attempts=attempts - :refund,
                available_at=now() + :delay * interval '1 second', last_error=:error
            where {_OWNED}
        """), {"event_id": event["event_id"], "claim_token": event["claim_token"],
                "status": status, "error": error, "refund": int(configuration_only),
                "delay": 15 if configuration_only else min(60, 2 ** event["attempts"]) if error else 0}
        ).rowcount == 1

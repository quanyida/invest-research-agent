"""Tenant-scoped durable handoff; write it inside a fenced Run transaction."""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import text

from agent_service.infrastructure.database.session import agent_tenant_scope

_SCOPE = "tenant_id=:tenant_id and user_id=:user_id and conversation_id=:conversation_id"


def scope_of(row):
    return {key: row[key] if isinstance(row, dict) else getattr(row, key)
            for key in ("tenant_id", "user_id", "conversation_id")}


def prefix_digest(turns):
    return hashlib.sha256(json.dumps(turns, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def covered_prefix(row, turns):
    if not row:
        return 0
    for i, turn in enumerate(turns, 1):
        if turn["turn"] == row["covered_through_turn"]:
            if (turn["message_id"] == str(row["covered_through_message_id"])
                    and prefix_digest(turns[:i]) == row["source_digest"]):
                return i
            break
    return 0


def load(scope):
    with agent_tenant_scope(scope["tenant_id"], scope["user_id"]) as db:
        found = db.execute(text(f"select * from conversation_handoffs where {_SCOPE}"),
                           scope).mappings().first()
        return dict(found) if found else None


class VersionConflict(RuntimeError):
    """Re-read current API history and handoff before trying again."""


def save(db, values, *, version):
    params = {**values, "expected_version": version}
    if version == 0:
        query = """insert into conversation_handoffs (
            tenant_id, user_id, conversation_id, summary_text, covered_through_message_id,
            covered_through_turn, source_digest, version, model, token_count
        ) values (:tenant_id,:user_id,:conversation_id,:summary_text,:covered_through_message_id,
                  :covered_through_turn,:source_digest,1,:model,:token_count)
        on conflict (tenant_id,user_id,conversation_id) do nothing"""
    else:
        query = f"""update conversation_handoffs set summary_text=:summary_text,
            covered_through_message_id=:covered_through_message_id,
            covered_through_turn=:covered_through_turn, source_digest=:source_digest,
            version=version+1, model=:model, token_count=:token_count, updated_at=clock_timestamp()
        where {_SCOPE} and version=:expected_version
            and covered_through_turn <= :covered_through_turn"""
    if db.execute(text(query), params).rowcount != 1:
        raise VersionConflict("handoff changed or would move backwards")


def save_for_run(run, values, *, version):
    # Lock the current attempt so a takeover cannot race the CAS.
    from agent_service.infrastructure.events.persist import RunFenced

    scope = scope_of(run)
    if not run.run_id or not run.worker_id or run.attempt is None or scope_of(values) != scope:
        raise RunFenced("missing or mismatched handoff owner")
    owned = text("""
        select 1 from chat_runs where id=:run_id and tenant_id=:tenant_id
          and user_id=:user_id and conversation_id=:conversation_id
          and worker_id=:worker_id and attempt=:attempt and status='running'
          and lease_until > clock_timestamp() for update
    """)
    params = {**scope, "run_id": run.run_id, "worker_id": run.worker_id, "attempt": run.attempt}
    with agent_tenant_scope(scope["tenant_id"], scope["user_id"]) as db:
        if db.execute(owned, params).scalar() != 1:
            raise RunFenced("handoff run lease lost")
        save(db, values, version=version)
        if db.execute(owned, params).scalar() != 1:
            raise RunFenced("handoff lease expired during CAS")

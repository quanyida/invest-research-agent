"""Tenant-scoped durable handoff; write it only inside the fenced Outbox receipt."""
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

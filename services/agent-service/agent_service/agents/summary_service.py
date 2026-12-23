"""PostgreSQL-backed cross-run summaries and lease-fenced background refresh."""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy import text

from agent_service.agents import conversation_summary as schema
from agent_service.clients.history_client import _client_for
from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope

logger = logging.getLogger(__name__)
_SCOPE = "tenant_id = :tenant_id and user_id = :user_id and conversation_id = :conversation_id"
_KEYS = "tenant_id, user_id, conversation_id"
_VALUES = ":tenant_id, :user_id, :conversation_id"
MAX_SEGMENTS_PER_JOB = 2


class NotReady(RuntimeError):
    """Canonical API history is incomplete or has not been projected yet."""


def scope_of(run: Any) -> dict:
    return {key: uuid.UUID(str(getattr(run, key))) for key in _KEYS.split(", ")}


def _tenant(scope: dict):
    return agent_tenant_scope(scope["tenant_id"], scope["user_id"])


def _overview_key(parts: list[schema.Segment]) -> str:
    return schema.digest([(p.index, p.fingerprint) for p in parts])


def _segments(db: Any, scope: dict, parts: list[schema.Segment],
              terms: list[str] | None = None) -> list[dict]:
    if not parts:
        return []
    sql = f"""select segment_index, version, source_digest, start_turn, end_turn,
        summary_json, search_terms, token_count from conversation_summary_segments
        where {_SCOPE} and source_digest = any(cast(:digests as text[]))"""
    params = {**scope, "digests": [p.fingerprint for p in parts]}
    if terms is not None:
        if not terms:
            return []
        sql += " and search_terms && cast(:terms as text[])"
        params["terms"] = terms
    current = {p.index: p.fingerprint for p in parts}
    return [dict(r) for r in db.execute(text(sql), params).mappings()
            if current.get(r["segment_index"]) == r["source_digest"]]


def _overview(db: Any, scope: dict, parts: list[schema.Segment]) -> dict | None:
    if not parts:
        return None
    r = db.execute(text(f"""select version, summary_json, token_count from conversation_summary_overviews
        where {_SCOPE} and source_digest = :digest"""),
        {**scope, "digest": _overview_key(parts)}).mappings().first()
    return dict(r) if r else None


def load_hint(settings: Any, run: Any, source_rows: list[dict], recent: list[dict],
              query: str) -> str:
    turns = schema.complete_turns(source_rows)
    parts = schema.partition(turns)
    if not parts:
        return ""
    scope = scope_of(run)
    dates = {t[k]: t["created_at"][:10] for t in turns for k in ("user_message_id", "message_id")}
    requests = {t[k]: t["request_id"] for t in turns for k in ("user_message_id", "message_id")}
    recent_ids = {str(t.get(k) or "") for t in recent for k in ("user_message_id", "message_id")}
    with _tenant(scope) as db:
        overview = _overview(db, scope, parts)
        candidates = _segments(db, scope, parts, schema.search_terms(query))
    selected = schema.rank_segments(query, [
        row for row in candidates if any(
            not set(item["source_message_ids"]) & recent_ids for item in row["summary_json"]["items"])
    ])
    # Explicitly recent questions already grounded in the recent window
    # should not pay for another copy of the same evidence.
    if query.startswith(("刚刚", "最近一轮")):
        words = schema.features(query)[2]
        if any(len(words & schema.features(t["question"] + " " + t["answer"])[2]) >= 3 for t in recent):
            selected = []
    originals = []
    if schema.needs_raw(query, selected):
        try:
            ids = [i for i in schema.raw_ids(query, selected, parts) if i not in recent_ids]
            fetched = _client_for(settings).fetch_messages_by_ids(**scope, ids=ids)
            matched = {str(row["id"]): row for row in fetched}
            originals = [matched[mid] for mid in ids if mid in matched]
        except Exception as exc:
            logger.warning("summary original retrieval failed (%s)", type(exc).__name__)
    source_turns = {t[k]: t["turn"] for t in turns for k in ("user_message_id", "message_id")}
    return schema.context_hint(overview, selected, originals, recent_ids, dates, requests, query, source_turns)


def claim() -> dict | None:
    with agent_session_scope() as db:
        row = db.execute(text(f"""
            with next_job as (
                select {_KEYS} from conversation_summary_jobs
                where attempts < 8 and available_at <= now()
                    and (lease_until is null or lease_until < now())
                order by available_at, conversation_id limit 1 for update skip locked
            )
            update conversation_summary_jobs j
            set claim_token = :token, lease_until = now() + interval '150 seconds'
            from next_job n where j.tenant_id=n.tenant_id and j.user_id=n.user_id
                and j.conversation_id=n.conversation_id returning j.*
            """), {"token": uuid.uuid4()}).mappings().first()
        return dict(row) if row else None


def _owned(db: Any, scope: dict, job: dict) -> bool:
    return db.execute(text(f"""select 1 from conversation_summary_jobs
        where {_SCOPE} and claim_token = :claim_token and lease_until > now() for update"""),
        {**scope, "claim_token": job["claim_token"]}).scalar() == 1


def finish(job: dict, outcome: str) -> None:
    scope = {k: job[k] for k in _KEYS.split(", ")}
    params = {**scope, "token": job["claim_token"], "rev": job["revision"], "outcome": outcome}
    with _tenant(scope) as db:
        if outcome == "done":
            result = db.execute(text(f"""delete from conversation_summary_jobs
                where {_SCOPE} and claim_token = :token and revision = :rev"""), params)
            if result.rowcount:
                return
        db.execute(text(f"""update conversation_summary_jobs
            set claim_token = null, lease_until = null,
                attempts = case when revision = :rev and :outcome = 'retry' then attempts+1 else 0 end,
                available_at = case when revision = :rev and :outcome = 'retry'
                    then now() + least(300, 2 ^ (attempts+2)) * interval '1 second'
                    else now() end
            where {_SCOPE} and claim_token = :token"""), params)


def _save_segment(scope: dict, job: dict, part: schema.Segment, summary: dict) -> None:
    body = schema.encode(summary)
    params = {
        **scope, "idx": part.index, "digest": part.fingerprint, "start": part.turns[0]["turn"],
        "end": part.turns[-1]["turn"], "first": part.ids[0], "last": part.ids[-1],
        "ids": part.ids, "count": len(part.ids), "body": body,
        "terms": schema.segment_terms(part, summary), "tokens": len(body.encode()),
    }
    with _tenant(scope) as db:
        if not _owned(db, scope, job):
            raise NotReady("summary lease expired")
        db.execute(text(f"""insert into conversation_summary_segments
            ({_KEYS}, segment_index, version, source_digest, start_turn, end_turn,
             start_message_id,end_message_id,source_message_ids,source_message_count,summary_json,search_terms,token_count)
            select {_VALUES}, :idx, coalesce(max(version),0)+1, :digest, :start, :end,
                   :first, :last, cast(:ids as uuid[]), :count, cast(:body as jsonb), cast(:terms as text[]), :tokens
            from conversation_summary_segments where {_SCOPE} and segment_index=:idx
            on conflict (tenant_id,user_id,conversation_id,segment_index,source_digest) do nothing"""), params)


def _save_overview(scope: dict, job: dict, parts: list[schema.Segment],
                   records: list[dict], summary: dict) -> None:
    body = schema.encode(summary)
    payload = {
        **scope, "digest": _overview_key(parts), "body": body, "tokens": len(body.encode()),
        "versions": schema.encode([[r["segment_index"], r["version"], r["source_digest"]] for r in records]),
    }
    with _tenant(scope) as db:
        if not _owned(db, scope, job):
            raise NotReady("summary lease expired")
        db.execute(text(f"""insert into conversation_summary_overviews
            ({_KEYS}, version, source_digest, source_segment_versions, summary_json, token_count)
            select {_VALUES}, coalesce(max(version),0)+1, :digest, cast(:versions as jsonb), cast(:body as jsonb), :tokens
            from conversation_summary_overviews where {_SCOPE}
            on conflict (tenant_id,user_id,conversation_id,source_digest) do nothing"""), payload)


def _invalid_digests(db: Any, scope: dict, model: str) -> set[str]:
    return set(db.execute(text(f"""select source_digest from conversation_summary_invalid
        where {_SCOPE} and model = :model"""), {**scope, "model": model}).scalars())


def _record_invalid(scope: dict, job: dict, digest: str, model: str) -> None:
    with _tenant(scope) as db:
        if not _owned(db, scope, job):
            raise NotReady("summary lease expired")
        db.execute(text(f"""insert into conversation_summary_invalid
            ({_KEYS}, source_digest, model) values ({_VALUES}, :digest, :model)
            on conflict do nothing"""), {**scope, "digest": digest, "model": model})


def refresh(settings: Any, job: dict) -> str:
    scope = {k: job[k] for k in _KEYS.split(", ")}
    export = _client_for(settings).fetch_rows(**scope)
    if not export.complete:
        raise NotReady("API pagination incomplete")
    turns = schema.complete_turns(export.rows)
    target_request = str(job.get("target_request_id") or "")
    if job.get("target_message_id") and not any(
        t["message_id"] == str(job["target_message_id"])
        and (not target_request or t["request_id"] == target_request) for t in turns
    ):
        raise NotReady("API still has no complete target turn")
    parts = schema.partition(turns)
    if not parts:
        return "done"
    model = str(settings.llm_model)
    with _tenant(scope) as db:
        invalid = _invalid_digests(db, scope, model)
        found = {r["segment_index"] for r in _segments(db, scope, parts)}
        overview = _overview(db, scope, parts)
    if overview and len(found) == len(parts):
        return "done"
    missing = [p for p in parts if p.index not in found and p.fingerprint not in invalid]
    for part in missing[:MAX_SEGMENTS_PER_JOB]:
        try:
            summary = schema.generate(settings, "segment", part.turns, set(part.ids))
        except schema.InvalidSummary:
            # One different, compact extraction, not the same failed prompt.
            try:
                summary = schema.generate(settings, "segment", part.turns, set(part.ids), compact=True)
            except schema.InvalidSummary as exc:
                logger.warning("conversation summary rejected for segment %s (%s)", part.index, str(exc))
                _record_invalid(scope, job, part.fingerprint, model)
                invalid.add(part.fingerprint)
                continue
        _save_segment(scope, job, part, summary)
    if len(missing) > MAX_SEGMENTS_PER_JOB:
        return "continue"
    with _tenant(scope) as db:
        records = sorted(_segments(db, scope, parts), key=lambda r: r["segment_index"])
    if len(records) != len(parts):
        # A skipped segment must not block later valid L1 rows, nor make a
        # partial overview appear to cover the complete history.
        if len(records) + sum(p.fingerprint in invalid for p in parts) == len(parts):
            return "done"
        raise NotReady("some summaries are still missing")
    if not overview:
        summary = schema.overview_from_segments(records)
        _save_overview(scope, job, parts, records, summary)
    return "done"


def work_one(settings: Any) -> bool:
    job = claim()
    if not job:
        return False
    try:
        outcome = refresh(settings, job)
    except Exception as exc:
        logger.warning("conversation summary refresh retry (%s)", type(exc).__name__)
        outcome = "retry"
    finish(job, outcome)
    return True


async def summary_loop(settings: Any, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        try:
            if await asyncio.to_thread(work_one, settings):
                continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("conversation summary queue unavailable (%s)", type(exc).__name__)
        try:
            await asyncio.wait_for(stopping.wait(), timeout=2.0)
        except TimeoutError:
            pass

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from agent_service.core.config import get_settings
from agent_service.domain.research_progress import EVENT as PROGRESS_EVENT, interrupted
from agent_service.infrastructure.events.persist import RunFenced

from agent_service.infrastructure.database.session import agent_session_scope as session_scope, agent_tenant_scope as tenant_scope

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "running")
TERMINAL_STATUSES = ("done", "failed", "cancelled")

class ConversationBusy(RuntimeError):
    """另一个 run 仍占用该会话。"""

@dataclass(frozen=True)
class QueueTicket:
    run_id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    request_id: uuid.UUID
    attempt: int = 0
    worker_id: str | None = None
    run_type: str = "research"

def _ticket(row: Any) -> QueueTicket:
    return QueueTicket(
        run_id=row["id"],
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        conversation_id=row["conversation_id"],
        message_id=row["message_id"],
        request_id=row["request_id"],
        attempt=int(row["attempt"] or 0),
        worker_id=row.get("worker_id"),
        run_type=str(row.get("run_type") or "research"),
    )

def enqueue(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    run_type: str = "research",
    priority: int | None = None,
    run_id: uuid.UUID | None = None,
    question: str | None = None,
    turn: int | None = None,
) -> uuid.UUID:
    """在调用方事务内写入一条待执行任务。

    ``request_id`` 是稳定的幂等键：同一次 API 请求因超时重试时不会创建
    第二条 run，而是返回既有 run_id。依赖 ``chat_runs_request_id_uidx``。
    ``chat_runs_one_active`` 仍保证同会话串行；该冲突会抛
    ``IntegrityError``，由调用方转成 409。

    ``run_type`` 决定 worker 用哪一组协程消费它，也决定崩溃后是否重试。
    ``priority`` 越小越先被抢占；不传时 chat=10、research=100。

    ``question`` / ``turn`` 由 API 在创建 run 时一并写入，Worker 起跑时
    直接从这里还原本轮上下文，不再回查 ``messages``。
    """
    resolved_run_id = run_id if run_id is not None else uuid.uuid4()
    resolved_priority = priority if priority is not None else (
        10 if run_type == "chat" else 100
    )
    result = db.execute(
        text(
            "insert into chat_runs "
            "(id, tenant_id, user_id, conversation_id, message_id, request_id,"
            " run_type, priority, question, turn) "
            "values (:id, :tenant_id, :user_id, :conversation_id, :message_id,"
            " :request_id, :run_type, :priority, :question, :turn) "
            "on conflict (request_id) do nothing"
        ),
        {
            "id": str(resolved_run_id),
            "tenant_id": str(tenant_id),
            "user_id": str(user_id),
            "conversation_id": str(conversation_id),
            "message_id": str(message_id),
            "request_id": str(request_id),
            "run_type": run_type,
            "priority": int(resolved_priority),
            "question": question,
            "turn": int(turn) if turn is not None else None,
        },
    )
    if int(result.rowcount or 0) == 1:
        return resolved_run_id
    existing = db.execute(
        text("select id from chat_runs where request_id = :request_id"),
        {"request_id": str(request_id)},
    ).scalar_one_or_none()
    if existing is None:
        raise RuntimeError(f"enqueue idempotency lookup failed for {request_id}")
    return existing

def claim(
    worker_id: str,
    lease_seconds: float,
    run_type: str = "research",
) -> QueueTicket | None:
    """跨进程抢占一条 queued 任务，使用 SKIP LOCKED 避免互相等待。

    只抢 ``run_type`` 匹配的任务：普通聊天和深度研究各用一组协程，
    长任务占满自己的槽也不会挡住短任务。
    """
    with session_scope() as db:
        row = db.execute(
            text(
                "with picked as ("
                "  select id from chat_runs"
                "  where status = 'queued'"
                "    and run_type = :run_type"
                "  order by priority, created_at"
                "  for update skip locked"
                "  limit 1"
                ")"
                " update chat_runs r"
                "    set status = 'running',"
                "        attempt = r.attempt + 1,"
                "        worker_id = :worker_id,"
                "        started_at = now(),"
                "        lease_until = now() + (:lease * interval '1 second')"
                "   from picked"
                "  where r.id = picked.id"
                " returning r.id, r.tenant_id, r.user_id, r.conversation_id,"
                "           r.message_id, r.request_id, r.attempt, r.worker_id,"
                "           r.run_type"
            ),
            {"worker_id": worker_id, "lease": float(lease_seconds), "run_type": run_type},
        ).mappings().first()
    return _ticket(row) if row is not None else None

def renew_lease(
    run_id: uuid.UUID,
    worker_id: str,
    attempt: int,
    lease_seconds: float,
) -> bool:
    """续租；worker_id 或 attempt 不匹配说明已被回收，返回 False。

    两个条件都要带：``worker_id`` 挡住「另一个 worker 接手」，
    ``attempt`` 挡住「自己重启后拿到旧 ticket」。
    """
    with session_scope() as db:
        result = db.execute(
            text(
                "update chat_runs"
                "   set lease_until = now() + (:lease * interval '1 second')"
                " where id = :id"
                "   and worker_id = :worker_id"
                "   and attempt = :attempt"
                "   and status = 'running'"
            ),
            {
                "id": str(run_id),
                "worker_id": worker_id,
                "attempt": int(attempt),
                "lease": float(lease_seconds),
            },
        )
        return int(result.rowcount or 0) == 1

def owns_run(run_id: uuid.UUID, worker_id: str, attempt: int) -> bool:
    """当前 Worker 是否仍持有这条 run（不看状态，只看归属）。

    用来区分「租约被别人拿走」和「run 已由自己收尾」：后者 ``renew_lease``
    同样会失败，但不需要触发 fencing。
    """
    with session_scope() as db:
        row = db.execute(
            text(
                "select 1 from chat_runs"
                " where id = :id and worker_id = :worker_id and attempt = :attempt"
            ),
            {"id": str(run_id), "worker_id": worker_id, "attempt": int(attempt)},
        ).first()
    return row is not None

def _persist_interrupted_progress(
    db: Session, ticket: QueueTicket, status: str, code: str | None, message: str | None,
) -> dict | None:
    # Scope to both run and lease attempt. An automatic retry may reuse a
    # run ID, but its history must never pick up the previous attempt's steps.
    db.execute(
        text("select set_config('app.tenant_id', :tenant, true), set_config('app.user_id', :user, true)"),
        {"tenant": str(ticket.tenant_id), "user": str(ticket.user_id)},
    )
    scope = {"run": str(ticket.run_id), "tenant": str(ticket.tenant_id),
             "user": str(ticket.user_id), "message_id": str(ticket.message_id),
             "conversation": str(ticket.conversation_id), "run_type": ticket.run_type,
             "attempt": str(ticket.attempt), "event": PROGRESS_EVENT}
    snapshot = db.execute(text(
        "select data from session_events where run_id=:run and message_id=:message_id"
        " and tenant_id=:tenant and user_id=:user and event=:event"
        " and data->>'attempt'=:attempt order by id desc limit 1"
    ), scope).scalar_one_or_none()
    if not isinstance(snapshot, dict):
        return None
    snapshot = interrupted(snapshot, status)
    db.execute(text(
        "insert into run_results (run_id, tenant_id, user_id, conversation_id, message_id,"
        " run_type, status, meta, error_code, error_message)"
        " values (:run, :tenant, :user, :conversation, :message_id, :run_type,"
        " :status, cast(:meta as jsonb), :code, :error)"
        " on conflict (run_id) do nothing"
    ), {**scope, "status": status, "meta": json.dumps({PROGRESS_EVENT: snapshot}, ensure_ascii=False),
        "code": code, "error": message})
    return snapshot


def finish(
    run_id: uuid.UUID,
    status: str,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
    worker_id: str | None = None,
    attempt: int | None = None,
    progress_ticket: QueueTicket | None = None,
) -> bool:
    """把 run 落到终态；带 worker_id/attempt 时只有持有者能写。

    返回是否真的写入了一行。被接管的旧 Worker 传了 fencing 参数后
    只会得到 ``False``，不会把新持有者的任务改成 failed/done。
    """
    fence = ""
    params = {
        "id": str(run_id),
        "status": status,
        "code": error_code,
        "message": (error_message or "")[:1000] or None,
    }
    if worker_id is not None and attempt is not None:
        fence = " and worker_id = :worker_id and attempt = :attempt"
        params["worker_id"] = worker_id
        params["attempt"] = int(attempt)
    with session_scope() as db:
        result = db.execute(
            text(
                "update chat_runs"
                "   set status = :status,"
                "       finished_at = now(),"
                "       lease_until = null,"
                "       error_code = :code,"
                "       error_message = :message"
                " where id = :id and status = 'running'" + fence
            ),
            params,
        )
        updated = int(result.rowcount or 0) == 1
        if updated and status == "failed" and progress_ticket is not None:
            _persist_interrupted_progress(db, progress_ticket, status, error_code, params["message"])
        return updated

def sweep(
    max_attempts: int,
    *,
    chat_retention_hours: int = 24,
    research_retention_hours: int = 24,
) -> list[tuple[QueueTicket, str]]:
    """回收租约过期的 running 任务：未超次数回队列，超次数判失败。

    阶段 3 起不再同步写 API 侧消息：失败态由 API Service 按 run_id 从
    run_results 回填，这里只负责任务状态与收尾事件。
    """
    limit = max(1, int(max_attempts))
    recovered: list[tuple[QueueTicket, str]] = []
    with session_scope() as db:
        rows = db.execute(
            text(
                "select id, tenant_id, user_id, conversation_id, message_id,"
                "       request_id, attempt, worker_id, run_type"
                " from chat_runs"
                " where status = 'running'"
                "   and lease_until is not null"
                "   and lease_until < now()"
                " order by lease_until"
                " for update skip locked"
            )
        ).mappings().all()
        for row in rows:
            ticket = _ticket(row)
            is_chat = ticket.run_type == "chat"
            retention_hours = (
                chat_retention_hours if is_chat else research_retention_hours
            )
            # 普通聊天一次机会：3 秒的任务重跑收益低于复杂度，崩溃即判死。
            # 深度研究允许重跑一次（attempt < limit）。
            if is_chat:
                state = "failed"
            else:
                state = "failed" if ticket.attempt >= limit else "queued"
            code = "WORKER_LOST" if is_chat else "LEASE_EXPIRED"
            message = (
                "回答生成中断，可在原位置重试。"
                if is_chat
                else "执行中断，可在原位置重试。"
            )
            db.execute(
                text(
                    "select set_config('app.tenant_id', :tenant_id, true), "
                    "set_config('app.user_id', :user_id, true)"
                ),
                {"tenant_id": str(ticket.tenant_id), "user_id": str(ticket.user_id)},
            )
            result = db.execute(
                text(
                    "update chat_runs"
                    "   set status = :state,"
                    "       worker_id = null,"
                    "       lease_until = null,"
                    "       finished_at = case when :state = 'failed' then now() else null end,"
                    "       error_code = case when :state = 'failed'"
                    "                         then :code else error_code end,"
                    "       error_message = case when :state = 'failed'"
                    "                            then :message else error_message end"
                    " where id = :id"
                    "   and status = 'running'"
                    "   and lease_until is not null"
                    "   and lease_until < now()"
                ),
                {
                    "id": str(ticket.run_id),
                    "state": state,
                    "code": code,
                    "message": message,
                },
            )
            if int(result.rowcount or 0) != 1:
                continue
            if state == "failed":
                snapshot = _persist_interrupted_progress(db, ticket, state, code, message)
                if snapshot:
                    append_event_in_session(db, ticket, PROGRESS_EVENT, snapshot, fenced=False)
                # 阶段 3 起不再改 API 侧消息；API 按 run_id 从 run_results 回填。
                # 同一事务补两条事件：观战中的前端靠它立刻收尾，
                # 否则要等 EVENT_TAIL_TIMEOUT_SECONDS（600 秒）才断开。
                append_event_in_session(
                    db,
                    ticket,
                    "error",
                    {"code": code, "message": message},
                    fenced=False,
                )
                append_event_in_session(
                    db,
                    ticket,
                    "done",
                    {
                        "status": "failed",
                        "message_id": str(ticket.message_id),
                        "conversation_id": str(ticket.conversation_id),
                    },
                    fenced=False,
                )
                # 回收判失败的这一轮不会再调用 mark_events_expiring；
                # 在同一事务里补过期时间，否则这些事件永远清理不掉。
                db.execute(
                    text(
                        "update session_events"
                        "   set expires_at = now() + (:hours * interval '1 hour')"
                        " where message_id = :message_id and expires_at is null"
                    ),
                    {
                        "message_id": str(ticket.message_id),
                        "hours": int(retention_hours),
                    },
                )
            recovered.append((ticket, state))
    return recovered

def mark_events_expiring(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    hours: int = 24,
    *,
    run_id: uuid.UUID | None = None,
    worker_id: str | None = None,
    attempt: int | None = None,
) -> int:
    """任务终态后给回放事件打上过期时间。

    落库时已标一次，但部分事件（usage/done 等）在 persist 之后才写入，
    这里在流结束后补齐。带 run fencing 时，旧 Worker 连打标记都改不到
    新持有者的事件。
    """
    fence = ""
    params = {"hours": int(hours), "message_id": str(message_id)}
    if run_id is not None and worker_id is not None and attempt is not None:
        fence = (
            " and exists (select 1 from chat_runs"
            " where id = :run_id and worker_id = :worker_id and attempt = :attempt)"
        )
        params.update(
            {
                "run_id": str(run_id),
                "worker_id": worker_id,
                "attempt": int(attempt),
            }
        )
    with tenant_scope(tenant_id, user_id) as db:
        result = db.execute(
            text(
                "update session_events"
                "   set expires_at = now() + (:hours * interval '1 hour')"
                " where message_id = :message_id and expires_at is null" + fence
            ),
            params,
        )
        return int(result.rowcount or 0)

_PURGE_LOCK_KEY = 912701
_PURGE_BATCH_SIZE = 1000

def purge_expired_events(batch_size: int = _PURGE_BATCH_SIZE) -> int:
    """分批删除已过期的回放事件。

    * 按 ``id`` 分批 DELETE，每批一个事务，避免一次删太多形成长事务、
      长时间持锁。
    * ``pg_try_advisory_lock`` 保证同一时刻只有一个 Worker 在清理：抢不到
      锁直接跳过本轮；锁挂在连接上，跨批次提交仍持有，结束时显式释放。
    * 每批提交后事务级 ``set_config`` 会失效，所以每批前重新设置租户 scope，
      否则 RLS 会挡住后续批次的删除。
    """
    batch = max(1, int(batch_size))
    purged = 0
    with session_scope() as db:
        locked = bool(
            db.execute(
                text("select pg_try_advisory_lock(:key)"),
                {"key": _PURGE_LOCK_KEY},
            ).scalar()
        )
        if not locked:
            return 0
        try:
            for tenant_id, user_id in _known_tenants(db):
                while True:
                    _scope(db, tenant_id, user_id)
                    result = db.execute(
                        text(
                            "delete from session_events"
                            " where id in ("
                            "   select id from session_events"
                            "    where expires_at < now()"
                            "    limit :batch"
                            " )"
                        ),
                        {"batch": batch},
                    )
                    deleted = int(result.rowcount or 0)
                    purged += deleted
                    db.commit()
                    if deleted < batch:
                        break
        finally:
            db.execute(
                text("select pg_advisory_unlock(:key)"),
                {"key": _PURGE_LOCK_KEY},
            )
    return purged

def append_events_in_session(
    db: Session,
    ticket: QueueTicket,
    items: Sequence[tuple[str, dict[str, Any]]],
    *,
    fenced: bool = True,
) -> None:
    """在调用方事务内批量写事件（一条 INSERT，多个 VALUES）。

    ``run_id`` 必须落库：同一 message 重试时会有多次尝试，只按 message_id
    读会把两次尝试的事件混在一起，``after_seq`` 游标随之失效。

    ``fenced=True`` 时插入和所有权校验在同一条语句里完成：租约被别的
    Worker 接管后，旧 Worker 写不进任何一行，并抛 ``RunFenced``。
    租约回收（``sweep``）写收尾事件时传 ``fenced=False``——它在同一个事务
    里刚把 ``worker_id`` 清空，所有权由那条 update 的 rowcount 保证。

    ``id`` 由 bigserial 按 VALUES 顺序取值，批内递增；回放按 id 排序，
    因此批内顺序与调用方给出的顺序一致。
    """
    if not items:
        return
    params: dict[str, Any] = {
        "tenant_id": str(ticket.tenant_id),
        "user_id": str(ticket.user_id),
        "conversation_id": str(ticket.conversation_id),
        "message_id": str(ticket.message_id),
        "run_id": str(ticket.run_id),
    }
    for index, (event, data) in enumerate(items):
        params[f"event{index}"] = event
        params[f"data{index}"] = json.dumps(data, ensure_ascii=False, default=str)
    values = ", ".join(
        f"(cast(:event{index} as text), cast(:data{index} as text))"
        for index in range(len(items))
    )
    head = (
        "insert into session_events "
        "(tenant_id, user_id, conversation_id, message_id, run_id, event, data) "
        "select cast(:tenant_id as uuid), cast(:user_id as uuid),"
        " cast(:conversation_id as uuid), cast(:message_id as uuid),"
        " cast(:run_id as uuid), v.event, cast(v.data as jsonb)"
        f" from (values {values}) as v(event, data)"
    )
    if fenced and ticket.worker_id is not None:
        result = db.execute(
            text(
                head
                + " where exists ("
                "   select 1 from chat_runs"
                "    where id = :run_id"
                "      and worker_id = :worker_id"
                "      and attempt = :attempt"
                " )"
            ),
            {**params, "worker_id": ticket.worker_id, "attempt": int(ticket.attempt)},
        )
        if int(result.rowcount or 0) != len(items):
            raise RunFenced(
                f"run {ticket.run_id} is no longer owned by {ticket.worker_id}"
            )
        return
    result = db.execute(text(head), params)
    if int(result.rowcount or 0) != len(items):
        # 少写一行就是数据丢失，必须让调用方看到，不能静默吞掉。
        raise RuntimeError(
            f"append_events wrote {result.rowcount} of {len(items)} session_events"
        )

def append_events(
    ticket: QueueTicket,
    items: Sequence[tuple[str, dict[str, Any]]],
) -> None:
    with tenant_scope(ticket.tenant_id, ticket.user_id) as db:
        append_events_in_session(db, ticket, items)

def append_event_in_session(
    db: Session,
    ticket: QueueTicket,
    event: str,
    data: dict[str, Any],
    *,
    fenced: bool = True,
) -> None:
    """单条事件的兼容入口；内部仍走批量 INSERT，只发一条 SQL。"""
    append_events_in_session(db, ticket, [(event, data)], fenced=fenced)

def append_event(ticket: QueueTicket, event: str, data: dict[str, Any]) -> None:
    append_events(ticket, [(event, data)])

def read_evidence_for_messages(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_ids: Sequence[uuid.UUID],
) -> list[dict[str, Any]]:
    """按 message_id 批量读取证据，供 API Service 回填历史消息。"""
    ids = [str(item) for item in dict.fromkeys(message_ids)]
    if not ids:
        return []
    with tenant_scope(tenant_id, user_id) as db:
        rows = db.execute(
            text(
                "select id, message_id, seq, tool, server, upstream_tool, args,"
                "       args_hash, query_text, period_end, data_as_of, as_of_label,"
                "       fetched_at, payload - 'source_raw_json' - 'evidence_provenance' as payload, raw_excerpt, truncated,"
                "       parse_quality, channel, source_title, source_url,"
                "       source_publisher, source_published_at"
                "  from evidence"
                " where message_id = any(cast(:ids as uuid[]))"
                " order by message_id, seq"
            ),
            {"ids": ids},
        ).mappings().all()
    return [dict(row) for row in rows]

def read_run_evidence_for_replay(tenant_id: uuid.UUID, user_id: uuid.UUID, run_id: uuid.UUID):
    """Private, tenant-scoped replay read. Never attach full snapshots to SSE/history UI."""
    with tenant_scope(tenant_id, user_id) as db:
        run = db.execute(text(
            "select message_id, request_id, turn from chat_runs where id=:run and status='done'"
            " and tenant_id=:tenant and user_id=:user"
        ), {"run": str(run_id), "tenant":str(tenant_id), "user":str(user_id)}).mappings().first()
        if not run:
            return [], []
        rows = db.execute(text(
            "select seq, tool, payload, source_title, source_url from evidence"
            " where message_id=:message and payload->>'run_id'=:run and payload->>'request_id'=:request"
            " and tenant_id=:tenant and user_id=:user order by seq"
        ), {"message": str(run["message_id"]), "run": str(run_id),
            "request": str(run["request_id"]), "tenant":str(tenant_id), "user":str(user_id)}).mappings().all()
        actual = {(row["step"], row["tool"], row["status"], row["args_hash"]) for row in db.execute(text(
            "select step, tool, status, args_hash from tool_calls where request_id=:request and parent_id is null"
            " and tenant_id=:tenant and user_id=:user"
        ), {"request": str(run["request_id"]), "tenant":str(tenant_id), "user":str(user_id)}).mappings()}
    evidence, audits = [], []
    for row in rows:
        payload = dict(row["payload"])
        provenance = payload.pop("evidence_provenance", [])
        key = f"E{run['turn']}-{row['seq']}"
        evidence.append({**payload, "id": key, "citation_id": key, "seq": row["seq"],
                         "source_title": row["source_title"], "source_url": row["source_url"]})
        for audit in provenance:
            if ((audit.get("step"), audit.get("tool"), audit.get("status"), audit.get("args_hash")) in actual
                    and audit.get("run_id") == str(run_id) and key in (audit.get("evidence_ids") or [])):
                if audit not in audits:
                    audits.append(audit)
    return evidence, audits


def read_events_by_run(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
    after_id: int,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """按 run 读事件。

    必须带 run_id：同一 message 重试时会有多次尝试，只按 message_id 读
    会把两次尝试的事件混在一起，``after_seq`` 游标随之失效。
    """
    with tenant_scope(tenant_id, user_id) as db:
        rows = db.execute(
            text(
                "select id, event, data from session_events"
                " where run_id = :run_id and id > :after"
                " order by id limit :limit"
            ),
            {"run_id": str(run_id), "after": int(after_id), "limit": int(limit)},
        ).mappings().all()
    result: list[dict[str, Any]] = []
    for row in rows:
        data = row["data"]
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = {"raw": data}
        result.append({"id": int(row["id"]), "event": row["event"], "data": data or {}})
    return result

def load_run(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> dict[str, Any] | None:
    """按 run_id 取回放所需的元信息。"""
    with session_scope() as db:
        row = db.execute(
            text(
                "select id, tenant_id, user_id, message_id, conversation_id,"
                "       run_type, status, attempt, error_code, error_message"
                "  from chat_runs"
                " where id = :id and tenant_id = :tenant_id and user_id = :user_id"
            ),
            {"id": str(run_id), "tenant_id": str(tenant_id), "user_id": str(user_id)},
        ).mappings().first()
    return dict(row) if row is not None else None

def load_run_context(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> dict[str, Any] | None:
    """本轮问题与轮次；创建 run 时随请求写入，Worker 不再回查 messages。"""
    with session_scope() as db:
        row = db.execute(
            text(
                "select question, turn from chat_runs"
                " where id = :id and tenant_id = :tenant_id and user_id = :user_id"
            ),
            {
                "id": str(run_id),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
            },
        ).mappings().first()
    return dict(row) if row is not None else None

def last_snapshot(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> dict[str, Any] | None:
    """该 run 最后一条 snapshot 事件。"""
    with tenant_scope(tenant_id, user_id) as db:
        row = db.execute(
            text(
                "select id, event, data from session_events"
                " where run_id = :run_id and event = 'snapshot'"
                " order by id desc limit 1"
            ),
            {"run_id": str(run_id)},
        ).mappings().first()
    if row is None:
        return None
    data = row["data"]
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            data = {"raw": data}
    return {"id": int(row["id"]), "event": row["event"], "data": data or {}}

def run_state(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> str | None:
    """该 run 的当前状态。"""
    with session_scope() as db:
        row = db.execute(
            text(
                "select status from chat_runs"
                " where id = :id and tenant_id = :tenant_id and user_id = :user_id"
            ),
            {"id": str(run_id), "tenant_id": str(tenant_id), "user_id": str(user_id)},
        ).fetchone()
    return str(row[0]) if row is not None else None

def cancel_run(tenant_id: uuid.UUID, user_id: uuid.UUID, message_id: uuid.UUID, request_id: uuid.UUID) -> bool:
    """Fence the worker and publish cancellation in the same Agent DB transaction."""
    with tenant_scope(tenant_id, user_id) as db:
        row = db.execute(
            text(
                "update chat_runs set status = 'cancelled', finished_at = now(),"
                " lease_until = null, worker_id = null, error_code = 'USER_CANCELLED',"
                " error_message = '用户已取消任务'"
                " where tenant_id = :tenant and user_id = :user and message_id = :message"
                " and request_id = :request and status in ('queued', 'running') returning *"
            ),
            {"tenant": tenant_id, "user": user_id, "message": message_id, "request": request_id},
        ).mappings().first()
        if row is None:
            return False
        ticket = _ticket(row)
        progress = _persist_interrupted_progress(db, ticket, "cancelled", "USER_CANCELLED", "用户已取消任务")
        events = [(PROGRESS_EVENT, progress)] if progress else []
        append_events_in_session(db, ticket, [
            *events,
            ("delta_reset", {"reason": "cancelled"}),
            ("done", {"status": "cancelled", "message_id": str(message_id),
                      "request_id": str(request_id), "run_finalized": True, "answer": ""}),
        ], fenced=False)
        settings = get_settings()
        hours = (settings.event_retention_chat_hours if row["run_type"] == "chat"
                 else settings.event_retention_research_hours)
        db.execute(text("update session_events set expires_at = now() + (:hours * interval '1 hour')"
                        " where run_id = :run and expires_at is null"), {"run": row["id"], "hours": hours})
        return True


def run_for_message(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
) -> dict[str, Any] | None:
    """按 message_id 取最近一条 run，供历史消息的孤儿判定使用。"""
    with session_scope() as db:
        row = db.execute(
            text(
                "select id, tenant_id, user_id, message_id, conversation_id,"
                "       request_id, run_type, status, attempt, error_code, error_message"
                "  from chat_runs"
                " where message_id = :message_id"
                "   and tenant_id = :tenant_id and user_id = :user_id"
                " order by created_at desc, id desc limit 1"
            ),
            {
                "message_id": str(message_id),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
            },
        ).mappings().first()
    return dict(row) if row is not None else None

def run_for_request(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    request_id: uuid.UUID,
) -> dict[str, Any] | None:
    """??????? run????????????"""
    with session_scope() as db:
        row = db.execute(
            text(
                "select id, tenant_id, user_id, message_id, conversation_id,"
                "       request_id, run_type, status, attempt, error_code, error_message"
                "  from chat_runs"
                " where request_id = :request_id"
                "   and tenant_id = :tenant_id and user_id = :user_id"
                " limit 1"
            ),
            {
                "request_id": str(request_id),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
            },
        ).mappings().first()
    return dict(row) if row is not None else None

def load_result(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    run_id: uuid.UUID,
) -> dict[str, Any] | None:
    """取回任务与它的最终结果；结果行可能尚未落库（仍在执行或已失败）。"""
    with tenant_scope(tenant_id, user_id) as db:
        row = db.execute(
            text(
                "select r.id, r.tenant_id, r.user_id, r.conversation_id, r.message_id,"
                "       r.request_id, r.run_type, r.attempt,"
                "       r.status as run_status, r.turn as run_turn,"
                "       r.error_code as run_error_code,"
                "       r.error_message as run_error_message,"
                "       res.status as result_status, res.answer, res.usage, res.meta,"
                "       res.turn as result_turn, res.artifact_id,"
                "       res.error_code as result_error_code,"
                "       res.error_message as result_error_message"
                "  from chat_runs r"
                "  left join run_results res on res.run_id = r.id"
                " where r.id = :id and r.tenant_id = :tenant_id"
                "   and r.user_id = :user_id"
            ),
            {
                "id": str(run_id),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
            },
        ).mappings().first()
    return dict(row) if row is not None else None

def load_result_for_message(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
) -> dict[str, Any] | None:
    """返回消息最新一次尝试的结果；旧 attempt 的迟到结果不会被选中。"""
    with tenant_scope(tenant_id, user_id) as db:
        row = db.execute(
            text(
                "select r.id, r.tenant_id, r.user_id, r.conversation_id, r.message_id,"
                "       r.request_id, r.run_type, r.attempt,"
                "       r.status as run_status, r.turn as run_turn,"
                "       r.error_code as run_error_code,"
                "       r.error_message as run_error_message,"
                "       res.status as result_status, res.answer, res.usage, res.meta,"
                "       res.turn as result_turn, res.artifact_id,"
                "       res.error_code as result_error_code,"
                "       res.error_message as result_error_message"
                "  from chat_runs r"
                "  left join run_results res on res.run_id = r.id"
                " where r.message_id = :message_id and r.tenant_id = :tenant_id"
                "   and r.user_id = :user_id"
                " order by r.created_at desc, r.id desc limit 1"
            ),
            {
                "message_id": str(message_id),
                "tenant_id": str(tenant_id),
                "user_id": str(user_id),
            },
        ).mappings().first()
    return dict(row) if row is not None else None

def _known_tenants(db: Session) -> list[tuple[str, str]]:
    """跨租户作业的租户清单只能取自无 RLS 的 chat_runs。

    session_events 是强制 RLS，没有 app.tenant_id 时一行也看不到；
    自动过期清理必须按 chat_runs 里出现过的租户逐个 set_config。
    """
    rows = db.execute(text("select distinct tenant_id, user_id from chat_runs")).all()
    return [(str(row[0]), str(row[1])) for row in rows]

def _scope(db: Session, tenant_id: str, user_id: str) -> None:
    db.execute(
        text(
            "select set_config('app.tenant_id', :tenant_id, true),"
            " set_config('app.user_id', :user_id, true)"
        ),
        {"tenant_id": tenant_id, "user_id": user_id},
    )
def run_status(tenant_id: uuid.UUID, run_id: uuid.UUID) -> str | None:
    with session_scope() as db:
        return db.execute(
            text("select status from chat_runs where id = :id and tenant_id = :tenant_id"),
            {"id": str(run_id), "tenant_id": str(tenant_id)},
        ).scalar_one_or_none()

def active_run_for_message(tenant_id: uuid.UUID, message_id: uuid.UUID) -> QueueTicket | None:
    with session_scope() as db:
        row = db.execute(
            text(
                "select id, tenant_id, user_id, conversation_id, message_id, request_id, attempt, worker_id"
                " from chat_runs"
                " where message_id = :message_id and tenant_id = :tenant_id"
                " order by created_at desc limit 1"
            ),
            {"message_id": str(message_id), "tenant_id": str(tenant_id)},
        ).mappings().first()
    return _ticket(row) if row is not None else None

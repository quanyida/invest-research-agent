from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from agent_service.agents.calculation_receipt import KIND, valid_receipt_evidences

from agent_service.infrastructure.database.session import agent_tenant_scope as tenant_scope
from agent_service.infrastructure.database.models import Evidence, LlmCall, ToolCall
from packages.source_meta.channels import resolve_channel
from packages.source_meta.source_identity import SOURCE_FIELDS, document_display_fields
from packages.source_meta.presentation import evidence_presentation

logger = logging.getLogger(__name__)

class RunFenced(RuntimeError):
    """当前 Worker 已不是任务持有者，本次落库必须整体回滚。"""

def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    return value

def run_terminal_status(status: str) -> str:
    """Map a message status to the chat_runs terminal status."""
    return status if status in {"done", "cancelled"} else "failed"

def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None

def _evidence_row(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    evidence: dict[str, Any],
) -> Evidence:
    fetched_at = evidence.get("fetched_at")
    period_end = evidence.get("period_end")
    data_as_of = evidence.get("data_as_of")
    raw_text = str(evidence.get("raw_text") or "")
    preview = evidence_presentation(evidence)
    return Evidence(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        user_id=user_id,
        message_id=message_id,
        seq=int(evidence.get("seq") or 0),
        tool=str(evidence.get("tool") or ""),
        server=str(evidence.get("server") or ""),
        upstream_tool=str(evidence.get("upstream_tool") or ""),
        args=json_safe(evidence.get("args") or {}),
        args_hash=str(evidence.get("args_hash") or ""),
        query_text=evidence.get("query_text"),
        period_end=date.fromisoformat(period_end) if period_end else None,
        data_as_of=datetime.fromisoformat(data_as_of) if data_as_of else None,
        as_of_label=evidence.get("as_of_label"),
        fetched_at=datetime.fromisoformat(fetched_at) if fetched_at else datetime.now(timezone.utc),
        payload=json_safe(
            {
                "mode": "raw_passthrough" if raw_text else "parsed",
                **({"run_id": evidence["run_id"], "source_tool": evidence.get("source_tool")}
                   if evidence.get("run_id") else {}),
                **({"evidence_type": "calculation_receipt", "calculation_receipt": evidence["calculation_receipt"]}
                   if evidence.get("evidence_type") == "calculation_receipt" and evidence.get("calculation_receipt") else {}),
                **({"presentation": preview} if preview else {}),
                **({"source_raw_json": evidence["source_raw_json"]}
                   if isinstance(evidence.get("source_raw_json"), str) else {}),
                "sections": evidence.get("sections") or [],
                "cached": bool(evidence.get("cached")),
                "parse_quality": evidence.get("parse_quality"),
                "parser_version": evidence.get("parser_version"),
                "source_id": evidence.get("source_id"),
                **{key: evidence[key] for key in SOURCE_FIELDS if key in evidence},
                **document_display_fields(evidence),
                "source_key": evidence.get("source_key"),
                "source_name": evidence.get("source_name"),
                "source_kind": evidence.get("source_kind"),
                "source_kind_label": evidence.get("source_kind_label"),
                # 台账卡片直接渲染这份结构（标题/链接/站点/时间），没有它就会退化成原文 JSON。
                "source_items": evidence.get("source_items") or [],
                "results_count": evidence.get("results_count"),
            }
        ),
        facts=json_safe([] if raw_text else (evidence.get("facts") or [])),
        raw_excerpt=raw_text or evidence.get("raw_excerpt"),
        truncated=False if raw_text else bool(evidence.get("truncated")),
        parse_quality=Decimal("1.0" if raw_text else str(evidence.get("parse_quality") or 0.9)),
        parser_version="raw-passthrough" if raw_text else evidence.get("parser_version"),
        tool_schema_hash=evidence.get("tool_schema_hash"),
        source_title=evidence.get("source_title"),
        source_url=evidence.get("source_url"),
        source_publisher=evidence.get("source_publisher"),
        source_published_at=_as_datetime(evidence.get("source_published_at")),
        channel=resolve_channel(str(evidence.get("channel") or "")).key,
    )

def _tool_rows(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request_id: uuid.UUID,
    audit: dict[str, Any],
) -> list[ToolCall]:
    step = int(audit.get("step") or 1)
    main_id = uuid.uuid4()
    common = {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "message_id": message_id,
        "conversation_id": conversation_id,
        "request_id": request_id,
        "step": step,
        "tool": str(audit.get("tool") or ""),
        "server": str(audit.get("server") or ""),
        "args": json_safe(audit.get("args") or {}),
        "args_hash": str(audit.get("args_hash") or ""),
        "query_text": audit.get("query_text"),
    }
    rows = [
        ToolCall(
            id=main_id,
            parent_id=None,
            upstream_tool=str(audit.get("upstream_tool") or ""),
            status=str(audit.get("status") or ""),
            cached=bool(audit.get("cached")),
            latency_ms=int(audit.get("latency_ms") or 0),
            error_code=audit.get("error_code"),
            **common,
        )
    ]
    for upstream in audit.get("upstreams") or []:
        rows.append(
            ToolCall(
                id=uuid.uuid4(),
                parent_id=main_id,
                upstream_tool=str(upstream),
                status="ok" if audit.get("status") == "ok" else "skipped",
                cached=bool(audit.get("cached")),
                latency_ms=0,
                error_code=audit.get("error_code"),
                **common,
            )
        )
    return rows

def persist_turn(
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    request_id: uuid.UUID,
    question: str,
    answer: str,
    status: str,
    meta: dict[str, Any],
    evidences: list[dict[str, Any]],
    tool_audits: list[dict[str, Any]],
    llm_audits: list[dict[str, Any]],
    usage: dict[str, Any],
    elapsed_ms: int = 0,
    run_id: uuid.UUID | None = None,
    worker_id: str | None = None,
    attempt: int | None = None,
) -> bool:
    """落一轮执行数据，并在同一事务里推进任务终态。

    阶段 3 起不再写 API 侧的 ``messages`` / ``conversations`` / ``usage_daily``：
    最终回答落进 ``run_results``，由 API Service 按 run_id 幂等回填。
    ``question`` 不写入 run_results，保留参数仅为兼容调用方签名。
    """
    token_prompt = sum(int(item.get("prompt_tokens") or 0) for item in llm_audits)
    token_completion = sum(int(item.get("completion_tokens") or 0) for item in llm_audits)
    usage_payload = {
        **json_safe(usage or {}),
        "tool_calls": len(tool_audits),
        "llm_calls": len(llm_audits),
        "elapsed_ms": int(elapsed_ms or 0),
        "prompt_tokens": token_prompt,
        "completion_tokens": token_completion,
        "total_tokens": token_prompt + token_completion,
    }

    # Do not persist a successful-looking receipt on terminal failure or
    # without its input evidence in this transaction.
    validated = {id(e) for e in valid_receipt_evidences(run_id, evidences, tool_audits)} if (
        run_terminal_status(status) == "done" and run_id
    ) else set()
    evidences = [e for e in evidences if e.get("evidence_type") != KIND or id(e) in validated]
    with tenant_scope(tenant_id, user_id) as db:
        # 重试会为同一 message 重新落一轮证据，而 evidence 的唯一约束是
        # (message_id, seq)，新证据的 seq 从 1 重新递增。若不先清掉上一轮
        # 留下的旧证据，第二次落库必然撞唯一键（UniqueViolation），导致
        # 重试 run 失败、消息卡在错误态。带证据落库即视为替换上一轮证据。
        if evidences:
            db.execute(
                text(
                    "delete from evidence"
                    " where tenant_id = :tenant_id and message_id = :message_id"
                ),
                {"tenant_id": str(tenant_id), "message_id": str(message_id)},
            )
        audited = {item.get("step"): item for item in tool_audits}
        for evidence in evidences:
            row = _evidence_row(tenant_id, user_id, message_id, evidence)
            row.payload["request_id"] = str(request_id)
            audit = audited.get(evidence.get("seq"), {})
            args = audit.get("args") or {}
            params = args.get("params")
            if (row.payload.get("run_id") and evidence.get("raw_text")
                    and evidence.get("source_tool") == audit.get("tool") == "mcp__aktools__get_data"
                    and audit.get("status") == "ok" and args.get("name") == "index_zh_daily_sina"
                    and isinstance(params, dict) and isinstance(params.get("symbol"), str)):
                # Keep only the public symbol and interface needed to replay this atom.
                row.payload["calculation_atomic_lineage"] = {
                    "name": args["name"], "params": {"symbol": params["symbol"]},
                }
            db.add(row)

        for audit in tool_audits:
            for row in _tool_rows(
                tenant_id, user_id, message_id, conversation_id, request_id, audit
            ):
                db.add(row)

        for audit in llm_audits:
            db.add(
                LlmCall(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    user_id=user_id,
                    message_id=message_id,
                    request_id=request_id,
                    purpose=str(audit.get("purpose") or ""),
                    model=str(audit.get("model") or ""),
                    prompt_version="v1",
                    temperature=Decimal(str(audit.get("temperature") or 0)),
                    max_tokens=int(audit.get("max_tokens") or 0),
                    prompt_tokens=int(audit.get("prompt_tokens") or 0),
                    completion_tokens=int(audit.get("completion_tokens") or 0),
                    reasoning_tokens=int(audit.get("reasoning_tokens") or 0),
                    finish_reason=audit.get("finish_reason"),
                    latency_ms=int(audit.get("latency_ms") or 0),
                    status=str(audit.get("status") or ""),
                )
            )

        run_finalized = False
        if run_id is not None:
            params = {
                "id": str(run_id),
                "tenant_id": str(tenant_id),
                "status": run_terminal_status(status),
            }
            fence = ""
            if worker_id is not None and attempt is not None:
                fence = " and worker_id = :worker_id and attempt = :attempt"
                params["worker_id"] = worker_id
                params["attempt"] = int(attempt)
            result = db.execute(
                text(
                    "update chat_runs"
                    "   set status = :status,"
                    "       finished_at = now(),"
                    "       lease_until = null,"
                    "       error_code = null,"
                    "       error_message = null"
                    " where id = :id and tenant_id = :tenant_id and status = 'running'"
                    + fence
                ),
                params,
            )
            run_finalized = int(result.rowcount or 0) == 1
            if run_finalized:
                db.execute(
                    text(
                        "update session_events "
                        "set expires_at = now() + interval '24 hours' "
                        "where message_id = :message_id and expires_at is null"
                    ),
                    {"message_id": str(message_id)},
                )
                # 只有真正持有任务的一方才能写结果；被 fence 时整体回滚。
                db.execute(
                    text(
                        "insert into run_results ("
                        "    run_id, tenant_id, user_id, conversation_id, message_id,"
                        "    run_type, status, answer, usage, meta, turn, updated_at"
                        ") select :run_id, :tenant_id, :user_id, :conversation_id, :message_id,"
                        "    coalesce((select run_type from chat_runs where id = :run_id), 'research'),"
                        "    :status, :answer, cast(:usage as jsonb), cast(:meta as jsonb),"
                        "    (select turn from chat_runs where id = :run_id), now()"
                        " on conflict (run_id) do update set"
                        "    status = excluded.status,"
                        "    answer = excluded.answer,"
                        "    usage = excluded.usage,"
                        "    meta = excluded.meta,"
                        "    turn = excluded.turn,"
                        "    updated_at = now()"
                    ),
                    {
                        "run_id": str(run_id),
                        "tenant_id": str(tenant_id),
                        "user_id": str(user_id),
                        "conversation_id": str(conversation_id),
                        "message_id": str(message_id),
                        "status": run_terminal_status(status),
                        "answer": answer,
                        "usage": json.dumps(usage_payload, ensure_ascii=False),
                        "meta": json.dumps(json_safe(meta or {}), ensure_ascii=False),
                    },
                )
                if run_terminal_status(status) == "done":
                    # Same fenced transaction as result and audit writes. PostgreSQL
                    # delivers NOTIFY only after commit; the row is the reliable event.
                    inserted = db.execute(text("""
                        insert into outbox_events (
                            event_id, event_type, run_id, tenant_id, user_id,
                            conversation_id, message_id, request_id, run_type, turn,
                            completed_at, memory_eligible
                        )
                        select :event_id, 'RunCompleted', id, tenant_id, user_id,
                            conversation_id, message_id, request_id, run_type, turn,
                            finished_at, :memory_eligible
                        from chat_runs where id = :run_id and tenant_id = :tenant_id
                        on conflict (run_id, event_type) do nothing
                    """), {
                        "event_id": uuid.uuid4(), "run_id": run_id, "tenant_id": tenant_id,
                        "memory_eligible": (meta or {}).get("answer_source") != "unsupported",
                    })
                    if inserted.rowcount == 1:
                        db.execute(text("select pg_notify('agent_outbox', '')"))
            if not run_finalized:
                raise RunFenced(
                    f"run {run_id} is not owned by worker {worker_id} (attempt {attempt})"
                )

    return run_finalized
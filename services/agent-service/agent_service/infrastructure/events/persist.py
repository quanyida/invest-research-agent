from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from agent_service.memory.agent_state_store import save_state_in_session
from agent_service.memory.item_extraction import extract_memory_items
from agent_service.memory.llm_extraction import merge_drafts
from agent_service.memory.memory_items import (
    MemoryItemDraft,
    invalidate_item_ids,
    upsert_items,
)
from agent_service.memory.summary_segments import (
    SummarySegmentDraft,
    upsert_segments,
)
from agent_service.memory.topic_summaries import (
    TopicSummaryDraft,
    mark_topics_stale_for_segments,
    upsert_topics,
)
from agent_service.infrastructure.database.session import agent_tenant_scope as tenant_scope
from agent_service.infrastructure.database.models import Evidence, LlmCall, ToolCall
from packages.tool_meta.channels import resolve_channel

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
    return "done" if status in {"done", "degraded"} else "failed"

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
                "sections": evidence.get("sections") or [],
                "cached": bool(evidence.get("cached")),
                "parse_quality": evidence.get("parse_quality"),
                "parser_version": evidence.get("parser_version"),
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

def _write_memory_items(
    db,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    run_id: uuid.UUID,
    question: str,
    answer: str,
    status: str,
    attempt: int,
    memory_drafts: list[MemoryItemDraft] | None = None,
    invalidate_ids: list[uuid.UUID] | None = None,
) -> int:
    """Best-effort structured memory write; never break the turn transaction.

    ``memory_drafts`` 为 LLM 语义抽取结果；传入时与规则式候选按 dedupe_key
    合并（LLM 优先），为 ``None`` 时退回纯规则抽取，保证旧调用路径可用。
    """
    if status not in {"done", "degraded"} or not (answer or "").strip():
        return 0
    try:
        rule_drafts = extract_memory_items(
            question,
            answer,
            run_id=run_id,
            message_id=message_id,
        )
        drafts = (
            rule_drafts
            if memory_drafts is None
            else merge_drafts(memory_drafts, rule_drafts)
        )
        if not drafts and not invalidate_ids:
            return 0
        written = 0
        with db.begin_nested():
            if drafts:
                written += upsert_items(
                    db,
                    tenant_id,
                    user_id,
                    conversation_id,
                    drafts,
                    run_id=run_id,
                )
            if invalidate_ids:
                written += invalidate_item_ids(
                    db,
                    conversation_id,
                    invalidate_ids,
                    "llm_invalidate",
                )
        return written
    except Exception:
        logger.exception(
            "structured memory write failed for conversation %s run=%s attempt=%s",
            conversation_id,
            run_id,
            attempt,
        )
        return 0


def _write_segments(
    db,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    segments: list[SummarySegmentDraft] | None,
) -> int:
    """Best-effort segment summary write; segment failure must not fail the turn."""
    if not segments:
        return 0
    try:
        with db.begin_nested():
            written = upsert_segments(
                db,
                tenant_id,
                user_id,
                conversation_id,
                segments,
            )
            # L1 修订后立即标记受影响的上层主题；SQL 内部比对版本，
            # 内容未变时为 0 行，天然幂等。
            mark_topics_stale_for_segments(
                db,
                conversation_id,
                [item.segment_index for item in segments],
            )
            return written
    except Exception:
        logger.exception(
            "summary segment write failed for conversation %s segments=%s",
            conversation_id,
            [item.segment_index for item in segments],
        )
        return 0

def _write_topics(
    db,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    topics: list[TopicSummaryDraft] | None,
) -> int:
    """Best-effort topic summary write; topic failure must not fail the turn."""
    if not topics:
        return 0
    try:
        with db.begin_nested():
            return upsert_topics(
                db,
                tenant_id,
                user_id,
                conversation_id,
                topics,
            )
    except Exception:
        logger.exception(
            "topic summary write failed for conversation %s topics=%s",
            conversation_id,
            [item.topic_index for item in topics],
        )
        return 0

def _async_memory_write() -> bool:
    from agent_service.core.config import get_settings

    try:
        return bool(get_settings().memory_async_write)
    except Exception:
        logger.exception("memory_async_write flag read failed; keeping sync path")
        return False


def _publish_memory_task(
    db,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    run_id: uuid.UUID,
    status: str,
) -> None:
    """登记"该会话需要整理到第 N 轮"；与 run 终态同事务提交。

    失败不阻塞回答：记忆整理是派生数据，下一轮 publish 会再次入队。
    """
    if status not in {"done", "degraded"}:
        return
    try:
        turn = db.execute(
            text("select turn from chat_runs where id = :id"),
            {"id": str(run_id)},
        ).scalar()
        from agent_service.memory.task import publish_turn

        publish_turn(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            conversation_id=conversation_id,
            turn=int(turn or 0),
        )
    except Exception:
        logger.exception(
            "memory task publish failed for conversation %s run=%s",
            conversation_id,
            run_id,
        )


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
    agent_state: dict[str, Any] | None = None,
    agent_state_version: int | None = None,
    elapsed_ms: int = 0,
    run_id: uuid.UUID | None = None,
    worker_id: str | None = None,
    attempt: int | None = None,
    segments: list[SummarySegmentDraft] | None = None,
    topics: list[TopicSummaryDraft] | None = None,
    memory_drafts: list[MemoryItemDraft] | None = None,
    memory_invalidate_ids: list[uuid.UUID] | None = None,
) -> tuple[bool | None, bool]:
    """落一轮执行数据，并在同一事务里推进任务终态。

    阶段 3 起不再写 API 侧的 ``messages`` / ``conversations`` / ``usage_daily``：
    最终回答落进 ``run_results``，由 API Service 按 run_id 幂等回填。
    ``question`` 仅用于结构化记忆抽取（如研究口径），不写入 run_results。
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

    with tenant_scope(tenant_id, user_id) as db:
        for evidence in evidences:
            db.add(_evidence_row(tenant_id, user_id, message_id, evidence))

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

        state_saved: bool | None = None
        if agent_state is not None and agent_state_version is not None:
            state_saved = save_state_in_session(
                db,
                tenant_id,
                user_id,
                conversation_id,
                agent_state,
                agent_state_version,
                processed_message_id=message_id,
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
                        "status": status,
                        "answer": answer,
                        "usage": json.dumps(usage_payload, ensure_ascii=False),
                        "meta": json.dumps(json_safe(meta or {}), ensure_ascii=False),
                    },
                )
                if _async_memory_write():
                    # 对话线程零记忆写入：只登记水位并入队，生成交给 worker。
                    _publish_memory_task(
                        db,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        conversation_id=conversation_id,
                        run_id=run_id,
                        status=status,
                    )
                else:
                    _write_segments(
                        db,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        conversation_id=conversation_id,
                        segments=segments,
                    )
                    _write_topics(
                        db,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        conversation_id=conversation_id,
                        topics=topics,
                    )
                    _write_memory_items(
                        db,
                        tenant_id=tenant_id,
                        user_id=user_id,
                        conversation_id=conversation_id,
                        message_id=message_id,
                        run_id=run_id,
                        question=question,
                        answer=answer,
                        status=status,
                        attempt=attempt,
                        memory_drafts=memory_drafts,
                        invalidate_ids=memory_invalidate_ids,
                    )
            if not run_finalized:
                raise RunFenced(
                    f"run {run_id} is not owned by worker {worker_id} (attempt {attempt})"
                )

    return state_saved, run_finalized
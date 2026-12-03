"""每轮结束投递的异步记忆任务。

对话线程只负责 ``publish_turn``（水位 + 队列入队），四部分业务记忆
（结构化条目 / L1 段 / L2 主题 / 会话总览）全部由本任务按水位增量写入。

设计约束：
* 任务本身不携带"要做什么"，只靠 ``conversation_memory_cursor`` 判定，
  因此重复执行天然幂等；
* 数据源是 API Service 的 ``/internal/v1/.../history``，不读 ``state.context``，
  框架把原文裁掉也能补；
* 每轮结束都会 publish，失败的下一次自然重试，不需要退避队列；
* 所有 LLM 调用都在 DB 事务之外，任务不占用对话线程的任何预算。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from agent_service.clients.history_client import fetch_history_rows
from agent_service.core.config import Settings
from agent_service.infrastructure.database.session import (
    agent_session_scope,
    agent_tenant_scope,
)
from agent_service.infrastructure.llm.client import get_llm_client
from agent_service.memory import cursor as cursor_store
from agent_service.memory import generator, metrics, overview_store
from agent_service.memory.history_context import (
    group_history,
    render_summary_input,
    wrap_segment_summary,
    wrap_topic_summary,
)
from agent_service.memory.item_extraction import extract_memory_items
from agent_service.memory.llm_extraction import merge_drafts, run_llm_extraction
from agent_service.memory.memory_items import (
    invalidate_item_ids,
    list_active_items,
    upsert_items,
)
from agent_service.memory.summary_segments import (
    SummarySegmentDraft,
    list_segments,
    upsert_segments,
)
from agent_service.memory.topic_summaries import TopicSummaryDraft, upsert_topics

logger = logging.getLogger(__name__)

MIN_GAP_SEGMENT_TURNS = 3
# 单次任务最多生成几段 L1：防止历史补写时一个任务跑满租约，
# 剩余部分靠下一次 publish / 兜底扫描继续。
MAX_SEGMENTS_PER_TASK = 2
# 单次任务最多做几轮条目抽取（每轮一次 LLM），同理。
MAX_ITEM_TURNS_PER_TASK = 6
# 增量读取时向下多取一轮，用于发现"上一轮被重新生成"这类改动：
# L1 的指纹校验需要看到窗口边界前的当前内容。
INCREMENTAL_OVERLAP_TURNS = 2


def incremental_after_turn(snapshot: cursor_store.MemoryCursor) -> int:
    """增量读取的轮次下界；返回 0 表示从第 1 轮读（首次/重建）。

    取条目与阶段两个水位的最小值：L1 的窗口起点是 ``segment_through + 1``，
    条目水位更靠前时也不能把 L1 需要的窗口切掉。
    """
    base = min(
        int(snapshot.item_through_turn), int(snapshot.segment_through)
    )
    if base <= 0:
        return 0
    return max(0, base - INCREMENTAL_OVERLAP_TURNS)


@dataclass
class TaskOutcome:
    conversation_id: str
    status: str = "ok"
    reason: str = ""
    item_through: int = 0
    segment_through: int = 0
    topic_through: int = 0
    overview_covered: int = 0
    audits: list[dict[str, Any]] = field(default_factory=list)
    rebuild: bool = False
    after_turn: int = 0
    rows_fetched: int = 0
    turns_fetched: int = 0

    @property
    def still_pending(self) -> bool:
        return self.status != "ok"

    def as_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "status": self.status,
            "reason": self.reason,
            "item_through": self.item_through,
            "segment_through": self.segment_through,
            "topic_through": self.topic_through,
            "overview_covered": self.overview_covered,
            "audits": self.audits,
            "rebuild": self.rebuild,
            "after_turn": self.after_turn,
            "rows_fetched": self.rows_fetched,
            "turns_fetched": self.turns_fetched,
        }


def publish_turn(
    db: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn: int,
) -> None:
    """每轮结束调用：登记水位并入队。

    与 run 终态在同一事务内提交，保证"回答已落库"与"记忆待补"不分叉。
    """
    if int(turn) <= 0:
        return
    cursor_store.ensure_cursor(db, tenant_id, user_id, conversation_id)
    cursor_store.record_task(db, conversation_id, int(turn))
    cursor_store.enqueue_task(db, tenant_id, user_id, conversation_id, int(turn))


def _fingerprint(window: list[dict[str, Any]]) -> str:
    payload = "|".join(
        f"{item.get('turn')}:{item.get('message_id')}:"
        f"{str(item.get('answer') or '')[:200]}"
        for item in window
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _existing_fingerprints(
    db: Any, conversation_id: uuid.UUID
) -> dict[int, str]:
    rows = list_segments(db, conversation_id, limit=500)
    return {
        int(row.get("segment_index") or 0): str(
            row.get("source_fingerprint") or ""
        )
        for row in rows
    }


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


async def run_memory_task(
    task: cursor_store.ClaimedTask,
    settings: Settings,
) -> TaskOutcome:
    tenant_id, user_id, conversation_id = (
        task.tenant_id,
        task.user_id,
        task.conversation_id,
    )
    outcome = TaskOutcome(conversation_id=str(conversation_id))

    with agent_tenant_scope(tenant_id, user_id) as db:
        snapshot = cursor_store.get_cursor(db, conversation_id)
    if snapshot is None:
        outcome.status = "skipped"
        outcome.reason = "cursor_missing"
        return outcome

    outcome.item_through = snapshot.item_through_turn
    outcome.segment_through = snapshot.segment_through
    outcome.topic_through = snapshot.topic_through_segment
    outcome.overview_covered = snapshot.overview_covered_turn
    outcome.rebuild = bool(getattr(task, "rebuild_requested", False))

    # 条目只需要"该轮已成对落库"：短会话（1-2 轮）也要有条目，否则
    # 停止发问就永久丢失。assistant 还没回写时 history 里看不到这一轮，
    # 成对校验通不过，自然不推进水位 —— 不需要再用 keep_recent 挡。
    upper_items = int(snapshot.last_task_turn)
    if upper_items <= 0:
        outcome.reason = "no_turn"
        return outcome

    # 正常任务只读水位之后的历史；完整重建才从第 1 轮重新分页读取。
    # 传 0 与不传等价（都是全量），这里显式传 None 让 API 少一个过滤条件。
    after_turn = 0 if outcome.rebuild else incremental_after_turn(snapshot)
    outcome.after_turn = after_turn

    # 任务级预算：留出 70% 租约，避免跑超时被别的 worker 重复领取。
    deadline = time.monotonic() + max(
        60.0, float(settings.memory_task_lease_seconds) * 0.7
    )

    def _expired() -> bool:
        return time.monotonic() > deadline

    # 1) 拉历史：不完整就整轮退出，下一轮 publish 自然重试。
    fetched = await asyncio.to_thread(
        fetch_history_rows,
        tenant_id,
        user_id,
        conversation_id,
        after_turn=(after_turn if after_turn > 0 else None),
    )
    outcome.rows_fetched = len(fetched.rows)
    if not fetched.complete:
        outcome.status = "deferred"
        outcome.reason = "history_incomplete"
        return outcome
    turns = group_history(fetched.rows)
    outcome.turns_fetched = len(turns)
    by_turn = {int(item["turn"]): item for item in turns if item.get("turn")}
    if not by_turn:
        outcome.status = "deferred"
        outcome.reason = "no_history"
        return outcome

    # 2) 结构化条目：从 item_through 连续推进，遇缺口即停。
    #    重建时从第 1 轮重抽；advance 只升不降，写回的水位不会倒退。
    item_start = 0 if outcome.rebuild else int(snapshot.item_through_turn)
    batch: list[tuple[int, dict[str, Any]]] = []
    for turn in range(item_start + 1, upper_items + 1):
        row = by_turn.get(turn)
        if row is None:
            break
        batch.append((turn, row))
        if len(batch) >= MAX_ITEM_TURNS_PER_TASK:
            break
    if batch:
        try:
            with agent_tenant_scope(tenant_id, user_id) as db:
                active_items = list_active_items(
                    db,
                    conversation_id,
                    limit=max(8, int(settings.memory_extraction_max_items) * 4),
                )
            advanced = int(snapshot.item_through_turn)
            for turn, row in batch:
                if _expired():
                    outcome.status = "partial"
                    outcome.reason = "budget_expired"
                    break
                question = str(row.get("question") or "")
                answer = str(row.get("answer") or "")
                message_id = _uuid_or_none(row.get("message_id"))
                rule_drafts = extract_memory_items(
                    question,
                    answer,
                    message_id=message_id,
                    turn=turn,
                )
                llm_drafts = None
                invalidate_ids: list[uuid.UUID] = []
                if getattr(settings, "memory_extraction_enabled", False):
                    llm_drafts, invalidate_ids, info, audit = await asyncio.to_thread(
                        run_llm_extraction,
                        get_llm_client(),
                        question=question,
                        answer=answer,
                        evidences=None,
                        active_items=active_items,
                        run_id=None,
                        message_id=message_id,
                        turn=turn,
                        max_items=max(
                            1, int(settings.memory_extraction_max_items)
                        ),
                        max_tokens=max(
                            256, int(settings.memory_extraction_max_tokens)
                        ),
                        timeout=max(
                            5.0,
                            float(settings.memory_extraction_timeout_seconds),
                        ),
                    )
                    outcome.audits.append(audit)
                    if str(info.get("status") or "") != "ok":
                        # 抽取失败不推进水位：这一轮留到下一次任务重试。
                        outcome.status = "partial"
                        outcome.reason = "extraction_failed"
                        break
                drafts = (
                    rule_drafts
                    if llm_drafts is None
                    else merge_drafts(llm_drafts, rule_drafts)
                )
                # 条目写入与 item_through_turn 推进必须在同一事务里提交：
                # 只写条目不推水位会在重试时重跑这一轮，只推水位不写条目
                # 则这一轮的结论永久丢失。
                try:
                    with agent_tenant_scope(tenant_id, user_id) as db:
                        if drafts:
                            upsert_items(
                                db,
                                tenant_id,
                                user_id,
                                conversation_id,
                                drafts,
                            )
                        if invalidate_ids:
                            invalidate_item_ids(
                                db,
                                conversation_id,
                                invalidate_ids,
                                "llm_invalidate",
                            )
                        cursor_store.advance(
                            db,
                            conversation_id,
                            "item_through_turn",
                            turn,
                        )
                except Exception:
                    logger.exception(
                        "memory items write failed for conversation %s turn=%s",
                        conversation_id,
                        turn,
                    )
                    outcome.status = "partial"
                    outcome.reason = "items_write_failed"
                    break
                advanced = turn
                outcome.item_through = advanced
        except Exception:
            logger.exception(
                "memory items failed for conversation %s", conversation_id
            )
            outcome.status = "partial"
            outcome.reason = "items_failed"

    # 3) L1 段：只吃已抽过条目的轮次，满整段才生成。
    seg_turns = max(1, int(settings.memory_segment_turns))
    gap_tolerance = max(1, int(settings.memory_gap_tolerance_turns))
    # 重建时从第 1 段重新生成；写入是幂等 upsert，水位只升不降。
    seg_through = 0 if outcome.rebuild else int(outcome.segment_through)
    generated = 0
    try:
        with agent_tenant_scope(tenant_id, user_id) as db:
            fingerprints = _existing_fingerprints(db, conversation_id)
    except Exception:
        fingerprints = {}

    while (
        seg_through + seg_turns <= outcome.item_through
        and generated < MAX_SEGMENTS_PER_TASK
        and not _expired()
    ):
        start = seg_through + 1
        end = start + seg_turns - 1
        index = (start - 1) // seg_turns + 1
        window = [by_turn.get(turn) for turn in range(start, end + 1)]
        missing = [
            turn
            for turn, row in zip(range(start, end + 1), window)
            if row is None
        ]
        present = [row for row in window if row is not None]
        if missing and int(snapshot.last_task_turn) - end < gap_tolerance:
            outcome.reason = "segment_waiting_turns"
            break
        if missing and len(present) < MIN_GAP_SEGMENT_TURNS:
            outcome.reason = "segment_gap_too_large"
            break
        if missing:
            body, _included = render_summary_input(present)
            body = (
                body
                + "\n\n【缺口提示】"
                + "、".join(f"第{turn}轮" for turn in missing)
                + "执行失败，未纳入本段。"
            )
        else:
            body, _included = render_summary_input(present)

        fingerprint = _fingerprint(present)
        if fingerprints.get(index) == fingerprint:
            # 内容没变：只推水位，不重复调用模型。
            try:
                with agent_tenant_scope(tenant_id, user_id) as db:
                    cursor_store.advance(
                        db, conversation_id, "segment_through", end
                    )
            except Exception:
                logger.exception(
                    "segment watermark advance failed for %s", conversation_id
                )
                outcome.status = "partial"
                outcome.reason = "segment_watermark_failed"
                break
            seg_through = end
            outcome.segment_through = end
            continue

        text, audit = await generator.generate_segment(
            settings, body=body, start_turn=start, end_turn=end
        )
        outcome.audits.append(audit)
        if not text:
            outcome.status = "partial"
            outcome.reason = f"segment_{audit.get('status') or 'empty'}"
            break

        draft = SummarySegmentDraft(
            segment_index=index,
            start_turn=start,
            end_turn=end,
            summary=wrap_segment_summary(text, start, end),
            source_message_ids=[
                uid
                for uid in (
                    _uuid_or_none(row.get("message_id")) for row in present
                )
                if uid is not None
            ],
            source_fingerprint=fingerprint,
        )
        try:
            with agent_tenant_scope(tenant_id, user_id) as db:
                upsert_segments(db, tenant_id, user_id, conversation_id, [draft])
                cursor_store.advance(
                    db, conversation_id, "segment_through", end
                )
        except Exception:
            logger.exception(
                "segment write failed for conversation %s index=%s",
                conversation_id,
                index,
            )
            outcome.status = "partial"
            outcome.reason = "segment_write_failed"
            break
        fingerprints[index] = fingerprint
        seg_through = end
        outcome.segment_through = end
        generated += 1

    # 4) L2 主题：段数够 span 才归纳。
    span = max(1, int(settings.memory_topic_segments))
    try:
        with agent_tenant_scope(tenant_id, user_id) as db:
            segments = list_segments(db, conversation_id, limit=500)
    except Exception:
        logger.exception(
            "segment list failed for conversation %s", conversation_id
        )
        segments = []
    topic_through = 0 if outcome.rebuild else int(outcome.topic_through)
    pending = [
        item
        for item in sorted(
            segments, key=lambda row: int(row.get("segment_index") or 0)
        )
        if int(item.get("segment_index") or 0) > topic_through
    ]
    while len(pending) >= span and not _expired():
        group = pending[:span]
        text, audit = await generator.generate_topic(settings, segments=group)
        outcome.audits.append(audit)
        if not text:
            outcome.status = "partial"
            outcome.reason = f"topic_{audit.get('status') or 'empty'}"
            break
        start_seg = int(group[0]["segment_index"])
        end_seg = int(group[-1]["segment_index"])
        start_turn = int(group[0]["start_turn"])
        end_turn = int(group[-1]["end_turn"])
        draft = TopicSummaryDraft(
            topic_index=topic_through + 1,
            start_segment=start_seg,
            end_segment=end_seg,
            start_turn=start_turn,
            end_turn=end_turn,
            summary=wrap_topic_summary(
                text, start_seg, end_seg, start_turn, end_turn
            ),
            source_segment_indexes=[
                int(item["segment_index"]) for item in group
            ],
            source_segment_versions={
                int(item["segment_index"]): int(
                    item.get("summary_version") or 1
                )
                for item in group
            },
        )
        try:
            with agent_tenant_scope(tenant_id, user_id) as db:
                upsert_topics(db, tenant_id, user_id, conversation_id, [draft])
                cursor_store.advance(
                    db, conversation_id, "topic_through_segment", end_seg
                )
        except Exception:
            logger.exception(
                "topic write failed for conversation %s", conversation_id
            )
            outcome.status = "partial"
            outcome.reason = "topic_write_failed"
            break
        topic_through = end_seg
        outcome.topic_through = end_seg
        pending = pending[span:]

    # 5) 会话总览：段覆盖前移就刷新一次。
    covered = int(outcome.overview_covered)
    old_body = ""
    try:
        with agent_tenant_scope(tenant_id, user_id) as db:
            overview = overview_store.get_overview(db, conversation_id)
        if overview:
            covered = int(overview.get("covered_turn") or 0)
            old_body = str(overview.get("body") or "")
    except Exception:
        logger.exception(
            "overview read failed for conversation %s", conversation_id
        )

    latest_covered = max(
        [int(item.get("end_turn") or 0) for item in segments] or [0]
    )
    if latest_covered > covered and segments and not _expired():
        new_segments = [
            item
            for item in segments
            if int(item.get("end_turn") or 0) > covered
        ]
        text, audit = await generator.generate_overview(
            settings, old_body=old_body, segments=new_segments
        )
        outcome.audits.append(audit)
        if text:
            try:
                with agent_tenant_scope(tenant_id, user_id) as db:
                    overview_store.upsert_overview(
                        db,
                        tenant_id,
                        user_id,
                        conversation_id,
                        body=text,
                        covered_turn=latest_covered,
                        source_segment_through=latest_covered,
                    )
                    cursor_store.advance(
                        db,
                        conversation_id,
                        "overview_covered_turn",
                        latest_covered,
                    )
                outcome.overview_covered = latest_covered
            except Exception:
                logger.exception(
                    "overview write failed for conversation %s",
                    conversation_id,
                )
                outcome.status = "partial"
                outcome.reason = "overview_write_failed"
        else:
            outcome.status = "partial"
            outcome.reason = f"overview_{audit.get('status') or 'empty'}"

    return outcome


async def memory_loop(settings: Settings, stopping: asyncio.Event) -> None:
    """worker 内的常驻协程：周期性领取待补会话并执行。

    空闲时做两件事：打一次队列/延迟指标（分钟级），以及按
    ``memory_backfill_scan_seconds`` 扫描一次"任务停摆但水位落后"的会话重新
    入队——否则用户停止发问后，丢掉的那次 publish 就再也没人补。
    """
    last_scan = 0.0
    while not stopping.is_set():
        try:
            last_scan = await asyncio.to_thread(
                _maybe_scan_backfill, settings, last_scan
            )
            task = await asyncio.to_thread(_claim, settings)
            if task is None:
                await asyncio.to_thread(_log_queue_metrics)
                await _sleep(stopping, settings.memory_task_poll_seconds)
                continue
            started = time.monotonic()
            outcome: TaskOutcome | None = None
            try:
                outcome = await run_memory_task(task, settings)
                logger.info(
                    "memory task %s: %s (%s) item=%s segment=%s topic=%s overview=%s"
                    " rebuild=%s after_turn=%s rows=%s turns=%s",
                    outcome.conversation_id,
                    outcome.status,
                    outcome.reason,
                    outcome.item_through,
                    outcome.segment_through,
                    outcome.topic_through,
                    outcome.overview_covered,
                    outcome.rebuild,
                    outcome.after_turn,
                    outcome.rows_fetched,
                    outcome.turns_fetched,
                )
            finally:
                await asyncio.to_thread(
                    _finish,
                    task,
                    True if outcome is None else outcome.still_pending,
                )
                metrics.COUNTERS.observe(
                    "failed" if outcome is None else outcome.status,
                    time.monotonic() - started,
                    reason="" if outcome is None else outcome.reason,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("memory task loop failed")
            await _sleep(stopping, 5.0)


def _claim(settings: Settings) -> cursor_store.ClaimedTask | None:
    with agent_session_scope() as db:
        return cursor_store.claim_next(
            db, lease_seconds=int(settings.memory_task_lease_seconds)
        )


def _finish(task: cursor_store.ClaimedTask, still_pending: bool) -> None:
    with agent_session_scope() as db:
        cursor_store.finish_task(
            db, task.conversation_id, still_pending=still_pending
        )
    if still_pending:
        # 修复没走完：保持 DIRTY，读取路径继续只注入 ACTIVE 记忆。
        return
    try:
        from agent_service.memory import invalidation

        with agent_tenant_scope(task.tenant_id, task.user_id) as db:
            if invalidation.mark_active_after_repair(db, task.conversation_id):
                logger.info(
                    "memory repaired, conversation %s back to ACTIVE",
                    task.conversation_id,
                )
    except Exception:
        logger.exception(
            "memory status restore failed for conversation %s",
            task.conversation_id,
        )


def _maybe_scan_backfill(settings: Settings, last_scan: float) -> float:
    """兜底扫描：任务停摆且水位落后的会话重新入队；返回下次扫描时刻。"""
    interval = float(
        getattr(settings, "memory_backfill_scan_seconds", 120.0) or 120.0
    )
    now = time.monotonic()
    if interval <= 0 or now - last_scan < interval:
        return last_scan
    try:
        with agent_session_scope() as db:
            lagging = cursor_store.conversations_needing_backfill(
                db,
                lag_turns=max(1, int(settings.memory_segment_turns)),
                stale_seconds=max(30, int(interval)),
                limit=50,
            )
            for row in lagging:
                cursor_store.enqueue_task(
                    db,
                    row["tenant_id"],
                    row["user_id"],
                    row["conversation_id"],
                    int(row.get("last_task_turn") or 0),
                )
        if lagging:
            logger.warning(
                "memory backfill scan re-enqueued %s conversation(s)", len(lagging)
            )
    except Exception:
        logger.exception("memory backfill scan failed")
    return now


def _log_queue_metrics() -> None:
    """空转时打一次队列指标；落后会话单独告警。"""
    try:
        with agent_session_scope() as db:
            snapshot = metrics.queue_metrics(db)
            behind = metrics.conversations_behind(db, limit=5)
        metrics.log_worker_tick(snapshot)
        if behind:
            logger.warning("memory lagging conversations: %s", behind)
    except Exception:
        logger.exception("memory metrics failed")


async def _sleep(stopping: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stopping.wait(), timeout=max(0.1, seconds))
    except asyncio.TimeoutError:
        pass

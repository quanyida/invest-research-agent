from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, AsyncIterator

from agentscope.agent import Agent, ContextConfig, ReActConfig
from agentscope.credential import OpenAICredential
from agentscope.event import ReplyEndEvent
from agentscope.message import AssistantMsg, Msg, SystemMsg, UserMsg
from agentscope.model import OpenAIChatModel
from agentscope.state import AgentState
from agentscope.tool import Toolkit
from agentscope.types import ReplyFinishedReason
from openai import APITimeoutError

from agent_service.agents.compaction import CompactionMiddleware
from agent_service.agents.context_pruning import ContextPruningMiddleware
from agent_service.agents.context_probe import ContextProbeMiddleware
from agent_service.agents.time_budget import CONVERGENCE_SECONDS, TimeBudgetMiddleware
from agent_service.clients.history_client import load_history_turns
from agent_service.memory.memory_items import (
    DEFAULT_INJECT_MAX_CHARS,
    DEFAULT_INJECT_MAX_ITEMS,
    MAX_LIST_LIMIT,
    invalidate_summary_items,
    list_active_items,
    render_memory_block,
)
from agent_service.infrastructure.database.session import agent_tenant_scope
from agent_service.memory.history_context import (
    OVERVIEW_SYSTEM_PROMPT,
    SEGMENT_SYSTEM_PROMPT,
    SUMMARY_MERGE_SYSTEM_PROMPT,
    SUMMARY_SYSTEM_PROMPT,
    TOPIC_SYSTEM_PROMPT,
    chunk_turns,
    merge_summary_texts,
    render_summary_input,
    segment_summary_body,
    split_history,
    summary_body,
    summary_covered_turn,
    summary_range,
    topic_summary_body,
    trim_context_before_turn,
    turns_from_context,
    turns_from_history,
    turns_to_messages,
    wrap_segment_summary,
    wrap_summary,
    wrap_topic_summary,
)
from agent_service.memory.agent_state_store import (
    MEMORY_ACTIVE,
    MEMORY_DEGRADED,
    AgentStateStore,
    AgentStateTooLarge,
    bump_overview_version,
    clear_overview_failure,
    clear_segment_failure,
    clear_summary_failure,
    clear_topic_failure,
    clear_topic_rebuild_pending,
    compact_agent_state,
    detect_gap,
    ensure_segment_cursor,
    ensure_summary_cursor,
    ensure_topic_cursor,
    ensure_turn_marks,
    mark_gap,
    mark_overview_failure,
    mark_rebuild_pending,
    mark_segment_failure,
    mark_summary_failure,
    mark_topic_failure,
    mark_topic_rebuild_pending,
    memory_status,
    memory_usable,
    overview_version,
    rebuild_pending,
    record_saved_turn,
    reset_turn_marks,
    segment_through,
    SEGMENT_THROUGH_KEY,
    set_memory_status,
    set_segment_through,
    set_summary_through,
    state_summary_text,
    state_was_truncated,
    summary_through,
    topic_rebuild_pending,
    topic_through,
    set_topic_through,
)
from agent_service.agents.answer_format import answer_is_complete
from agent_service.agents.answer_guard import (
    digest_answer,
    guard_answer,
    revision_message,
    verify_payload,
)
from agent_service.agents.context import build_agent_system_prompt, unsupported_answer
from agent_service.domain.events import EventBridge
from agent_service.infrastructure.events.persist import persist_turn
from agent_service.infrastructure.llm.client import get_llm_client
from agent_service.memory.llm_extraction import run_llm_extraction
from agent_service.memory.summary_segments import (
    SummarySegmentDraft,
    get_segments,
    segment_coverage,
)
from agent_service.memory.topic_summaries import (
    TopicSummaryDraft,
    list_topics,
    topic_bounds,
    topic_coverage,
    topic_index_for_segment,
    topics_needing_rebuild,
)
from agent_service.memory.context_builder import (
    MemoryBudget,
    build_context_from_retrieval,
    build_memory_context,
    relevance_score,
)
from agent_service.memory.retrieval import (
    AUTO_SOURCE_TYPES,
    SOURCE_ITEM,
    RetrievalResult,
    retrieve_memories,
)
from agent_service.agents.run_context import build_run_context, plan_payload
from agent_service.agents.verify import (
    VerifyResult,
    citation_only_issues,
    strip_citations,
    verify_answer,
    verify_raw_answer,
)
from packages.env import ROOT
from agent_service.core.config import get_settings
from agent_service.tools.agentscope_tools import create_tools
from agent_service.tools.ifind_gateway import get_gateway

logger = logging.getLogger(__name__)

SKILLS_DIR = ROOT / "skills" / "ifind-finance-data"
AGENT_NAME = "investment_research_agent"
SYNTHESIS_MAX_TOKENS = 16384
SYNTHESIS_TIMEOUT_SECONDS = 240.0
SUMMARY_TIMEOUT_SECONDS = 45.0
SUMMARY_TOTAL_TIMEOUT_SECONDS = 90.0
SUMMARY_MAX_TOKENS = 3000
# 段摘要是单次调用：推理模型会把 completion 预算大量花在隐藏思考上，
# 3000 只够吐出两百来字，这里给足正文空间。
SEGMENT_MAX_TOKENS = 16000
PERSIST_GRACE_SECONDS = 150
GAP_REBUILD_TURNS = 3
SYNTHESIS_SYSTEM_PROMPT = """你是一名严谨的卖方研究助理。本轮只做最终成文，不得调用任何工具。
你只能使用用户消息中 <tool_observation> 里的 iFinD 与公开网页原始数据，不得编造数据。
用 Markdown 自由组织答案，结构由你根据问题的性质决定；允许加粗、斜体、标题、列表、引用块和行内代码，禁止代码块、表格、图片和 []() 超链接；不要过程说明；有证据时至少出现一处有效引用。
引用来源只能使用本轮 <tool_observation call="..."> 给出的编号，括号内只写编号本身（如 [E3-1]）。
不得引用历史轮次编号（历史编号已失效），不得在括号内附带媒体名、日期或链接，不得编造编号。
"""


async def _await_write(task: "asyncio.Task[Any]") -> Any:
    """Let an in-flight database write finish before propagating cancellation."""
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def _reason_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, ReplyFinishedReason):
        return value.value
    raw = getattr(value, "value", value)
    return str(raw).lower()


def _synthesis_context(question: str) -> list[Any]:
    value = (question or "").strip()
    return [UserMsg(name="user", content=value)] if value else []

def _synthesis_prompt(
    evidences: list[dict[str, Any]],
    *,
    question: str = "",
    draft: str = "",
) -> str:
    blocks: list[str] = []
    for evidence in evidences:
        raw = str(evidence.get("raw_text") or evidence.get("raw_excerpt") or "").strip()
        if not raw:
            continue
        eid = str(evidence.get("id") or f"E{evidence.get('seq', 1)}")
        tool = str(evidence.get("tool") or "ifind")
        blocks.append(f'<tool_observation tool="{tool}" call="{eid}">\n{raw}\n</tool_observation>')
    body = "\n\n".join(blocks)
    if len(body) > 60000:
        body = body[:60000] + "\n[原始证据过长，已截断]"
    question = (question or "").strip()
    draft = (draft or "").strip()
    question_block = f"用户问题：{question}\n\n" if question else ""
    draft_block = f"<draft>\n{draft[:6000]}\n</draft>\n\n" if draft else ""
    return (
        f"{question_block}"
        "本轮工具调用已结束。请只基于以下 iFinD 与公开网页原始数据，把上一版草稿补全为完整最终答案，不要再调用工具。\n"
        "用户问题中的标的是唯一分析对象，不得写其他公司。\n"
        "用 Markdown 自由组织答案，结构由你根据问题的性质决定；允许加粗、斜体、标题、列表、引用块和行内代码，禁止代码块、表格、图片和 []() 超链接；不要过程说明；有证据时至少出现一处有效引用。\n\n"
        f"{draft_block}{body}\n\n"
        "请给出完整分析，不要只写半句；无法从原文确认的内容直接标明。"
    )


def _timeout_fallback(
    evidences: list[dict[str, Any]],
    *,
    model_timeout: bool,
) -> tuple[str, str, str]:
    if model_timeout:
        return digest_answer(evidences, "模型调用超时未完成"), "model_timeout", "MODEL_TIMEOUT"
    reason = "本次分析超时未完成"
    return digest_answer(evidences, reason), "timeout", "TIMEOUT"



def _compaction_snapshot(ctx: Any) -> str:
    """压缩快照：只写会话总览，并带上覆盖轮次头。

    结构化条目每轮从数据库注入，固化进 ``state.summary`` 会让旧条目盖过后来
    的更新；总览是滚动更新的历史脉络，适合作为压缩后的长期段落。轮次头让
    ``summary_covered_turn`` 能算出快照覆盖到哪一轮，后续注入据此去重。
    """
    body = str(getattr(ctx, "memory_overview_block", "") or "").strip()
    if not body:
        return ""
    covered = max(0, int(getattr(ctx, "memory_overview_covered_turn", 0) or 0))
    if covered <= 0:
        return body
    return wrap_summary(body, [{"turn": 1}, {"turn": covered}])


def _invalidate_summary_derived_memory(
    tenant_id: Any,
    user_id: Any,
    conversation_id: Any,
    through_turn: int,
    reason: str = "memory_rebuild",
) -> int:
    """旧摘要被重建后，使引用旧摘要版本的条目不生效。"""
    through = int(through_turn or 0)
    if through <= 0:
        return 0
    try:
        with agent_tenant_scope(tenant_id, user_id) as db:
            return invalidate_summary_items(
                db, conversation_id, through, reason
            )
    except Exception:
        logger.exception(
            "summary-derived memory invalidation failed for conversation %s",
            conversation_id,
        )
        return 0

def _load_structured_memory(
    settings: Any,
    tenant_id: Any,
    user_id: Any,
    conversation_id: Any,
    include_summary_derived: bool,
) -> dict[str, Any]:
    """读取 ACTIVE 条目并渲染上下文块；失败不阻塞本轮执行。"""
    max_items = max(
        0,
        int(getattr(settings, "memory_items_max_items", DEFAULT_INJECT_MAX_ITEMS)),
    )
    max_chars = max(
        0,
        int(getattr(settings, "memory_items_max_chars", DEFAULT_INJECT_MAX_CHARS)),
    )
    info: dict[str, Any] = {
        "status": "ok",
        "active_count": 0,
        "injected_count": 0,
        "chars": 0,
        "skipped_summary_derived": 0,
        "truncated": False,
    }
    if max_items <= 0 or max_chars <= 0:
        info["status"] = "disabled"
        return info
    try:
        with agent_tenant_scope(tenant_id, user_id) as db:
            rows = list_active_items(
                db,
                conversation_id,
                limit=min(MAX_LIST_LIMIT, max(1, max_items * 4)),
            )
    except Exception:
        logger.exception(
            "structured memory load failed for conversation %s",
            conversation_id,
        )
        info["status"] = "unavailable"
        return info
    block, stats = render_memory_block(
        rows,
        max_items=max_items,
        max_chars=max_chars,
        include_summary_derived=include_summary_derived,
    )
    info.update(stats)
    info["block"] = block
    return info

class AgentScopeRunner:
    """Single AgentScope runtime for one chat turn."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.gateway = get_gateway()

    def _model(
        self,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
        stream: bool = True,
    ) -> OpenAIChatModel:
        return OpenAIChatModel(
            credential=OpenAICredential(
                api_key=self.settings.llm_api_key,
                base_url=self.settings.llm_base_url,
            ),
            model=self.settings.llm_model,
            context_size=self.settings.llm_context_size,
            parameters=OpenAIChatModel.Parameters(
                temperature=self.settings.llm_temperature if temperature is None else temperature,
                max_tokens=max_tokens or self.settings.llm_max_tokens,
            ),
            stream=stream,
            max_retries=max(0, min(1, self.settings.model_max_attempts - 1)),
            client_kwargs={
                "timeout": timeout
                if timeout is not None
                else self.settings.llm_timeout_seconds
            },
        )

    def _toolkit(self, ctx: Any) -> Toolkit:
        selected = getattr(ctx, "skill_paths", None)
        if selected is None:
            skill_paths = [str(SKILLS_DIR)] if SKILLS_DIR.exists() else []
        else:
            skill_paths = [str(path) for path in selected if str(path).strip()]
        tools = list(create_tools(ctx))
        # 历史召回入口常驻：记忆块只装当前问题相关的筛选项，早期依据要靠它取。
        if not any(str(getattr(tool, "name", "")) == "memory_search" for tool in tools):
            from agent_service.tools.memory_search import MemorySearchTool

            tools.append(MemorySearchTool(ctx))
        return Toolkit(tools=tools, skills_or_loaders=skill_paths)

    def _context_config(self) -> ContextConfig:
        return ContextConfig(
            tool_result_limit=max(6000, self.settings.tool_result_limit),
            trigger_ratio=0.7,
            compression_fallback_to_truncation=False,
        )

    @staticmethod
    def _react_config(_ctx: Any) -> ReActConfig:
        return ReActConfig(
            interruption_message="本次分析已中断，正在整理已获取的数据。",
            interruption_raise_cancelled_error=True,
        )

    @staticmethod
    def _history_messages(history: list[dict[str, str]] | None) -> list[Any]:
        messages: list[Any] = []
        for item in history or []:
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            role = str(item.get("role") or "")
            if role == "user":
                messages.append(UserMsg(name="user", content=content))
            elif role == "assistant":
                content = strip_citations(content).strip()
                if content:
                    messages.append(AssistantMsg(name="assistant", content=content))
        return messages

    @staticmethod
    def _response_text(response: Any) -> str:
        """Collect text blocks without relying on ``isinstance``.

        Some OpenAI-compatible gateways return content blocks from a different
        module instance; matching on the ``text`` attribute keeps this working.
        """
        parts: list[str] = []
        for block in getattr(response, "content", None) or []:
            value = getattr(block, "text", None)
            if not isinstance(value, str) or not value:
                continue
            kind = getattr(block, "type", None)
            if kind is not None and kind != "text":
                continue
            parts.append(value)
        return "".join(parts).strip()

    async def _summarize_history(
        self,
        turns: list[dict[str, Any]],
        ctx: Any,
    ) -> tuple[str, dict[str, Any] | None]:
        """Compress early turns chunk by chunk.

        The configured model is a reasoning model: a single long prompt can
        consume the whole completion budget on hidden reasoning and return no
        text at all. Chunking keeps every request small and bounded.
        """
        chunks = chunk_turns(turns)
        if not chunks:
            return "", None
        expected = sorted({int(item["turn"]) for item in turns})
        deadline = time.monotonic() + SUMMARY_TOTAL_TIMEOUT_SECONDS
        started = time.monotonic()
        parts: list[str] = []
        covered: list[int] = []
        failed: list[int] = []
        prompt_tokens = 0
        completion_tokens = 0
        calls = 0
        finish_reason = ""
        for chunk in chunks:
            chunk_turn_ids = [int(item["turn"]) for item in chunk]
            body, included = render_summary_input(chunk)
            missing = [turn for turn in chunk_turn_ids if turn not in included]
            if not body:
                failed.extend(chunk_turn_ids)
                continue
            remaining = min(deadline - time.monotonic(), ctx.budget.remaining())
            if remaining <= 1.0:
                failed.extend(chunk_turn_ids)
                continue
            model = self._model(
                max_tokens=SUMMARY_MAX_TOKENS,
                temperature=0.1,
                timeout=min(SUMMARY_TIMEOUT_SECONDS, remaining),
                stream=False,
            )
            ctx.budget.take_model()
            calls += 1
            try:
                response = await model(
                    [
                        SystemMsg(name="system", content=SUMMARY_SYSTEM_PROMPT),
                        UserMsg(name="user", content=body),
                    ]
                )
            except Exception:
                logger.exception(
                    "history summary chunk failed for turns %s", chunk_turn_ids
                )
                failed.extend(chunk_turn_ids)
                continue
            text = self._response_text(response)
            usage = getattr(response, "usage", None)
            prompt_tokens += int(getattr(usage, "input_tokens", 0) or 0)
            completion_tokens += int(getattr(usage, "output_tokens", 0) or 0)
            finish_reason = str(getattr(response, "finished_reason", "") or "")
            if missing:
                failed.extend(missing)
            if not text:
                logger.warning(
                    "history summary chunk returned no text for turns %s",
                    included,
                )
                failed.extend(included)
                continue
            parts.append(text)
            covered.extend(included)
        audit = {
            "kind": "llm",
            "purpose": "history_summary",
            "model": self.settings.llm_model,
            "temperature": 0.1,
            "max_tokens": SUMMARY_MAX_TOKENS,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "reasoning_tokens": 0,
            "finish_reason": finish_reason,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "status": "ok" if parts else "empty",
            "attempts": calls,
            "calls": calls,
            "chunks": len(chunks),
            "covered_turns": sorted(set(covered)),
            "failed_turns": sorted(set(failed)),
            "expected_turns": expected,
            "complete": sorted(set(covered)) == expected and not failed,
        }
        if not parts:
            return "", audit
        ordered = [{"turn": item} for item in sorted(set(covered))]
        return wrap_summary("\n".join(parts), ordered), audit

    async def _compress_summary(
        self,
        text: str,
        ctx: Any,
        first_turn: int,
        last_turn: int,
    ) -> tuple[str, dict[str, Any] | None]:
        """Compress an old and a new rolling summary into one bounded body."""
        started = time.monotonic()
        remaining_fn = getattr(ctx.budget, "remaining", None)
        remaining = (
            float(remaining_fn())
            if callable(remaining_fn)
            else SUMMARY_TIMEOUT_SECONDS
        )
        remaining = min(SUMMARY_TOTAL_TIMEOUT_SECONDS, remaining)
        if remaining <= 1.0:
            return "", None
        model = self._model(
            max_tokens=SUMMARY_MAX_TOKENS,
            temperature=0.1,
            timeout=min(SUMMARY_TIMEOUT_SECONDS, remaining),
            stream=False,
        )
        ctx.budget.take_model()
        prompt_tokens = 0
        completion_tokens = 0
        finish_reason = ""
        status = "ok"
        try:
            response = await model(
                [
                    SystemMsg(
                        name="system",
                        content=SUMMARY_MERGE_SYSTEM_PROMPT,
                    ),
                    UserMsg(name="user", content=str(text or "")),
                ]
            )
        except Exception:
            logger.exception("rolling summary compression failed")
            status = "error"
        else:
            body = summary_body(self._response_text(response))
            usage = getattr(response, "usage", None)
            prompt_tokens = int(getattr(usage, "input_tokens", 0) or 0)
            completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
            finish_reason = str(getattr(response, "finished_reason", "") or "")
            if not body:
                logger.warning("rolling summary compression returned no text")
                status = "empty"
            else:
                audit = {
                    "kind": "llm",
                    "purpose": "rolling_summary_compression",
                    "model": self.settings.llm_model,
                    "temperature": 0.1,
                    "max_tokens": SUMMARY_MAX_TOKENS,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "reasoning_tokens": 0,
                    "finish_reason": finish_reason,
                    "latency_ms": int((time.monotonic() - started) * 1000),
                    "status": status,
                    "attempts": 1,
                    "calls": 1,
                    "covered_turns": [int(first_turn), int(last_turn)],
                    "failed_turns": [],
                    "complete": True,
                }
                return (
                    wrap_summary(
                        body,
                        [{"turn": int(first_turn)}, {"turn": int(last_turn)}],
                    ),
                    audit,
                )
        return "", {
            "kind": "llm",
            "purpose": "rolling_summary_compression",
            "model": self.settings.llm_model,
            "temperature": 0.1,
            "max_tokens": SUMMARY_MAX_TOKENS,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "reasoning_tokens": 0,
            "finish_reason": finish_reason,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "status": status,
            "attempts": 1,
            "calls": 1,
            "covered_turns": [],
            "failed_turns": [int(first_turn), int(last_turn)],
            "complete": False,
        }

    async def _roll_summary(
        self,
        run: Any,
        ctx: Any,
        agent: Agent,
        *,
        answer: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Incrementally summarize completed turns outside the recent window.

        Only a contiguous prefix after the persisted cursor is eligible. The
        cursor and context are updated only after every summary chunk succeeds
        and any required summary re-compression also succeeds.
        """
        state = agent.state
        recent = max(1, int(getattr(self.settings, "history_turns", 3)))
        trigger = max(
            1,
            int(getattr(self.settings, "memory_summary_trigger_turns", 10)),
        )
        max_chars = max(
            1000,
            int(getattr(self.settings, "memory_summary_max_chars", 4000)),
        )
        turns = turns_from_context(state.context, current_turn=ctx.turn)
        current_turn = int(ctx.turn)
        if answer and not any(int(item["turn"]) == current_turn for item in turns):
            turns.append(
                {
                    "turn": current_turn,
                    "question": str(getattr(run, "question", "") or ""),
                    "answer": str(answer),
                }
            )
            turns.sort(key=lambda item: int(item["turn"]))
        oldest = int(turns[0]["turn"]) if turns else None
        through = ensure_summary_cursor(
            state,
            current_turn,
            oldest_context_turn=oldest,
        )
        cutoff = current_turn - recent
        by_turn = {int(item["turn"]): item for item in turns}
        candidates: list[dict[str, Any]] = []
        turn = through + 1
        while turn <= cutoff:
            item = by_turn.get(turn)
            if item is None:
                break
            candidates.append(item)
            turn += 1
        info: dict[str, Any] = {
            "triggered": False,
            "reason": "below_threshold",
            "through_turn": through,
            "candidate_count": len(candidates),
            "candidate_from": (
                int(candidates[0]["turn"]) if candidates else None
            ),
            "candidate_to": int(candidates[-1]["turn"]) if candidates else None,
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "compressed": False,
            "trimmed_messages": 0,
            "failed_turns": [],
            "error": "",
        }
        if len(candidates) < trigger:
            return info, []
        expected = [int(item["turn"]) for item in candidates]
        expired = getattr(ctx.budget, "expired", None)
        if callable(expired) and expired():
            mark_summary_failure(state, expected, "budget_expired")
            info.update(reason="budget", error="budget_expired")
            return info, []
        remaining_fn = getattr(ctx.budget, "remaining", None)
        remaining = (
            float(remaining_fn())
            if callable(remaining_fn)
            else SUMMARY_TIMEOUT_SECONDS
        )
        if remaining <= 1.0:
            mark_summary_failure(state, expected, "budget_exhausted")
            info.update(reason="budget", error="budget_exhausted")
            return info, []

        info["triggered"] = True
        try:
            summary, audit = await self._summarize_history(candidates, ctx)
        except Exception as exc:
            logger.exception(
                "rolling summary failed for conversation %s",
                getattr(run, "conversation_id", ""),
            )
            mark_summary_failure(state, expected, type(exc).__name__)
            info.update(reason="summary_error", error=type(exc).__name__)
            return info, []
        audits = [audit] if isinstance(audit, dict) else []
        covered = [
            int(item) for item in (audit or {}).get("covered_turns") or []
        ]
        failed = [
            int(item) for item in (audit or {}).get("failed_turns") or []
        ]
        complete = bool((audit or {}).get("complete"))
        if not summary or failed or covered != expected or not complete:
            error = (
                f"covered={covered} failed={failed} "
                f"expected={expected}"
            )
            logger.warning(
                "rolling summary incomplete for turns %s: %s",
                expected,
                error,
            )
            mark_summary_failure(state, expected, error)
            info.update(
                reason="summary_incomplete",
                failed_turns=failed,
                error=error,
            )
            return info, audits

        old = state_summary_text(state)
        merged = merge_summary_texts(old, summary)
        merged_range = summary_range(merged)
        first_turn = merged_range[0] if merged_range else expected[0]
        last_turn = merged_range[1] if merged_range else expected[-1]
        if len(merged) > max_chars:
            merged, merge_audit = await self._compress_summary(
                merged,
                ctx,
                first_turn,
                last_turn,
            )
            if isinstance(merge_audit, dict):
                audits.append(merge_audit)
            if not merged:
                mark_summary_failure(state, expected, "compression_failed")
                info.update(
                    reason="compression_failed",
                    error="compression_failed",
                )
                return info, audits
            if len(summary_body(merged)) > max_chars:
                mark_summary_failure(state, expected, "compression_too_large")
                info.update(
                    reason="compression_failed",
                    error="compression_too_large",
                )
                return info, audits
            info["compressed"] = True

        state.summary = merged
        set_summary_through(state, last_turn)
        keep_from = min(last_turn + 1, max(1, current_turn - recent + 1))
        trimmed, _trim_diag = trim_context_before_turn(
            state.context,
            keep_from,
            current_turn,
        )
        info["trimmed_messages"] = trimmed
        info["trim_keep_from"] = int(keep_from)
        clear_summary_failure(state)
        info.update(
            reason="ok",
            through_turn=last_turn,
            summary_chars=len(merged),
            failed_turns=[],
            error="",
        )
        info["calls"] = sum(
            int(item.get("calls") or 0) for item in audits
        )
        info["prompt_tokens"] = sum(
            int(item.get("prompt_tokens") or 0) for item in audits
        )
        info["completion_tokens"] = sum(
            int(item.get("completion_tokens") or 0) for item in audits
        )
        return info, audits

    async def _summarize_segment(
        self,
        turns: list[dict[str, Any]],
        ctx: Any,
        *,
        start_turn: int,
        end_turn: int,
        prior_tail: str = "",
    ) -> tuple[str, dict[str, Any] | None]:
        """Generate one independent segment summary.

        A segment is generated from its own contiguous turns only. It is never
        merged with earlier segments and is never re-compressed when a later
        segment appears, so early research detail survives long conversations.

        段窗口固定为 memory_segment_turns（默认 10 轮），渲染上限 24000 字，
        10 轮正文约 8300 字，不会触到上限；因此整段一次调用，不做分批。
        若把窗口配置到超过渲染上限，这里显式判失败，不静默丢轮。
        """
        expected = sorted({int(item["turn"]) for item in turns})
        if not expected:
            return "", None
        body, included = render_summary_input(turns)
        missing = [turn for turn in expected if turn not in included]
        timeout_seconds = max(
            5.0,
            float(getattr(self.settings, "memory_segment_timeout_seconds", 45.0)),
        )
        max_chars = max(
            1000,
            int(getattr(self.settings, "memory_segment_max_chars", 6000)),
        )
        max_tokens = SEGMENT_MAX_TOKENS
        started = time.monotonic()
        audit: dict[str, Any] = {
            "kind": "llm",
            "purpose": "memory_segment_summary",
            "model": getattr(self.settings, "llm_model", ""),
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "finish_reason": "",
            "latency_ms": 0,
            "status": "empty",
            "attempts": 0,
            "calls": 0,
            "chunks": 1,
            "covered_turns": sorted(set(included)),
            "failed_turns": missing,
            "expected_turns": expected,
            "segment_start_turn": int(start_turn),
            "segment_end_turn": int(end_turn),
            "complete": False,
        }
        if missing or not body:
            audit["latency_ms"] = int((time.monotonic() - started) * 1000)
            logger.warning(
                "segment summary input exceeds render budget for turns %s-%s: "
                "missing=%s (raise MEMORY_SEGMENT_TURNS or SUMMARY_MAX_CHARS)",
                start_turn,
                end_turn,
                missing,
            )
            return "", audit

        # 记忆整理不占本轮回答的时间预算：答案生成后预算往往已耗尽，
        # 这里只受段摘要自身上限约束，外层 persist 另给了 grace 时间。
        remaining = timeout_seconds

        if prior_tail:
            body = (
                "【上一阶段摘要（仅供对照，不属于本阶段）】\n"
                f"{prior_tail}\n\n【本阶段对话】\n{body}"
            )
        model = self._model(
            max_tokens=max_tokens,
            temperature=0.1,
            timeout=min(timeout_seconds, remaining),
            stream=False,
        )
        take_model = getattr(ctx.budget, "take_model", None)
        if callable(take_model):
            take_model()
        audit["attempts"] = 1
        audit["calls"] = 1
        try:
            response = await model(
                [
                    SystemMsg(name="system", content=SEGMENT_SYSTEM_PROMPT),
                    UserMsg(name="user", content=body),
                ]
            )
        except Exception:
            logger.exception(
                "segment summary failed for turns %s-%s", start_turn, end_turn
            )
            audit.update(
                failed_turns=expected,
                status="error",
                latency_ms=int((time.monotonic() - started) * 1000),
            )
            return "", audit

        text = self._response_text(response)
        usage = getattr(response, "usage", None)
        audit["prompt_tokens"] = int(getattr(usage, "input_tokens", 0) or 0)
        audit["completion_tokens"] = int(getattr(usage, "output_tokens", 0) or 0)
        audit["finish_reason"] = str(getattr(response, "finished_reason", "") or "")
        audit["latency_ms"] = int((time.monotonic() - started) * 1000)
        if not text:
            logger.warning(
                "segment summary returned no text for turns %s-%s",
                start_turn,
                end_turn,
            )
            audit.update(failed_turns=expected, status="empty")
            return "", audit

        summary = text.strip()
        if len(summary) > max_chars:
            summary = summary[:max_chars].rstrip() + "…"
        audit.update(
            status="ok",
            covered_turns=expected,
            failed_turns=[],
            complete=True,
        )
        return wrap_segment_summary(summary, start_turn, end_turn), audit

    async def _roll_segments(
        self,
        run: Any,
        ctx: Any,
        agent: Agent,
        *,
        answer: str,
        include_current: bool = True,
    ) -> tuple[list[SummarySegmentDraft], dict[str, Any], list[dict[str, Any]]]:
        """Create the next contiguous segment summary if enough turns exist."""
        state = agent.state
        segment_turns = max(
            1, int(getattr(self.settings, "memory_segment_turns", 10))
        )
        recent = max(1, int(getattr(self.settings, "history_turns", 3)))
        info: dict[str, Any] = {
            "triggered": False,
            "reason": "disabled",
            "through_turn": segment_through(state),
            "segment_index": None,
            "start_turn": None,
            "end_turn": None,
            "candidate_count": 0,
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "failed_turns": [],
            "error": "",
            "trimmed_messages": 0,
        }
        if not getattr(self.settings, "memory_segments_enabled", False):
            return [], info, []
        turns = turns_from_context(state.context, current_turn=ctx.turn)
        current_turn = int(ctx.turn)
        if (
            include_current
            and answer
            and not any(int(item["turn"]) == current_turn for item in turns)
        ):
            turns.append(
                {
                    "turn": current_turn,
                    "question": str(getattr(run, "question", "") or ""),
                    "answer": str(answer),
                }
            )
            turns.sort(key=lambda item: int(item["turn"]))
        through = ensure_segment_cursor(
            state,
            current_turn,
            covered_floor=summary_through(state),
        )
        info["through_turn"] = through
        start = through + 1
        end = through + segment_turns
        info["start_turn"] = start
        info["end_turn"] = end
        if current_turn < end:
            info["reason"] = "below_threshold"
            return [], info, []
        by_turn = {int(item["turn"]): item for item in turns}
        candidates: list[dict[str, Any]] = []
        missing: list[int] = []
        for turn in range(start, end + 1):
            item = by_turn.get(turn)
            if item is None:
                missing.append(turn)
                continue
            candidates.append(item)
        info["candidate_count"] = len(candidates)
        if missing:
            mark_segment_failure(state, missing, "missing_turns")
            info.update(
                reason="missing_turns",
                failed_turns=missing,
                error=f"missing_turns={missing}",
            )
            return [], info, []
        expected = list(range(start, end + 1))
        expired = getattr(ctx.budget, "expired", None)
        if callable(expired) and expired():
            mark_segment_failure(state, expected, "budget_expired")
            info.update(reason="budget", error="budget_expired")
            return [], info, []
        info["triggered"] = True
        prior_tail = summary_body(state_summary_text(state)).strip()[-800:]
        try:
            summary, audit = await self._summarize_segment(
                candidates,
                ctx,
                start_turn=start,
                end_turn=end,
                prior_tail=prior_tail,
            )
        except Exception as exc:
            logger.exception(
                "segment summary failed for conversation %s turns %s-%s",
                getattr(run, "conversation_id", ""),
                start,
                end,
            )
            mark_segment_failure(state, expected, type(exc).__name__)
            info.update(reason="summary_error", error=type(exc).__name__)
            return [], info, []
        audits = [audit] if isinstance(audit, dict) else []
        covered = [
            int(item) for item in (audit or {}).get("covered_turns") or []
        ]
        failed = [
            int(item) for item in (audit or {}).get("failed_turns") or []
        ]
        complete = bool((audit or {}).get("complete"))
        if not summary or failed or covered != expected or not complete:
            error = f"covered={covered} failed={failed} expected={expected}"
            logger.warning(
                "segment summary incomplete for turns %s: %s", expected, error
            )
            mark_segment_failure(state, expected, error)
            info.update(
                reason="summary_incomplete",
                failed_turns=failed,
                error=error,
            )
            return [], info, audits
        segment_index = (start - 1) // segment_turns + 1
        draft = SummarySegmentDraft(
            segment_index=segment_index,
            start_turn=start,
            end_turn=end,
            summary=summary,
            source_message_ids=[
                value
                for value in (getattr(run, "message_id", None),)
                if value is not None
            ],
            source_run_ids=[
                value
                for value in (getattr(run, "run_id", None),)
                if value is not None
            ],
        )
        set_segment_through(state, end)
        clear_segment_failure(state)
        info.update(
            reason="ok",
            through_turn=end,
            segment_index=segment_index,
            start_turn=start,
            end_turn=end,
            failed_turns=[],
            error="",
            summary_chars=len(summary),
        )
        # 只裁掉「已经被摘要覆盖」的轮次。下界同时受两条线约束：
        #   1. 段游标 + 1：未覆盖的轮次必须原样留着，否则下一段窗口会
        #      missing_turns，段摘要永远推进不了；
        #   2. current - recent + 1：游标被抬高（重建后 covered 贴近本轮）
        #      时，仍给模型留最近几轮原文。
        # 两条线取更早的那个，即并集下界 —— 不再用固定 13 轮窗口，
        # 那样会把已摘要的 5~10 轮重复发一遍。
        keep_from = min(end + 1, max(1, current_turn - recent + 1))
        trimmed, trim_diag = trim_context_before_turn(
            state.context,
            keep_from,
            current_turn,
        )
        info["trimmed_messages"] = trimmed
        info["trim_keep_from"] = int(keep_from)
        info["trim_dropped_turns"] = trim_diag.get("dropped_turns", [])
        info["calls"] = sum(int(item.get("calls") or 0) for item in audits)
        info["prompt_tokens"] = sum(
            int(item.get("prompt_tokens") or 0) for item in audits
        )
        info["completion_tokens"] = sum(
            int(item.get("completion_tokens") or 0) for item in audits
        )
        return [draft], info, audits


    async def _summarize_topic(
        self,
        segments: list[dict[str, Any]],
        ctx: Any,
    ) -> tuple[str, dict[str, Any] | None]:
        """把连续若干份 L1 阶段摘要归纳成一份 L2 主题摘要。"""
        if not segments:
            return "", None
        timeout_seconds = max(
            5.0,
            float(getattr(self.settings, "memory_topic_timeout_seconds", 60.0)),
        )
        max_chars = max(
            1000,
            int(getattr(self.settings, "memory_topic_max_chars", 8000)),
        )
        max_tokens = min(SUMMARY_MAX_TOKENS, max(1024, max_chars))
        remaining_fn = getattr(ctx.budget, "remaining", None)
        remaining = (
            float(remaining_fn()) if callable(remaining_fn) else timeout_seconds
        )
        remaining = min(timeout_seconds, remaining)
        started = time.monotonic()
        audit: dict[str, Any] = {
            "kind": "llm",
            "purpose": "memory_topic_summary",
            "model": getattr(self.settings, "llm_model", ""),
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "finish_reason": "",
            "latency_ms": 0,
            "status": "ok",
            "attempts": 0,
            "calls": 0,
            "complete": False,
            "segment_indexes": [
                int(item.get("segment_index") or 0) for item in segments
            ],
        }
        if remaining <= 1.0:
            audit["status"] = "skipped"
            audit["latency_ms"] = int((time.monotonic() - started) * 1000)
            return "", audit
        blocks: list[str] = []
        for segment in segments:
            index = int(segment.get("segment_index") or 0)
            start_turn = int(segment.get("start_turn") or 0)
            end_turn = int(segment.get("end_turn") or 0)
            body = segment_summary_body(str(segment.get("summary") or ""))
            if not body:
                continue
            blocks.append(
                f"【阶段{index}（第{start_turn}-{end_turn}轮）】\n{body}"
            )
        if not blocks:
            audit["status"] = "empty"
            audit["latency_ms"] = int((time.monotonic() - started) * 1000)
            return "", audit
        model = self._model(
            max_tokens=max_tokens,
            temperature=0.1,
            timeout=remaining,
            stream=False,
        )
        take_model = getattr(ctx.budget, "take_model", None)
        if callable(take_model):
            take_model()
        body = ""
        try:
            response = await model(
                [
                    SystemMsg(name="system", content=TOPIC_SYSTEM_PROMPT),
                    UserMsg(name="user", content="\n\n".join(blocks)),
                ]
            )
        except Exception:
            logger.exception(
                "topic summary failed for segments %s",
                audit["segment_indexes"],
            )
            audit["status"] = "error"
        else:
            body = self._response_text(response).strip()
            usage = getattr(response, "usage", None)
            audit["prompt_tokens"] = int(getattr(usage, "input_tokens", 0) or 0)
            audit["completion_tokens"] = int(
                getattr(usage, "output_tokens", 0) or 0
            )
            audit["finish_reason"] = str(
                getattr(response, "finished_reason", "") or ""
            )
            if not body:
                audit["status"] = "empty"
        audit["calls"] = 1
        audit["attempts"] = 1
        audit["latency_ms"] = int((time.monotonic() - started) * 1000)
        audit["complete"] = audit["status"] == "ok"
        if audit["status"] != "ok" or not body:
            return "", audit
        if len(body) > max_chars:
            body = body[:max_chars].rstrip() + "…"
        return body, audit

    def _topic_floor(
        self,
        tenant_id: Any,
        user_id: Any,
        conversation_id: Any,
        segment_turns: int,
    ) -> int:
        with agent_tenant_scope(tenant_id, user_id) as db:
            covered_turns = int(topic_coverage(db, conversation_id))
        return covered_turns // max(1, int(segment_turns))

    def _load_topic_rows(
        self,
        tenant_id: Any,
        user_id: Any,
        conversation_id: Any,
        limit: int,
    ) -> list[dict[str, Any]]:
        with agent_tenant_scope(tenant_id, user_id) as db:
            return list_topics(
                db,
                conversation_id,
                valid_only=True,
                order="desc",
                limit=max(1, int(limit)),
            )

    def _load_segment_rows_by_index(
        self,
        tenant_id: Any,
        user_id: Any,
        conversation_id: Any,
        indexes: Any,
    ) -> list[dict[str, Any]]:
        with agent_tenant_scope(tenant_id, user_id) as db:
            return get_segments(
                db,
                conversation_id,
                indexes=sorted({int(item) for item in indexes}),
            )

    def _load_topic_rebuild_rows(
        self,
        tenant_id: Any,
        user_id: Any,
        conversation_id: Any,
        limit: int,
    ) -> list[dict[str, Any]]:
        with agent_tenant_scope(tenant_id, user_id) as db:
            return topics_needing_rebuild(
                db,
                conversation_id,
                limit=max(1, int(limit)),
            )

    async def _roll_topics(
        self,
        run: Any,
        ctx: Any,
        agent: Agent,
    ) -> tuple[
        list[TopicSummaryDraft],
        dict[str, Any],
        list[dict[str, Any]],
    ]:
        """当某个主题组内的 L1 全部就绪时，增量生成一份 L2。"""
        state = agent.state
        segment_turns = max(
            1, int(getattr(self.settings, "memory_segment_turns", 10))
        )
        topic_segments = max(
            1, int(getattr(self.settings, "memory_topic_segments", 5))
        )
        covered_segment = segment_through(state) // segment_turns
        through_segment = topic_through(state)
        info: dict[str, Any] = {
            "triggered": False,
            "reason": "disabled",
            "topic_through_segment": through_segment,
            "segment_through": covered_segment,
            "topic_index": None,
            "start_segment": None,
            "end_segment": None,
            "start_turn": None,
            "end_turn": None,
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "error": "",
        }
        if not getattr(self.settings, "memory_topics_enabled", False):
            return [], info, []
        start_segment = through_segment + 1
        topic_index = topic_index_for_segment(start_segment, topic_segments)
        (
            first_segment,
            last_segment,
            first_turn,
            last_turn,
        ) = topic_bounds(
            topic_index,
            topic_segments=topic_segments,
            segment_turns=segment_turns,
        )
        info.update(
            reason="below_threshold",
            topic_index=topic_index,
            start_segment=first_segment,
            end_segment=last_segment,
            start_turn=first_turn,
            end_turn=last_turn,
        )
        if covered_segment < last_segment:
            return [], info, []
        expected = list(range(first_segment, last_segment + 1))
        expired = getattr(ctx.budget, "expired", None)
        if callable(expired) and expired():
            mark_topic_failure(state, expected, "budget_expired")
            info.update(reason="budget", error="budget_expired")
            return [], info, []
        remaining_fn = getattr(ctx.budget, "remaining", None)
        remaining = (
            float(remaining_fn())
            if callable(remaining_fn)
            else float(
                getattr(self.settings, "memory_topic_timeout_seconds", 60.0)
            )
        )
        if remaining <= 1.0:
            mark_topic_failure(state, expected, "budget_exhausted")
            info.update(reason="budget", error="budget_exhausted")
            return [], info, []
        try:
            rows = await asyncio.to_thread(
                self._load_segment_rows_by_index,
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                expected,
            )
        except Exception as exc:
            logger.exception(
                "topic summary segment load failed for conversation %s",
                run.conversation_id,
            )
            mark_topic_failure(state, expected, type(exc).__name__)
            info.update(reason="segment_load_error", error=type(exc).__name__)
            return [], info, []
        by_index = {int(row.get("segment_index") or 0): row for row in rows}
        missing = [index for index in expected if index not in by_index]
        if missing:
            mark_topic_failure(state, missing, "missing_segments")
            info.update(reason="missing_segments", error=f"missing={missing}")
            return [], info, []
        info["triggered"] = True
        try:
            body, audit = await self._summarize_topic(
                [by_index[index] for index in expected],
                ctx,
            )
        except Exception as exc:
            logger.exception(
                "topic summary failed for conversation %s segments %s",
                run.conversation_id,
                expected,
            )
            mark_topic_failure(state, expected, type(exc).__name__)
            info.update(reason="summary_error", error=type(exc).__name__)
            return [], info, []
        audits = [audit] if isinstance(audit, dict) else []
        if not body:
            status = str((audit or {}).get("status") or "empty")
            mark_topic_failure(state, expected, status)
            info.update(reason="summary_failed", error=status)
            info["calls"] = int((audit or {}).get("calls") or 0)
            info["prompt_tokens"] = int((audit or {}).get("prompt_tokens") or 0)
            info["completion_tokens"] = int(
                (audit or {}).get("completion_tokens") or 0
            )
            return [], info, audits
        versions = {
            index: int(by_index[index].get("summary_version") or 1)
            for index in expected
        }
        actual_start_turn = min(
            int(by_index[index].get("start_turn") or first_turn)
            for index in expected
        )
        actual_end_turn = max(
            int(by_index[index].get("end_turn") or last_turn)
            for index in expected
        )
        draft = TopicSummaryDraft(
            topic_index=topic_index,
            start_segment=first_segment,
            end_segment=last_segment,
            start_turn=actual_start_turn,
            end_turn=actual_end_turn,
            summary=wrap_topic_summary(
                body,
                first_segment,
                last_segment,
                actual_start_turn,
                actual_end_turn,
            ),
            source_segment_indexes=expected,
            source_segment_versions=versions,
        )
        set_topic_through(state, last_segment)
        clear_topic_failure(state)
        info.update(
            reason="ok",
            calls=int((audit or {}).get("calls") or 0),
            prompt_tokens=int((audit or {}).get("prompt_tokens") or 0),
            completion_tokens=int(
                (audit or {}).get("completion_tokens") or 0
            ),
            error="",
        )
        return [draft], info, audits

    async def _rebuild_topics(
        self,
        run: Any,
        ctx: Any,
        agent: Agent,
    ) -> tuple[
        list[TopicSummaryDraft],
        dict[str, Any],
        list[dict[str, Any]],
    ]:
        """按当前 L1 版本重建被标记为过期的 L2；不删除子摘要。"""
        info: dict[str, Any] = {
            "triggered": False,
            "reason": "disabled",
            "candidate_count": 0,
            "rebuilt": [],
            "errors": [],
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }
        if not getattr(self.settings, "memory_topics_enabled", False):
            return [], info, []
        try:
            rows = await asyncio.to_thread(
                self._load_topic_rebuild_rows,
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                2,
            )
        except Exception:
            logger.exception(
                "topic rebuild load failed for conversation %s",
                run.conversation_id,
            )
            info["reason"] = "load_error"
            return [], info, []
        if not rows:
            info["reason"] = "no_pending"
            return [], info, []
        info["triggered"] = True
        info["candidate_count"] = len(rows)
        drafts: list[TopicSummaryDraft] = []
        audits: list[dict[str, Any]] = []
        for row in rows:
            topic_index = int(row.get("topic_index") or 0)
            start_segment = max(1, int(row.get("start_segment") or 0))
            end_segment = max(
                start_segment, int(row.get("end_segment") or 0)
            )
            expected = list(range(start_segment, end_segment + 1))
            try:
                segments = await asyncio.to_thread(
                    self._load_segment_rows_by_index,
                    run.tenant_id,
                    run.user_id,
                    run.conversation_id,
                    expected,
                )
            except Exception as exc:
                info["errors"].append(
                    {"topic_index": topic_index, "error": type(exc).__name__}
                )
                continue
            by_index = {
                int(item.get("segment_index") or 0): item
                for item in segments
            }
            missing = [index for index in expected if index not in by_index]
            if missing:
                info["errors"].append(
                    {
                        "topic_index": topic_index,
                        "error": "missing_segments",
                        "missing": missing,
                    }
                )
                continue
            body, audit = await self._summarize_topic(
                [by_index[index] for index in expected],
                ctx,
            )
            if isinstance(audit, dict):
                audits.append(audit)
                info["calls"] += int(audit.get("calls") or 0)
                info["prompt_tokens"] += int(audit.get("prompt_tokens") or 0)
                info["completion_tokens"] += int(
                    audit.get("completion_tokens") or 0
                )
            if not body:
                info["errors"].append(
                    {
                        "topic_index": topic_index,
                        "error": str((audit or {}).get("status") or "empty"),
                    }
                )
                continue
            versions = {
                index: int(by_index[index].get("summary_version") or 1)
                for index in expected
            }
            actual_start_turn = min(
                int(by_index[index].get("start_turn") or row.get("start_turn") or 1)
                for index in expected
            )
            actual_end_turn = max(
                int(by_index[index].get("end_turn") or row.get("end_turn") or 1)
                for index in expected
            )
            drafts.append(
                TopicSummaryDraft(
                    topic_index=topic_index,
                    start_segment=start_segment,
                    end_segment=end_segment,
                    start_turn=actual_start_turn,
                    end_turn=actual_end_turn,
                    summary=wrap_topic_summary(
                        body,
                        start_segment,
                        end_segment,
                        actual_start_turn,
                        actual_end_turn,
                    ),
                    source_segment_indexes=expected,
                    source_segment_versions=versions,
                )
            )
            info["rebuilt"].append(topic_index)
        info["reason"] = "ok" if drafts else "rebuild_failed"
        return drafts, info, audits

    def _build_memory_context(
        self,
        run: Any,
        state: AgentState,
        include_summary_derived: bool,
        current_turn: int = 0,
    ) -> Any:
        """按当前问题与 Token 预算组装注入上下文（同步，调用方放线程）。

        Compaction 与业务记忆解耦：``state.summary`` 只表示框架压缩过的短期
        上下文，不再决定业务记忆是否注入。每轮都按数据库最新状态组装，压缩
        快照已叙述到的轮次（``covered_through``）由 builder 过滤掉，避免同一
        段历史在 prompt 里出现两遍；快照之后的新条目、新话题仍然注入。
        """
        settings = self.settings
        covered_through = max(
            summary_through(state),
            summary_covered_turn(state_summary_text(state)),
        )
        recent_limit = max(1, int(getattr(settings, "history_turns", 3)))
        recent_turns = turns_from_context(state.context, current_turn=0)
        recent_text = ""
        if recent_turns:
            # 最近几轮的原文本来就会作为 messages 全量发出去；只有 context
            # 里没有这些轮次时（重建、被裁空）才用记忆块补一份，避免同一段
            # 问答在 system 和 messages 里各出现一次。
            newest = int(recent_turns[-1]["turn"])
            already_in_messages = current_turn > 0 and newest >= current_turn - 1
            if not already_in_messages:
                recent_text = render_summary_input(
                    recent_turns[-recent_limit:]
                )[0]
        max_items = max(
            1, int(getattr(settings, "memory_items_max_items", 20))
        )
        question = str(getattr(run, "question", "") or "")

        def history_recall(payload: dict[str, Any]) -> str:
            limit = int(getattr(settings, "memory_context_recall_turns", 6))
            if limit <= 0:
                return ""
            result = load_history_turns(
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                run.request_id,
                max_turns=limit,
                settings=settings,
            )
            turns = list(getattr(result, "turns", result) or [])
            question = str(
                payload.get("question") or getattr(run, "question", "") or ""
            )
            matched = [
                item
                for item in turns
                if relevance_score(
                    question,
                    f"{item.get('question', '')}\n{item.get('answer', '')}",
                )
                > 0
            ]
            if not matched:
                return ""
            return render_summary_input(matched[-2:])[0]

        budget = MemoryBudget(
            max_total_tokens=int(
                getattr(settings, "memory_context_max_tokens", 3000)
            ),
            overview_tokens=int(
                getattr(settings, "memory_context_overview_tokens", 600)
            ),
            items_tokens=int(
                getattr(settings, "memory_context_items_tokens", 900)
            ),
            topics_tokens=int(
                getattr(settings, "memory_context_topic_tokens", 700)
            ),
            segments_tokens=int(
                getattr(settings, "memory_context_segment_tokens", 500)
            ),
            recent_tokens=int(
                getattr(settings, "memory_context_recent_tokens", 1200)
            ),
            max_topics=int(getattr(settings, "memory_context_max_topics", 2)),
            max_segments=int(
                getattr(settings, "memory_context_max_segments", 2)
            ),
            max_items=max_items,
        )
        # 总览优先读独立表（worker 异步刷新，是最新版本），
        # 表里没有才回退到 AgentState 里的旧总览。
        overview_body = ""
        overview_covered = 0
        memory_dirty = False
        try:
            from agent_service.memory import overview_store
            from agent_service.memory import cursor as cursor_store
            from agent_service.infrastructure.database.session import (
                agent_tenant_scope,
            )

            with agent_tenant_scope(run.tenant_id, run.user_id) as db:
                row = overview_store.get_overview(db, run.conversation_id)
                cursor_row = cursor_store.get_cursor(db, run.conversation_id)
            if row:
                overview_body = str(row.get("body") or "").strip()
                overview_covered = int(row.get("covered_turn") or 0)
            # DIRTY：有消息被删/改，记忆还没重算完。总览可能跨过被删轮次，
            # 这段时间不注入；条目与段本身只读 ACTIVE，已由查询过滤。
            if cursor_row is not None and cursor_row.status == "DIRTY":
                memory_dirty = True
                overview_body = ""
                overview_covered = 0
        except Exception:
            logger.exception(
                "overview load failed for conversation %s",
                run.conversation_id,
            )
        if not overview_body and not memory_dirty:
            overview_body = summary_body(state_summary_text(state)).strip()
            # 这里回退的是压缩快照自身的正文，覆盖范围就是快照覆盖范围。
            overview_covered = covered_through

        # 统一检索引擎：与 memory_search 工具同一套关键词/实体解析、
        # 候选召回、评分与去重逻辑；这里只额外传总览与历史兜底。
        latest_turn = max(
            0,
            int(current_turn or 0) - 1,
            int(segment_through(state) or 0),
            covered_through,
        )
        if include_summary_derived:
            source_types: tuple[str, ...] = AUTO_SOURCE_TYPES
        else:
            # 保留原语义：框架记忆不可用时，结构化条目整体不进上下文。
            source_types = tuple(
                source for source in AUTO_SOURCE_TYPES if source != SOURCE_ITEM
            )
        retrieval_result = RetrievalResult(
            memories=[], retrieval_stats={"status": "skipped"}
        )
        try:
            from agent_service.infrastructure.database.session import (
                agent_tenant_scope,
            )

            with agent_tenant_scope(run.tenant_id, run.user_id) as db:
                retrieval_result = retrieve_memories(
                    db,
                    conversation_id=run.conversation_id,
                    query=question,
                    tenant_id=run.tenant_id,
                    user_id=run.user_id,
                    source_types=source_types,
                    top_k=max_items + int(budget.max_topics) + int(budget.max_segments) + 8,
                    mode="auto",
                    overview=overview_body or None,
                    latest_turn=latest_turn,
                    max_candidates_per_source=int(
                        getattr(settings, "memory_context_topic_candidates", 40)
                    ),
                )
        except Exception:
            logger.exception(
                "memory retrieval failed for conversation %s",
                run.conversation_id,
            )

        built = build_context_from_retrieval(
            result=retrieval_result,
            question=question,
            recent_text=recent_text,
            budget=budget,
            include_summary_derived=include_summary_derived,
            covered_through=covered_through,
            overview_covered_turn=overview_covered,
            history_recall=history_recall,
        )
        built.stats["memory_dirty"] = memory_dirty
        logger.info(
            "memory context conversation=%s stats=%s",
            run.conversation_id,
            {
                key: built.stats.get(key)
                for key in (
                    "status",
                    "estimated_tokens",
                    "injected_items",
                    "memory_dirty",
                    "retrieval",
                )
                if key in built.stats
            },
        )
        return built

    async def _refresh_overview(
        self,
        run: Any,
        ctx: Any,
        agent: Agent,
        *,
        new_segments: list[SummarySegmentDraft],
        topics: list[TopicSummaryDraft] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Incrementally merge new segments/topics into the session overview."""
        state = agent.state
        info: dict[str, Any] = {
            "triggered": False,
            "reason": "no_segments",
            "through_turn": summary_through(state),
            "overview_version": overview_version(state),
            "chars": 0,
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "error": "",
        }
        if not new_segments and not topics:
            return info, []
        overview_max = max(
            500,
            int(getattr(self.settings, "memory_overview_max_chars", 2000)),
        )
        timeout_seconds = max(
            5.0,
            float(getattr(self.settings, "memory_overview_timeout_seconds", 45.0)),
        )
        old_text = state_summary_text(state)
        old_body = summary_body(old_text).strip()
        blocks: list[str] = []
        if old_body:
            blocks.append("【已有会话总览】\n" + old_body)
        covered_ends: list[int] = [
            int(segment.end_turn) for segment in new_segments
        ]
        if topics:
            topic_body = "\n\n".join(
                topic_summary_body(topic.summary)
                for topic in topics
                if topic.summary
            )
            if topic_body:
                blocks.append("【新增主题摘要】\n" + topic_body)
            topic_end = max(int(topic.end_turn) for topic in topics)
            covered_ends.append(topic_end)
            trailing = [
                segment
                for segment in new_segments
                if int(segment.end_turn) > topic_end
            ]
        else:
            trailing = new_segments
        new_body = "\n\n".join(
            segment_summary_body(segment.summary)
            for segment in trailing
            if segment.summary
        )
        if new_body:
            blocks.append("【新增阶段摘要】\n" + new_body)
        if not blocks:
            info["reason"] = "empty"
            return info, []
        # 与段摘要同理：总览不占本轮回答预算，只受自身超时约束。
        remaining = timeout_seconds
        info["triggered"] = True
        started = time.monotonic()
        max_tokens = SEGMENT_MAX_TOKENS
        model = self._model(
            max_tokens=max_tokens,
            temperature=0.1,
            timeout=remaining,
            stream=False,
        )
        take_model = getattr(ctx.budget, "take_model", None)
        if callable(take_model):
            take_model()
        prompt_tokens = 0
        completion_tokens = 0
        finish_reason = ""
        status = "ok"
        body = ""
        try:
            response = await model(
                [
                    SystemMsg(name="system", content=OVERVIEW_SYSTEM_PROMPT),
                    UserMsg(name="user", content="\n\n".join(blocks)),
                ]
            )
        except Exception:
            logger.exception(
                "overview summary failed for conversation %s",
                getattr(run, "conversation_id", ""),
            )
            status = "error"
        else:
            body = summary_body(self._response_text(response)).strip()
            usage = getattr(response, "usage", None)
            prompt_tokens = int(getattr(usage, "input_tokens", 0) or 0)
            completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
            finish_reason = str(getattr(response, "finished_reason", "") or "")
            if not body:
                status = "empty"
        audit = {
            "kind": "llm",
            "purpose": "overview_summary",
            "model": getattr(self.settings, "llm_model", ""),
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "reasoning_tokens": 0,
            "finish_reason": finish_reason,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "status": status,
            "attempts": 1,
            "calls": 1,
            "complete": status == "ok",
        }
        if status != "ok" or not body:
            mark_overview_failure(
                state,
                covered_ends,
                status,
            )
            info.update(
                reason="overview_error" if status == "error" else "overview_empty",
                error=status,
                calls=1,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            return info, [audit]
        if len(body) > overview_max:
            body = body[:overview_max].rstrip() + "…"
        old_range = summary_range(old_text)
        first_turn = (
            old_range[0] if old_range else min(covered_ends)
        )
        last_turn = max(covered_ends)
        state.summary = wrap_summary(
            body,
            [{"turn": first_turn}, {"turn": last_turn}],
        )
        set_summary_through(state, last_turn)
        version = bump_overview_version(state)
        clear_overview_failure(state)
        info.update(
            reason="ok",
            through_turn=last_turn,
            overview_version=version,
            chars=len(body),
            calls=1,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            error="",
        )
        return info, [audit]

    def _segment_floor(
        self,
        tenant_id: Any,
        user_id: Any,
        conversation_id: Any,
    ) -> int:
        with agent_tenant_scope(tenant_id, user_id) as db:
            return int(segment_coverage(db, conversation_id))

    def _load_active_items(
        self,
        tenant_id: Any,
        user_id: Any,
        conversation_id: Any,
        limit: int,
    ) -> list[dict[str, Any]]:
        with agent_tenant_scope(tenant_id, user_id) as db:
            return list_active_items(
                db,
                conversation_id,
                limit=max(1, min(int(limit), MAX_LIST_LIMIT)),
            )

    async def _extract_memory(
        self,
        run: Any,
        ctx: Any,
        *,
        answer: str,
        status: str,
        evidences: list[dict[str, Any]],
    ) -> tuple[
        list[Any] | None,
        list[Any],
        dict[str, Any],
        dict[str, Any] | None,
    ]:
        """LLM semantic extraction; failures never block the final answer."""
        info: dict[str, Any] = {
            "status": "skipped",
            "reason": "disabled",
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "latency_ms": 0,
            "active_items": 0,
            "accepted": 0,
            "invalidated": 0,
            "rejected": 0,
            "error": "",
        }
        if not getattr(self.settings, "memory_extraction_enabled", False):
            return None, [], info, None
        if status not in {"done", "degraded"} or not (answer or "").strip():
            info["reason"] = "incomplete_answer"
            return None, [], info, None
        remaining_fn = getattr(ctx.budget, "remaining", None)
        remaining = (
            float(remaining_fn())
            if callable(remaining_fn)
            else float(
                getattr(self.settings, "memory_extraction_timeout_seconds", 30.0)
            )
        )
        timeout = min(
            float(getattr(self.settings, "memory_extraction_timeout_seconds", 30.0)),
            remaining,
        )
        if timeout <= 1.0:
            info["reason"] = "budget"
            return None, [], info, None
        max_items = max(
            1, int(getattr(self.settings, "memory_extraction_max_items", 8))
        )
        max_tokens = max(
            256, int(getattr(self.settings, "memory_extraction_max_tokens", 2000))
        )
        active_items: list[dict[str, Any]] = []
        try:
            active_items = await asyncio.to_thread(
                self._load_active_items,
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                max_items * 4,
            )
        except Exception:
            logger.exception(
                "memory extraction active item load failed for conversation %s",
                run.conversation_id,
            )
        try:
            drafts, invalidate_ids, extraction_info, audit = await asyncio.to_thread(
                run_llm_extraction,
                get_llm_client(),
                question=str(getattr(run, "question", "") or ""),
                answer=str(answer),
                evidences=evidences,
                active_items=active_items,
                run_id=getattr(run, "run_id", None),
                message_id=getattr(run, "message_id", None),
                turn=int(ctx.turn),
                max_items=max_items,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        except Exception as exc:
            logger.exception(
                "memory extraction failed for conversation %s",
                run.conversation_id,
            )
            info.update(status="error", reason="error", error=type(exc).__name__)
            return None, [], info, None
        info.update(extraction_info)
        info["reason"] = "ok" if info.get("status") == "ok" else info.get("status", "")
        info["active_items"] = len(active_items)
        return drafts, invalidate_ids, info, audit

    async def _rebuild_state(
        self,
        run: Any,
        ctx: Any,
        gap_turns: list[int],
    ) -> tuple[str, list[Any], dict[str, Any]]:
        info: dict[str, Any] = {
            "summary_turns": [],
            "summary_chars": 0,
            "summary_calls": 0,
            "summary_failed_turns": [],
            "summary_skipped": False,
            "summary_complete": False,
            "recent_turns": [],
            "history_source": "api",
            "history_complete": False,
            "history_pages": 0,
            "audit": None,
            "gap_turns": list(gap_turns),
            "rebuild_reason": "",
            "rebuild_failed": False,
            "rebuild_errors": [],
        }
        history_complete = True
        try:
            result = await asyncio.to_thread(
                load_history_turns,
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                run.request_id,
                settings=self.settings,
            )
        except Exception:
            logger.exception(
                "history load failed for conversation %s", run.conversation_id
            )
            turns = []
            info["history_source"] = "unavailable"
            history_complete = False
            info["rebuild_errors"].append("history_unavailable")
        else:
            turns = list(getattr(result, "turns", result) or [])
            history_complete = bool(getattr(result, "complete", True))
            info["history_pages"] = int(getattr(result, "pages", 0) or 0)
        if not turns and getattr(run, "history", None):
            turns = turns_from_history(run.history)
            info["history_source"] = "run_history"
            # run.history only carries the context attached to this run; it is
            # not proof that the full conversation was exported.
            history_complete = False
            if "history_run_fallback" not in info["rebuild_errors"]:
                info["rebuild_errors"].append("history_run_fallback")
        info["history_complete"] = history_complete
        if not history_complete:
            info["rebuild_failed"] = True
            if "history_unavailable" not in info["rebuild_errors"]:
                info["rebuild_errors"].append("history_truncated")
        early, recent = split_history(
            turns, max(1, int(self.settings.history_turns))
        )
        info["recent_turns"] = [int(item["turn"]) for item in recent]
        recent_messages = (
            turns_to_messages(recent)
            if recent
            else self._history_messages(run.history)
        )
        if not early:
            return "", recent_messages, info
        if not self.settings.agent_state_save:
            info["summary_skipped"] = True
            info["summary_skip_reason"] = "state_disabled"
            info["rebuild_failed"] = True
            info["rebuild_errors"].append("state_disabled")
            return "", recent_messages, info
        if ctx.budget.expired():
            info["summary_skipped"] = True
            info["summary_skip_reason"] = "budget"
            info["rebuild_failed"] = True
            info["rebuild_errors"].append("budget")
            return "", recent_messages, info
        try:
            summary, audit = await self._summarize_history(early, ctx)
        except Exception as exc:
            logger.exception(
                "history summary failed for conversation %s", run.conversation_id
            )
            info["summary_skipped"] = True
            info["summary_skip_reason"] = type(exc).__name__
            info["rebuild_failed"] = True
            info["rebuild_errors"].append("summary_error")
            return "", recent_messages, info
        info["audit"] = audit
        info["summary_calls"] = int((audit or {}).get("calls") or 0)
        failed_turns = sorted(
            {int(item) for item in (audit or {}).get("failed_turns") or []}
        )
        covered = {
            int(item) for item in (audit or {}).get("covered_turns") or []
        }
        dropped = [
            int(item["turn"]) for item in early if int(item["turn"]) not in covered
        ]
        info["summary_failed_turns"] = failed_turns
        info["summary_turns"] = sorted(covered)
        info["summary_dropped_turns"] = dropped
        info["summary_complete"] = bool(summary) and not failed_turns and not dropped
        if not summary:
            info["summary_skipped"] = True
            info["summary_skip_reason"] = "empty"
            info["rebuild_errors"].append("summary_empty")
        if failed_turns:
            info["rebuild_errors"].append("summary_partial")
        if dropped:
            info["rebuild_errors"].append("summary_dropped")
        info["summary_chars"] = len(summary)
        if not info["summary_complete"] or not info["history_complete"]:
            info["rebuild_failed"] = True
        return summary, recent_messages, info

    async def _persist(
        self,
        run: Any,
        ctx: Any,
        *,
        answer: str,
        status: str,
        meta: dict[str, Any],
        evidences: list[dict[str, Any]],
        tool_audits: list[dict[str, Any]],
        llm_audits: list[dict[str, Any]],
        usage: dict[str, Any],
        agent: Agent | None,
        state_version: int,
        state_store: AgentStateStore,
    ) -> tuple[bool | None, bool, bool]:
        state_payload: dict[str, Any] | None = None
        state_skipped = False
        skip_reason: str | None = None
        segments: list[SummarySegmentDraft] = []
        segments_info: dict[str, Any] = {}
        topics: list[TopicSummaryDraft] = []
        topics_info: dict[str, Any] = {}
        topic_rebuild_info: dict[str, Any] = {}
        overview_info: dict[str, Any] = {}
        if not self.settings.agent_state_save:
            state_skipped = True
            skip_reason = "state_disabled"
        elif meta.get("agent_state_rebuild_failed") and int(state_version or 0) > 0:
            # 重建失败时保留旧 AgentState：本轮不写，下一轮继续重试。
            state_skipped = True
            skip_reason = "rebuild_failed"
        elif agent is None:
            state_skipped = True
            skip_reason = "agent_unavailable"
        else:
            record_saved_turn(agent.state, ctx.turn)
            if not meta.get("agent_state_rebuild_failed"):
                set_memory_status(agent.state, MEMORY_ACTIVE)
            include_current = status in {"done", "degraded"}
            if getattr(self.settings, "memory_async_write", False):
                # 异步写入路径：对话线程零摘要。persist 在终态事务里只登记
                # 水位并入队，四部分记忆由 worker 的 memory_task 增量生成。
                meta["agent_state_memory_async"] = True
            elif not getattr(self.settings, "memory_segments_enabled", False):
                # Legacy path: keep the rolling summary working when the new
                # segmented summaries are disabled by configuration.
                roll_info, roll_audits = await self._roll_summary(
                    run,
                    ctx,
                    agent,
                    answer=answer,
                )
                if roll_audits:
                    llm_audits.extend(roll_audits)
                    usage["rolling_summary_calls"] = sum(
                        int(item.get("calls") or 0) for item in roll_audits
                    )
                    usage["rolling_summary_prompt_tokens"] = sum(
                        int(item.get("prompt_tokens") or 0)
                        for item in roll_audits
                    )
                    usage["rolling_summary_completion_tokens"] = sum(
                        int(item.get("completion_tokens") or 0)
                        for item in roll_audits
                    )
                meta["agent_state_rolling_summary"] = roll_info
            else:
                segments, segments_info, segment_audits = await self._roll_segments(
                    run,
                    ctx,
                    agent,
                    answer=answer,
                    include_current=include_current,
                )
                if segment_audits:
                    llm_audits.extend(segment_audits)
                    usage["segment_summary_calls"] = sum(
                        int(item.get("calls") or 0) for item in segment_audits
                    )
                    usage["segment_summary_prompt_tokens"] = sum(
                        int(item.get("prompt_tokens") or 0)
                        for item in segment_audits
                    )
                    usage["segment_summary_completion_tokens"] = sum(
                        int(item.get("completion_tokens") or 0)
                        for item in segment_audits
                    )
                meta["agent_state_segments"] = segments_info
                if getattr(self.settings, "memory_topics_enabled", False):
                    (
                        rebuilt_topics,
                        topic_rebuild_info,
                        topic_rebuild_audits,
                    ) = await self._rebuild_topics(run, ctx, agent)
                    if topic_rebuild_audits:
                        llm_audits.extend(topic_rebuild_audits)
                        usage["topic_rebuild_calls"] = sum(
                            int(item.get("calls") or 0)
                            for item in topic_rebuild_audits
                        )
                        usage["topic_rebuild_prompt_tokens"] = sum(
                            int(item.get("prompt_tokens") or 0)
                            for item in topic_rebuild_audits
                        )
                        usage["topic_rebuild_completion_tokens"] = sum(
                            int(item.get("completion_tokens") or 0)
                            for item in topic_rebuild_audits
                        )
                    if rebuilt_topics:
                        topics.extend(rebuilt_topics)
                    if topic_rebuild_info.get("reason") == "rebuild_failed":
                        mark_topic_rebuild_pending(
                            agent.state, reason="topic_rebuild_failed"
                        )
                    elif not topic_rebuild_info.get("candidate_count"):
                        clear_topic_rebuild_pending(agent.state)
                    (
                        rolled_topics,
                        topics_info,
                        topic_audits,
                    ) = await self._roll_topics(run, ctx, agent)
                    if topic_audits:
                        llm_audits.extend(topic_audits)
                        usage["topic_summary_calls"] = sum(
                            int(item.get("calls") or 0)
                            for item in topic_audits
                        )
                        usage["topic_summary_prompt_tokens"] = sum(
                            int(item.get("prompt_tokens") or 0)
                            for item in topic_audits
                        )
                        usage["topic_summary_completion_tokens"] = sum(
                            int(item.get("completion_tokens") or 0)
                            for item in topic_audits
                        )
                    if rolled_topics:
                        topics.extend(rolled_topics)
                    meta["agent_state_topics"] = topics_info
                    meta["agent_state_topic_rebuild"] = topic_rebuild_info
                if segments or topics:
                    overview_info, overview_audits = await self._refresh_overview(
                        run,
                        ctx,
                        agent,
                        new_segments=segments,
                        topics=topics or None,
                    )
                    meta["agent_state_overview"] = overview_info
                    if overview_audits:
                        llm_audits.extend(overview_audits)
                        usage["overview_summary_calls"] = sum(
                            int(item.get("calls") or 0) for item in overview_audits
                        )
                        usage["overview_summary_prompt_tokens"] = sum(
                            int(item.get("prompt_tokens") or 0)
                            for item in overview_audits
                        )
                        usage["overview_summary_completion_tokens"] = sum(
                            int(item.get("completion_tokens") or 0)
                            for item in overview_audits
                        )
            meta["agent_state_summary_through_turn"] = int(
                summary_through(agent.state)
            )
            meta["agent_state_segment_through_turn"] = int(
                segment_through(agent.state)
            )
            meta["agent_state_topic_through_segment"] = int(
                topic_through(agent.state)
            )
            meta["agent_state_overview_version"] = int(
                overview_version(agent.state)
            )
            released = compact_agent_state(agent.state)
            meta["agent_state_released_blocks"] = released
            try:
                state_payload = state_store.serialize(agent.state)
            except AgentStateTooLarge:
                try:
                    await agent.compress_context()
                    state_payload = state_store.serialize(agent.state)
                except Exception:
                    logger.exception("agent state compression failed")
                    state_skipped = True
                    skip_reason = "compression_error"
            except Exception:
                logger.exception("agent state serialization failed")
                state_skipped = True
                skip_reason = "serialization_error"

        memory_drafts: list[Any] | None = None
        memory_invalidate_ids: list[Any] = []
        if agent is not None:
            (
                memory_drafts,
                memory_invalidate_ids,
                extraction_info,
                extraction_audit,
            ) = await self._extract_memory(
                run,
                ctx,
                answer=answer,
                status=status,
                evidences=evidences,
            )
            meta["memory_extraction"] = extraction_info
            if extraction_audit:
                llm_audits.append(extraction_audit)
            usage["memory_extraction_calls"] = int(
                extraction_info.get("calls") or 0
            )
            usage["memory_extraction_prompt_tokens"] = int(
                extraction_info.get("prompt_tokens") or 0
            )
            usage["memory_extraction_completion_tokens"] = int(
                extraction_info.get("completion_tokens") or 0
            )
            meta["llm_runs"] = len(llm_audits)

        meta["agent_state_skipped"] = state_skipped
        meta["agent_state_skip_reason"] = skip_reason
        persist_task = asyncio.create_task(
            asyncio.to_thread(
                persist_turn,
                tenant_id=run.tenant_id,
                user_id=run.user_id,
                conversation_id=run.conversation_id,
                message_id=run.message_id,
                request_id=run.request_id,
                question=run.question,
                answer=answer,
                status=status,
                meta=meta,
                evidences=evidences,
                tool_audits=tool_audits,
                llm_audits=llm_audits,
                usage=usage,
                agent_state=state_payload,
                agent_state_version=state_version if state_payload is not None else None,
                elapsed_ms=int(ctx.budget.elapsed_ms()),
                run_id=run.run_id,
                worker_id=getattr(run, "worker_id", None),
                attempt=getattr(run, "attempt", None),
                segments=segments or None,
                topics=topics or None,
                memory_drafts=memory_drafts,
                memory_invalidate_ids=memory_invalidate_ids or None,
            )
        )
        # The turn is already produced; a cancellation (timeout, disconnect)
        # must not throw away the collected tool results before they are stored.
        saved, run_finalized = await _await_write(persist_task)
        return saved, state_skipped, run_finalized

    async def stream(self, run: Any) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        started = time.monotonic()
        ctx = build_run_context(run, self.settings, self.gateway)
        state_store = AgentStateStore(self.settings)
        state, state_version = await asyncio.to_thread(
            state_store.load,
            run.tenant_id,
            run.user_id,
            run.conversation_id,
        )
        previous_summary_through = (
            summary_through(state) if state is not None else 0
        )
        state_rebuilt = state is None
        rebuild_reason = "state_missing" if state_rebuilt else ""
        loaded_released = 0
        gap_turns: list[int] = []
        loaded_status = memory_status(state) if state is not None else MEMORY_ACTIVE
        if state is not None and loaded_status != MEMORY_ACTIVE:
            logger.warning(
                "agent state for conversation %s is %s; rebuilding before use",
                run.conversation_id,
                loaded_status,
            )
            state = None
            state_rebuilt = True
            rebuild_reason = f"memory_{loaded_status.lower()}"
        if state is not None and rebuild_pending(state):
            logger.warning(
                "agent state for conversation %s has a pending rebuild; retrying",
                run.conversation_id,
            )
            state = None
            state_rebuilt = True
            rebuild_reason = "state_rebuild_pending"
        if state is not None and state_was_truncated(state):
            logger.warning(
                "agent state for conversation %s contains fallback truncation; "
                "rebuilding from history",
                run.conversation_id,
            )
            state = None
            state_rebuilt = True
            rebuild_reason = "state_truncated"
        if state is not None:
            loaded_released = compact_agent_state(state)
            ensure_turn_marks(state, ctx.turn)
            context_turns = turns_from_context(state.context, current_turn=ctx.turn)
            ensure_summary_cursor(
                state,
                ctx.turn,
                oldest_context_turn=(
                    int(context_turns[0]["turn"]) if context_turns else None
                ),
            )
            gap_turns = detect_gap(state, ctx.turn)
            if len(gap_turns) >= GAP_REBUILD_TURNS:
                logger.warning(
                    "agent state for conversation %s is missing turns %s; rebuilding",
                    run.conversation_id,
                    gap_turns,
                )
                state = None
                state_rebuilt = True
                rebuild_reason = "state_gap"
        rebuild_info: dict[str, Any] = {}
        recent_messages: list[Any] = []
        if state is None:
            state = AgentState(session_id=str(run.conversation_id))
            summary, recent_messages, rebuild_info = await self._rebuild_state(
                run, ctx, gap_turns
            )
            if summary:
                state.summary = summary
            if rebuild_info.get("rebuild_failed"):
                mark_rebuild_pending(state, ctx.turn)
                set_memory_status(
                    state,
                    MEMORY_DEGRADED,
                    reason=";".join(
                        str(item) for item in rebuild_info.get("rebuild_errors") or []
                    )
                    or "rebuild_failed",
                )
            else:
                reset_turn_marks(state, ctx.turn)
                set_memory_status(state, MEMORY_ACTIVE)
                summary_turns = [
                    int(item) for item in rebuild_info.get("summary_turns") or []
                ]
                if summary and rebuild_info.get("summary_complete") and summary_turns:
                    set_summary_through(state, max(summary_turns))
                context_turns = turns_from_context(
                    state.context,
                    current_turn=ctx.turn,
                )
                ensure_summary_cursor(
                    state,
                    ctx.turn,
                    oldest_context_turn=(
                        int(context_turns[0]["turn"]) if context_turns else None
                    ),
                )
            mark_gap(state, gap_turns)
        else:
            mark_gap(state, gap_turns)

        if getattr(self.settings, "memory_segments_enabled", False):
            floor = 0
            # A legacy state has no segment cursor yet; seed it from the
            # segments already persisted in the Agent DB so covered turns are
            # not summarized a second time.
            if state_rebuilt or SEGMENT_THROUGH_KEY not in state.middle_context:
                try:
                    floor = await asyncio.to_thread(
                        self._segment_floor,
                        run.tenant_id,
                        run.user_id,
                        run.conversation_id,
                    )
                except Exception:
                    logger.exception(
                        "segment coverage load failed for conversation %s",
                        run.conversation_id,
                    )
                    floor = 0
            ensure_segment_cursor(
                state,
                ctx.turn,
                covered_floor=max(floor, summary_through(state)),
            )

        if getattr(self.settings, "memory_topics_enabled", False):
            topic_floor = 0
            if state_rebuilt or topic_through(state) <= 0:
                try:
                    topic_floor = await asyncio.to_thread(
                        self._topic_floor,
                        run.tenant_id,
                        run.user_id,
                        run.conversation_id,
                        max(
                            1,
                            int(
                                getattr(
                                    self.settings, "memory_segment_turns", 10
                                )
                            ),
                        ),
                    )
                except Exception:
                    logger.exception(
                        "topic coverage load failed for conversation %s",
                        run.conversation_id,
                    )
                    topic_floor = 0
            ensure_topic_cursor(
                state,
                covered_floor=max(topic_floor, topic_through(state)),
            )

        summary_items_invalidated = 0
        if state_rebuilt:
            through_turn = previous_summary_through
            if through_turn <= 0:
                through_turn = max(0, ctx.turn - 1)
            if through_turn > 0:
                summary_items_invalidated = await asyncio.to_thread(
                    _invalidate_summary_derived_memory,
                    run.tenant_id,
                    run.user_id,
                    run.conversation_id,
                    through_turn,
                )
        usable_memory = memory_usable(state)
        structured_memory: dict[str, Any] = {}
        memory_context_stats: dict[str, Any] = {}
        memory_context_ok = False
        if getattr(self.settings, "memory_context_enabled", False):
            try:
                built = await asyncio.to_thread(
                    self._build_memory_context,
                    run,
                    state,
                    usable_memory,
                    int(ctx.turn),
                )
            except Exception:
                logger.exception(
                    "memory context build failed for conversation %s",
                    run.conversation_id,
                )
                memory_context_stats = {"status": "error"}
            else:
                memory_context_ok = True
                ctx.memory_context_block = built.block
                # Compaction 的快照只用总览部分：结构化条目每轮从数据库注入，
                # 固化进 summary 会让旧条目盖过后来的更新。
                ctx.memory_overview_block = str(
                    built.stats.get("overview_block") or ""
                )
                ctx.memory_overview_covered_turn = int(
                    built.stats.get("overview_covered_turn") or 0
                )
                memory_context_stats = built.stats
                structured_memory = {
                    "status": str(built.stats.get("status", "ok")),
                    "source": "memory_context_builder",
                    "injected_count": int(
                        built.stats.get("injected_items", 0) or 0
                    ),
                    "dropped_count": len(
                        built.stats.get("dropped_items") or []
                    ),
                }
        if not memory_context_ok:
            structured_memory = await asyncio.to_thread(
                _load_structured_memory,
                self.settings,
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                usable_memory,
            )
            ctx.memory_items_block = str(
                structured_memory.pop("block", "") or ""
            )
        # 业务记忆不再随 summary 一起被整体抑制：压缩只影响短期上下文，
        # 长期记忆每轮按最新数据库状态组装（去重由 covered_through 完成）。
        ctx.memory_suppressed = False

        meta: dict[str, Any] = {
            "engine": "agentscope",
            "conversation_id": str(run.conversation_id),
            "message_id": str(run.message_id),
            "request_id": str(run.request_id),
            "timeout_seconds": ctx.budget.timeout_seconds,
            "turn": ctx.turn,
            "agent_state_version": state_version,
            "agent_state_rebuilt": state_rebuilt,
            "agent_state_rebuild_reason": rebuild_reason,
            "agent_state_rebuild_failed": bool(rebuild_info.get("rebuild_failed")),
            "agent_state_rebuild_complete": bool(
                rebuild_info.get("history_complete", False)
            )
            and not bool(rebuild_info.get("rebuild_failed")),
            "agent_state_history_complete": bool(
                rebuild_info.get("history_complete", False)
            ),
            "agent_state_history_pages": rebuild_info.get("history_pages", 0),
            "agent_state_rebuild_errors": rebuild_info.get("rebuild_errors", []),
            "agent_state_summary_complete": bool(
                rebuild_info.get("summary_complete", False)
            ),
            "agent_state_summary_failed_turns": rebuild_info.get(
                "summary_failed_turns", []
            ),
            "agent_state_gap_turns": gap_turns,
            "agent_state_summary_turns": rebuild_info.get("summary_turns", []),
            "agent_state_summary_chars": rebuild_info.get("summary_chars", 0),
            "agent_state_summary_skipped": rebuild_info.get("summary_skipped", False),
            "agent_state_summary_calls": rebuild_info.get("summary_calls", 0),
            "agent_state_summary_dropped_turns": rebuild_info.get(
                "summary_dropped_turns", []
            ),
            "agent_state_summary_through_turn": summary_through(state),
            "agent_state_segment_through_turn": segment_through(state),
            "agent_state_topic_through_segment": topic_through(state),
            "agent_state_overview_version": overview_version(state),
            "agent_state_context_turns": rebuild_info.get("recent_turns", []),
            "agent_state_loaded_released_blocks": loaded_released,
            "memory_items": structured_memory,
            "memory_context": memory_context_stats,
            "memory_items_invalidated": summary_items_invalidated,
            "stream_mode": self.settings.answer_stream_mode,
            "context": {
                "size": self.settings.llm_context_size,
                "trigger_ratio": 0.7,
                "trigger_tokens": int(self.settings.llm_context_size * 0.7),
            },
        }
        yield ("meta", dict(meta))
        yield ("plan", plan_payload(ctx))

        trace: list[dict[str, Any]] = []
        agent: Agent | None = None
        bridge = EventBridge(ctx.collector, ctx.budget, getattr(ctx, "tool_registry", None))
        final_answer = ""
        final_verify = VerifyResult(passed=False, issues=["not_started"])
        status = "degraded"
        degraded = True
        revised = False
        answer_source = "agent"
        context_middleware = ContextPruningMiddleware()
        probe = ContextProbeMiddleware(
            summary=state.summary if isinstance(state.summary, str) else "",
            recent_questions=[
                str(item.get_text_content())
                for item in recent_messages
                if getattr(item, "role", "") == "user"
            ],
        )
        time_budget = TimeBudgetMiddleware(
            ctx.budget,
            ctx.budget.convergence_seconds or CONVERGENCE_SECONDS,
        )
        compaction = CompactionMiddleware(
            block_provider=lambda: _compaction_snapshot(ctx),
            enabled=bool(
                getattr(self.settings, "memory_compaction_rewrite", False)
            ),
        )

        if ctx.plan.unsupported:
            final_answer = unsupported_answer(ctx.plan.note)
            final_verify = VerifyResult(passed=True)
            status = "done"
            degraded = False
            answer_source = "unsupported"
            trace.append({"state": "UNSUPPORTED", "ms": int((time.monotonic() - started) * 1000)})
        else:
            model = self._model()
            agent = Agent(
                name=AGENT_NAME,
                system_prompt=build_agent_system_prompt(ctx),
                model=model,
                toolkit=self._toolkit(ctx),
                state=state,
                context_config=self._context_config(),
                react_config=self._react_config(ctx),
                middlewares=[context_middleware, compaction, time_budget, probe],
            )
            if state_rebuilt and recent_messages:
                await agent.observe(recent_messages)

            async def drive(
                target: Agent,
                content: str,
                metadata: dict[str, Any] | None = None,
            ) -> AsyncIterator[tuple[str, Any]]:
                final_msg: Msg | None = None
                finished_reason: str | None = None
                async for item in target.reply_stream(
                    UserMsg(name="user", content=content, metadata=metadata),
                    yield_final_msg=True,
                ):
                    if isinstance(item, Msg):
                        final_msg = item
                        yield ("_final_msg", item)
                        continue
                    if isinstance(item, ReplyEndEvent):
                        finished_reason = _reason_value(item.finished_reason)
                    for event_name, data in bridge.handle(item):
                        yield event_name, data
                if finished_reason is None and final_msg is not None:
                    finished_reason = _reason_value(final_msg.finished_reason)
                if finished_reason is None:
                    raise RuntimeError("AGENT_PAUSED_UNSUPPORTED")
                if finished_reason == ReplyFinishedReason.INTERRUPTED.value:
                    raise TimeoutError("AGENT_FINISHED_INTERRUPTED")
                if finished_reason not in {
                    ReplyFinishedReason.COMPLETED.value,
                    ReplyFinishedReason.EXCEED_MAX_ITERS.value,
                }:
                    raise RuntimeError(f"AGENT_FINISHED_{finished_reason.upper()}")

            try:
                async with asyncio.timeout(ctx.budget.timeout_seconds):
                    final_msg = None
                    async for event_name, data in drive(
                        agent,
                        run.question,
                        metadata={"turn": int(ctx.turn)},
                    ):
                        if event_name == "_final_msg":
                            final_msg = data
                        else:
                            yield event_name, data

                    raw_answer = final_msg.get_text_content() if final_msg is not None else ""
                    evidences = ctx.collector.public_evidences()
                    guard = guard_answer(
                        raw_answer or "",
                        evidences,
                        "; ".join(ctx.collector.error_messages()),
                        verify_numbers=not self.settings.ifind_raw_passthrough,
                    )
                    final_answer = guard.answer
                    final_verify = guard.verify
                    degraded = guard.degraded
                    revised = guard.repaired

                    incomplete = not answer_is_complete(final_answer)
                    if incomplete:
                        logger.warning(
                            "incomplete agent answer len=%d head=%r tail=%r",
                            len(final_answer),
                            final_answer[:400],
                            final_answer[-400:],
                        )
                    citation_only = citation_only_issues(guard.verify)
                    if evidences and (
                        incomplete
                        or (guard.degraded and not citation_only)
                        or (not guard.verify.passed and not citation_only)
                    ):
                        if incomplete or guard.degraded:
                            revision_agent = Agent(
                                name=AGENT_NAME,
                                system_prompt=SYNTHESIS_SYSTEM_PROMPT,
                                model=self._model(
                                    max_tokens=max(
                                        self.settings.llm_max_tokens,
                                        SYNTHESIS_MAX_TOKENS,
                                    ),
                                    temperature=0.1,
                                    timeout=SYNTHESIS_TIMEOUT_SECONDS,
                                    stream=False,
                                ),
                                toolkit=Toolkit(tools=[]),
                                state=AgentState(
                                    session_id=f"{run.conversation_id}:synthesis",
                                    context=_synthesis_context(run.question),
                                ),
                                context_config=self._context_config(),
                                middlewares=[context_middleware],
                                react_config=ReActConfig(
                                    max_iters=1,
                                    interruption_message="本次修订已中断，正在整理已获取的数据。",
                                    interruption_raise_cancelled_error=True,
                                ),
                            )
                            revision_text = _synthesis_prompt(
                                evidences,
                                question=run.question,
                                draft=guard.answer,
                            )
                        else:
                            revision_agent = Agent(
                                name=AGENT_NAME,
                                system_prompt=build_agent_system_prompt(ctx),
                                model=model,
                                toolkit=Toolkit(tools=[]),
                                state=agent.state,
                                context_config=self._context_config(),
                                middlewares=[context_middleware],
                                react_config=ReActConfig(
                                    max_iters=1,
                                    interruption_message="本次修订已中断，正在整理已获取的数据。",
                                    interruption_raise_cancelled_error=True,
                                ),
                            )
                            revision_text = revision_message(
                                guard.answer, guard.verify.issues
                            )
                        revision_msg = None
                        async for event_name, data in drive(
                            revision_agent,
                            revision_text,
                            metadata={"turn": int(ctx.turn), "revision": True},
                        ):
                            if event_name == "_final_msg":
                                text = data.get_text_content() or ""
                                if text and "maximum reasoning-acting iterations" not in text:
                                    revision_msg = data
                            else:
                                yield event_name, data
                        if revision_msg is not None:
                            revision_guard = guard_answer(
                                revision_msg.get_text_content() or "",
                                evidences,
                                "revision",
                                verify_numbers=not self.settings.ifind_raw_passthrough,
                            )
                            revision_ok = (
                                revision_guard.verify.passed
                                or citation_only_issues(revision_guard.verify)
                            )
                            if not (
                                revision_ok
                                and answer_is_complete(revision_guard.answer)
                            ):
                                logger.warning(
                                    "revision output rejected: %r",
                                    (revision_msg.get_text_content() or "")[:2000],
                                )
                                logger.warning(
                                    "revision raw content: %r",
                                    str(getattr(revision_msg, "content", ""))[:2000],
                                )
                            if revision_ok and answer_is_complete(revision_guard.answer):
                                final_answer = revision_guard.answer
                                final_verify = revision_guard.verify
                                degraded = revision_guard.degraded or not revision_guard.verify.passed
                                revised = True
                            else:
                                final_answer = digest_answer(
                                    evidences,
                                    "Agent 修订轮未产出完整答案",
                                )
                                final_verify = revision_guard.verify
                                degraded = True
                                revised = True
                                answer_source = "digest"
                        else:
                            final_answer = digest_answer(evidences, "Agent 修订轮未产出文本")
                            degraded = True
                            revised = True
                            answer_source = "digest"

                    if not revised and guard.repaired:
                        revised = True
                    status = "done" if final_verify.passed and not degraded else "degraded"
                    if degraded and answer_source == "agent":
                        answer_source = "degraded"
                    trace.append(
                        {
                            "state": "AGENT",
                            "ms": int((time.monotonic() - started) * 1000),
                            "repaired": revised,
                            "degraded": degraded,
                        }
                    )
            except (TimeoutError, APITimeoutError) as exc:
                model_timeout = isinstance(exc, APITimeoutError)
                timeout_seconds = (
                    self.settings.llm_timeout_seconds
                    if model_timeout
                    else ctx.budget.timeout_seconds
                )
                logger.warning(
                    "agent %s timed out after %.1fs; returning evidence digest",
                    "model call" if model_timeout else "turn",
                    timeout_seconds,
                )
                evidences = ctx.collector.public_evidences()
                final_answer, answer_source, timeout_state = _timeout_fallback(
                    evidences,
                    model_timeout=model_timeout,
                )
                if self.settings.ifind_raw_passthrough:
                    _, final_verify = verify_raw_answer(final_answer, evidences)
                else:
                    final_verify = verify_answer(final_answer, evidences)
                status = "degraded"
                degraded = True
                revised = False
                agent = None
                meta["timeout"] = True
                meta["degraded_reason"] = answer_source
                if model_timeout:
                    meta["model_timeout"] = True
                trace.append(
                    {
                        "state": timeout_state,
                        "ms": int((time.monotonic() - started) * 1000),
                        "timeout_seconds": int(timeout_seconds),
                    }
                )

        evidences = ctx.collector.public_evidences()
        tool_audits = ctx.collector.audits()
        llm_audits = list(bridge.llm_audits)
        summary_audit = rebuild_info.get("audit")
        if isinstance(summary_audit, dict):
            llm_audits.insert(0, summary_audit)
        usage = {**ctx.budget.snapshot(), **bridge.usage()}
        usage["state_rebuilt"] = state_rebuilt
        usage["summary_calls"] = int((summary_audit or {}).get("calls") or 0)
        usage["summary_prompt_tokens"] = int(
            (summary_audit or {}).get("prompt_tokens") or 0
        )
        usage["summary_completion_tokens"] = int(
            (summary_audit or {}).get("completion_tokens") or 0
        )
        if degraded:
            meta.setdefault("degraded_reason", answer_source)

        meta.update(
            {
                "plan": plan_payload(ctx),
                "verify": verify_payload(final_verify, final_answer, evidences),
                "trace": trace,
                "errors": ctx.collector.error_messages()[:20],
                "budget": usage,
                "evidence_count": len(evidences),
                "tool_runs": len(tool_audits),
                "llm_runs": len(llm_audits),
                "repaired": revised,
                "degraded": degraded,
                "answer_source": answer_source,
                "context_compression": context_middleware.snapshot(),
                "agent_state_prompt_probe": probe.snapshot(),
                "time_budget": time_budget.snapshot(),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
        )

        async with asyncio.timeout(ctx.budget.timeout_seconds + PERSIST_GRACE_SECONDS):
            saved, state_skipped, run_finalized = await self._persist(
                run,
                ctx,
                answer=final_answer,
                status=status,
                meta=meta,
                evidences=evidences,
                tool_audits=tool_audits,
                llm_audits=llm_audits,
                usage=usage,
                agent=agent,
                state_version=state_version,
                state_store=state_store,
            )

        usage["agent_state_saved"] = saved
        usage["agent_state_skipped"] = state_skipped
        usage["agent_state_conflict"] = bool(saved is False)
        verdict = verify_payload(final_verify, final_answer, evidences)
        verdict["repaired"] = revised
        verdict["degraded"] = degraded
        yield ("verify", verdict)
        # 正文已由模型流式下发（EventBridge 转发 TextBlockDeltaEvent）；
        # 这里只补一份定稿，供前端在 done 时以校验后的文本为准。
        yield ("usage", usage)
        yield (
            "done",
            {
                "status": status,
                "message_id": str(run.message_id),
                "conversation_id": str(run.conversation_id),
                "request_id": str(run.request_id),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "agent_state_saved": saved,
                "run_finalized": run_finalized,
                "answer": final_answer,
            },
        )

from __future__ import annotations

import asyncio
import logging
from math import ceil
import os
import time
from typing import Any, AsyncIterator, Awaitable, Callable

from agentscope.agent import ContextConfig, ReActConfig
from agentscope.credential import OpenAICredential
from agentscope.event import ReplyEndEvent, ToolResultEndEvent

from agent_service.agents.otel_tracing import tracing_middlewares
from agentscope.message import AssistantMsg, Msg, UserMsg
from agentscope.model import OpenAIChatModel
from agentscope.state import AgentState

from agent_service.agents.handoff import HEADER, PROMPT, SCHEMA, HandoffModel, HandoffPersistenceMiddleware
from agent_service.agents.handoff import ServingAgent as Agent
from agentscope.types import ReplyFinishedReason

from agent_service.agents.context_budget import tool_result_budget
from agent_service.agents.context_pruning import ContextPruningMiddleware
from agent_service.agents.context_probe import ContextProbeMiddleware
from agent_service.agents.time_budget import CONVERGENCE_SECONDS, TimeBudgetMiddleware
from agent_service.agents.turn_delivery import TurnDeliveryMiddleware
from agent_service.agents.profile_context import UserProfileMiddleware
from agent_service.agents.chat_context import ChatContextBuilder
from agent_service.clients.history_client import load_history_turns
from agent_service.agents.calculation_receipt import valid_receipt_evidences
from agent_service.agents.claim_checker import check_claims
from agent_service.agents.evidence_collector import public_evidence_payload
from agent_service.agents.answer_guard import guard_answer, verify_payload
from agent_service.agents.context import build_agent_system_prompt, unsupported_answer
from agent_service.agents.profiles import profile_of
from agent_service.domain.events import EventBridge
from agent_service.domain.research_progress import EVENT as PROGRESS_EVENT, ResearchProgress
from agent_service.domain.run_result import RunResult
from agent_service.agents.run_context import build_run_context, plan_payload
from agent_service.agents.verify import VerifyResult, strip_citations
from agent_service.core.config import DEFAULT_CONTEXT_COMPRESSION_THRESHOLD, get_settings
from agent_service.tools.loader import ToolLoader
from agent_service.tools.mcp.middleware import MCPGovernance

logger = logging.getLogger(__name__)

def _reason_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, ReplyFinishedReason):
        return value.value
    raw = getattr(value, "value", value)
    return str(raw).lower()


def _final_text(msg: Any) -> str:
    """取本轮最终答复：最后一次工具调用之后的正文。

    一轮 reply 内模型可能先写一版过程稿、调工具、再重写终稿，
    `Msg.get_text_content()` 会把所有 TextBlock 拼起来，正文出现整段重复。
    没有工具调用时退回全量文本，行为与原来一致。
    """
    if msg is None:
        return ""
    blocks = list(getattr(msg, "content", None) or [])
    start = 0
    for index, block in enumerate(blocks):
        if getattr(block, "type", "") == "tool_use":
            start = index + 1
    texts = [
        block.text
        for block in blocks[start:]
        if getattr(block, "type", "") == "text" and (getattr(block, "text", "") or "").strip()
    ]
    if texts:
        return "\n".join(texts)
    return "" if start else msg.get_text_content() or ""


class AgentScopeRunner:
    """Single AgentScope runtime for one chat turn."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def _context_window(self) -> int:
        return getattr(self.settings, "effective_llm_context_size", self.settings.llm_context_size)

    def _compression_threshold(self) -> float:
        return getattr(self.settings, "context_compression_threshold", DEFAULT_CONTEXT_COMPRESSION_THRESHOLD)

    def _model(self) -> OpenAIChatModel:
        return HandoffModel(
            credential=OpenAICredential(
                api_key=self.settings.llm_api_key,
                base_url=self.settings.llm_base_url,
            ),
            model=self.settings.llm_model,
            context_size=self._context_window(),
            parameters=OpenAIChatModel.Parameters(
                temperature=self.settings.llm_temperature,
                max_tokens=self.settings.llm_max_tokens,
            ),
            stream=True,
            max_retries=max(0, min(1, self.settings.model_max_attempts - 1)),
            # 与快路同一口径：混合推理模型默认开思考，ReAct 多步会把 token 烧在推理上。
            extra_body=(
                {"enable_thinking": bool(self.settings.llm_enable_thinking)}
                if getattr(self.settings, "llm_enable_thinking", None) is not None
                else None
            ),
            client_kwargs={"timeout": self.settings.llm_timeout_seconds},
        )

    def _context_config(self) -> ContextConfig:
        return ContextConfig(
            tool_result_limit=tool_result_budget(
                self.settings.tool_result_limit, self._context_window(),
                self._compression_threshold(), self.settings.llm_max_tokens,
            ),
            trigger_ratio=self._compression_threshold(),
            compression_fallback_to_truncation=False,
            compression_tool_enabled=False,
            compression_prompt=PROMPT,
            summary_schema=SCHEMA,
            summary_template=HEADER + "{markdown}",
        )

    def _react_config(self, ctx: Any) -> ReActConfig:
        # Chat defaults to the AgentScope safety ceiling, not a three-step cutoff.
        # Tool quota, convergence guidance and the hard run timeout still apply.
        # Research retains its own explicit iteration budget.
        profile = profile_of(ctx)
        max_iters = profile.steps(self.settings)
        return ReActConfig(
            max_iters=max_iters,
            structured_output_grace_iters=1,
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

    def _history_window(self) -> int:
        """保留 HISTORY_TURNS 指定的最近原始轮次。"""

        configured = int(getattr(self.settings, "history_turns", 3) or 3)
        return max(1, configured)

    async def _load_history_context(
        self,
        run: Any,
        ctx: Any = None,
    ) -> tuple[list[Any], dict[str, Any]]:
        """从 API 取最近的原始对话；不隐式搜索历史或恢复完整框架快照。"""

        chat = await ChatContextBuilder(
            self.settings, history_loader=load_history_turns
        ).build(
            run,
            window=self._history_window(),
            with_profile=False,
            with_memory=False,
        )
        info: dict[str, Any] = {
            "recent_turns": [int(item.get("turn") or 0) for item in chat.recent_turns],
            "history_source": chat.history_source,
            "history_complete": chat.history_complete,
            "history_pages": chat.history_pages,
            "handoff_summary": chat.handoff_summary,
            "handoff_row": chat.handoff_row,
            "handoff_covered": chat.handoff_covered,
            "history_gap_turns": chat.history_gap_turns,
            "canonical_history": chat.canonical_history,
        }
        messages = chat.scope_messages()
        if not messages and getattr(run, "history", None):
            messages = self._history_messages(run.history)
        return messages, info

    async def stream(
        self,
        run: Any,
        *,
        seed_records: list[Any] | None = None,
        ctx: Any = None,
        chat: Any = None,
        emit_header: bool = True,
        upgrade_reason: str | None = None,
        deliver_result: Callable[[RunResult], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """执行一条 run。

        ``ctx`` / ``chat``：快路升级上来时把它已经构建好的运行上下文与聊天上下文
        传进来，避免重跑 ``build_run_context`` 再读一次历史和画像——升级本来是为了
        更准，不该为此多付一次初始化。

        ``emit_header``：一个 Run 只允许一份初始化事件。快路已经发过 meta/plan 时
        这里只发 ``route_upgrade``，前端和 SSE 回放就不会看到两套引擎头。
        """

        started = time.monotonic()
        ctx = ctx or build_run_context(run, self.settings)
        ctx.ensure_capabilities()
        # 快路升级上来时把它已经取到的证据带进来，避免重复网络调用。
        # 默认 None，research 侧行为与原来完全一致。
        if seed_records:
            ctx.collector.records.extend(seed_records)
        # 两类 Agent：chat 轻量快出，research 深挖多轮，提示词与工具面各自独立。
        profile = profile_of(ctx)

        # Rehydrate only the committed handoff and recent API messages.
        if chat is None:
            recent_messages, history_info = await self._load_history_context(run, ctx)
        else:
            recent_messages = chat.scope_messages()
            history_info = {
                "handoff_summary": getattr(chat, "handoff_summary", ""),
                "handoff_row": getattr(chat, "handoff_row", None),
                "handoff_covered": getattr(chat, "handoff_covered", 0),
                "history_gap_turns": getattr(chat, "history_gap_turns", 0),
                "canonical_history": getattr(chat, "canonical_history", []),
                "history_source": chat.history_source,
                "history_complete": chat.history_complete,
                "history_pages": chat.history_pages,
                "recent_turns": [int(item.get("turn") or 0) for item in chat.recent_turns],
            }

        meta: dict[str, Any] = {
            "engine": "agentscope",
            "conversation_id": str(run.conversation_id),
            "message_id": str(run.message_id),
            "request_id": str(run.request_id),
            "timeout_seconds": ctx.budget.timeout_seconds,
            "turn": ctx.turn,
            "history_source": history_info.get("history_source", "api"),
            "history_complete": bool(history_info.get("history_complete", False)),
            "history_pages": history_info.get("history_pages", 0),
            "history_turns": history_info.get("recent_turns", []),
            "stream_mode": self.settings.answer_stream_mode,
            "context": {
                "size": self._context_window(),
                "trigger_ratio": self._compression_threshold(),
                "trigger_tokens": ceil(self._context_window() * self._compression_threshold()),
            },
        }
        if emit_header:
            yield ("meta", dict(meta))
            yield ("plan", plan_payload(ctx))
        else:
            # 换执行器不重置事件身份：沿用同一个 Run，只补一条升级说明。
            yield (
                "route_upgrade",
                {
                    "from": "fast_path",
                    "to": "agent_loop",
                    "reason": upgrade_reason or "no_evidence",
                    "history_source": meta.get("history_source"),
                    "history_turns": meta.get("history_turns"),
                },
            )


        trace: list[dict[str, Any]] = []
        bridge = EventBridge(ctx.collector, ctx.budget, getattr(ctx, "operations", None))
        progress = ResearchProgress(run)
        if not ctx.plan.unsupported:
            progress.start()
        if initial_progress := progress.changed():
            yield (PROGRESS_EVENT, initial_progress)
        status = "done"
        quality = "normal"
        issues = []
        repaired = False
        answer_source = "agent"
        context_middleware = ContextPruningMiddleware(propagate_errors=True)
        recent_questions = [
            str(item.get_text_content())
            for item in recent_messages
            if getattr(item, "role", "") == "user"
        ]
        probe = ContextProbeMiddleware(summary="", recent_questions=recent_questions)
        time_budget = TimeBudgetMiddleware(
            ctx.budget,
            ctx.budget.convergence_seconds or CONVERGENCE_SECONDS,
        )

        # Memory remains a read-only input to the runtime.
        memory_service_url = str(
            getattr(self.settings, "memory_service_url", "")
            or os.environ.get("MEMORY_SERVICE_URL", "")
        ).strip()

        # 用户投资画像：读 API 侧内部接口，只读、失败不阻断。
        # 注入层两段拼在一条消息里：画像（用户自述）+ 记忆索引（记忆服务现拼）。
        profile_middleware: UserProfileMiddleware | None = None
        profile_enabled = bool(getattr(self.settings, "user_profile_enabled", True))
        if profile_enabled or memory_service_url:
            profile_middleware = UserProfileMiddleware(
                base_url=self.settings.api_service_url,
                internal_token=self.settings.agent_internal_token,
                user_id_provider=lambda: getattr(ctx.run, "user_id", None),
                tenant_id_provider=lambda: getattr(ctx.run, "tenant_id", None),
                cache_ttl=float(
                    getattr(self.settings, "user_profile_cache_ttl_seconds", 60) or 0
                ),
                memory_base_url=memory_service_url,
                profile_enabled=profile_enabled,
                recent_questions=tuple(recent_questions[-3:]),
                task_type_provider=lambda: "research" if profile.key == "research" else (
                    getattr(ctx.run, "task_type", None) or getattr(ctx.run, "mode", None)
                ),
            )

        persistence = None
        dynamic_audit = None
        selection_diagnostics = None
        if ctx.plan.unsupported:
            final_answer = unsupported_answer(ctx.plan.note)
            final_verify = VerifyResult(passed=True)
            answer_source = "unsupported"
            trace.append({"state": "UNSUPPORTED", "ms": int((time.monotonic() - started) * 1000)})
        else:
            model = self._model()
            summary = history_info.get("handoff_summary") or ""
            chain = tracing_middlewares(run)
            if profile_middleware is not None:
                chain.append(profile_middleware)
            delivery = TurnDeliveryMiddleware(ctx)
            persistence = HandoffPersistenceMiddleware(
                run, self.settings,
                history_info.get("canonical_history", []) if getattr(run, "worker_id", None) else (),
                history_info.get("handoff_row"), history_info.get("handoff_covered", 0),
                history_gap_turns=history_info.get("history_gap_turns", 0),
            )
            chain.extend([context_middleware, persistence, time_budget, delivery, probe])
            from agent_service.agents.otel_tracing import selector_run_trace
            with selector_run_trace(ctx, chain):
                ctx.selector_history = tuple(recent_questions[-3:])
                toolkit = await ToolLoader().toolkit(ctx)
                if discovery := getattr(toolkit, "financial_discovery", None):
                    from agent_service.tools.akshare.diagnostics import SelectionDiagnostics
                    from agent_service.tools.akshare.toolkit import ToolSchemaAudit

                    dynamic_audit = ToolSchemaAudit(discovery)
                    selection_diagnostics = SelectionDiagnostics(toolkit.tool_groups)
                    chain.append(dynamic_audit)
                mcp_governance = MCPGovernance(ctx)
                agent = Agent(
                    name=profile.agent_name,
                    system_prompt=build_agent_system_prompt(ctx),
                    model=model,
                    state=AgentState(summary=HEADER + summary if summary else ""),
                    toolkit=toolkit,
                    context_config=self._context_config(),
                    react_config=self._react_config(ctx),
                    middlewares=chain,
                )
                agent.handoff = persistence
                if recent_messages:
                    await agent.observe(recent_messages)

                async with asyncio.timeout(ctx.budget.timeout_seconds):
                    final_msg = None
                    finished_reason = None
                    question = UserMsg(name="user", content=run.question, metadata={"turn": int(ctx.turn)})
                    delivery.question_id = question.id
                    delivery.dump_messages("user_entry", [question], question_id=question.id)
                    async for item in agent.reply_stream(question, yield_final_msg=True):
                        if isinstance(item, Msg):
                            final_msg = item
                            continue
                        if isinstance(item, ReplyEndEvent):
                            finished_reason = _reason_value(item.finished_reason)
                        delivery.trace_tool_event(item)
                        mcp_governance.observe(agent, item)
                        if selection_diagnostics is not None:
                            selection_diagnostics.observe(item, agent.state.tool_context.activated_groups)
                            if getattr(item, "tool_call_name", None) == "reset_tools":
                                dynamic_audit.activation_calls += 1
                        progress_changed = False
                        for event, data in bridge.handle(item):
                            if event in {"tool_start", "tool_end"}:
                                progress.observe(event, data, ctx.collector.records)
                                progress_changed = True
                            yield (event, data)
                        if isinstance(item, ToolResultEndEvent):
                            progress.tool_finished(item.tool_call_id)
                            progress_changed = True
                        if progress_changed and (update := progress.changed()):
                            yield (PROGRESS_EVENT, update)

                    reason = finished_reason or _reason_value(getattr(final_msg, "finished_reason", None))
                    if reason == ReplyFinishedReason.INTERRUPTED.value:
                        raise TimeoutError("AGENT_FINISHED_INTERRUPTED")
                    # AgentScope performs a final tool-free call at the iteration limit.
                    if reason not in {ReplyFinishedReason.COMPLETED.value, ReplyFinishedReason.EXCEED_MAX_ITERS.value}:
                        raise RuntimeError("AGENT_NOT_COMPLETED")
                    if bridge.llm_audits and bridge.llm_audits[-1]["finish_reason"] in {
                        "interrupted", "length", "max_tokens", "content_filter", "error",
                    }:
                        raise RuntimeError("MODEL_INCOMPLETE")
                    final_answer = _final_text(final_msg)
                    if final_msg is not None:
                        delivery.dump_messages("final_reply", [final_msg], question_id=question.id)

        evidences = ctx.collector.public_evidences()
        errors = ctx.collector.error_messages()
        claims = []
        if not ctx.plan.unsupported:
            progress.checking()
            if update := progress.changed():
                yield (PROGRESS_EVENT, update)
            guard = guard_answer(
                final_answer,
                evidences,
                verify_numbers=not self.settings.raw_passthrough,
                errors=errors,
                public_search_failed=any(r.channel == "web" and r.error_code for r in ctx.collector.records),
                empty_results=sum(bool((r.evidence or {}).get("empty_result")) for r in ctx.collector.records),
            )
            final_answer, final_verify = guard.answer, guard.verify
            claims = guard.claims
            quality, issues, repaired = guard.answer_quality, guard.quality_issues, guard.repaired
        tool_audits = ctx.collector.audits()
        llm_audits = list(bridge.llm_audits)
        if dynamic_audit is not None:
            selection_diagnostics.group_by_tool.update(discovery.active)
            for audit, schemas in zip(llm_audits, dynamic_audit.rounds):
                audit["tool_schemas"] = schemas
            meta["dynamic_tool_groups"] = {
                "registered_tools": len(discovery.definitions),
                "rejected_contracts": discovery.rejected_count,
                "discovery_events": discovery.events,
                "selector": discovery.selector,
                "native_group_reset_calls": dynamic_audit.activation_calls,
                "model_requests": dynamic_audit.rounds,
                **selection_diagnostics.summary(ctx.collector.records, final_verify.cited_fact_ids),
            }
        usage = {**ctx.budget.snapshot(), **bridge.usage()}
        if dynamic_audit is not None and discovery.selector is not None:
            selector_cost = discovery.selector
            real_main = selection_diagnostics.usage
            main_total = (sum(row["input"] + row["output"] for row in real_main)
                          if real_main and all(row["status"] == "available" for row in real_main) else None)
            selector_total = selector_cost["total_tokens"]
            # Keep the existing main-agent counters stable; this explicit aggregate never
            # substitutes zeros for provider usage that was unavailable.
            usage.update(selector_calls=selector_cost["attempts"],
                         selector_input_tokens=selector_cost["input_tokens"],
                         selector_output_tokens=selector_cost["output_tokens"],
                         selector_total_tokens=selector_total,
                         total_tokens_including_selector=(main_total + selector_total
                             if main_total is not None and selector_total is not None else None),
                         selector_duration_ms=selector_cost["duration_ms"])
        verdict = verify_payload(final_verify, final_answer, evidences, claims=claims)
        verdict["claim_checks"] = check_claims(
            claims, evidences, mode=final_verify.mode, tool_audits=tool_audits, run_id=run.run_id,
        )
        verdict.update(answer_quality=quality, quality_issues=issues, repaired=repaired)
        final_progress = progress.finish(final_answer, verdict)
        if final_progress:
            final_progress["attempt"] = int(getattr(run, "attempt", 1) or 1)
            meta[PROGRESS_EVENT] = final_progress

        meta.update(
            {
                "plan": plan_payload(ctx),
                "verify": verdict,
                "trace": trace,
                "errors": errors[:20],
                "budget": usage,
                "evidence_count": len(evidences),
                "tool_runs": len(tool_audits),
                "memory_hits": ctx.memory_hits,
                "llm_runs": len(llm_audits),
                "repaired": repaired,
                "answer_quality": quality,
                "quality_issues": issues,
                "revision_triggered": False,
                "fallback_triggered": False,
                "answer_source": answer_source,
                "context_compression": {
                    **context_middleware.snapshot(),
                    **(persistence.snapshot() if persistence else {}),
                },
                "context_prompt_probe": probe.snapshot(),
                "time_budget": time_budget.snapshot(),
                # 注入层的真实体积：模型没调记忆工具也能答出跨会话事实时，
                # 这里是唯一能区分"注进去了"和"它自己编对了"的证据。
                "memory_context_chars": int(
                    getattr(profile_middleware, "last_injected_chars", 0) or 0
                ),
                "memory_recall_chars": int(
                    getattr(profile_middleware, "last_memory_chars", 0) or 0
                ),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
        )

        result = RunResult(
            run_id=run.run_id, status=status, answer=final_answer, meta=meta,
            evidences=evidences, tool_audits=tool_audits, llm_audits=llm_audits,
            usage=usage, elapsed_ms=int(ctx.budget.elapsed_ms()),
        )
        run_finalized = await deliver_result(result) if deliver_result is not None else False
        if run_finalized and status == "done":
            for evidence in valid_receipt_evidences(run.run_id, evidences, tool_audits):
                yield ("evidence", {"evidence": public_evidence_payload(evidence)})

        logger.info(
            "chat_metrics run=%s engine=agentscope route=agent_loop status=%s "
            "elapsed_ms=%s llm_calls=%s tool_calls=%s total_tokens=%s upgraded=%s",
            getattr(run, "run_id", None),
            status,
            meta.get("elapsed_ms"),
            len(llm_audits),
            len(tool_audits),
            usage.get("total_tokens"),
            not emit_header,
        )
        if repaired:
            yield ("delta_reset", {"reason": "local_repair"})
            yield ("delta", {"text": final_answer})
        if final_progress:
            yield (PROGRESS_EVENT, final_progress)
        yield ("verify", verdict)
        # 正文已由模型流式下发（EventBridge 转发 TextBlockDeltaEvent）；
        # 这里只补一份定稿，供前端在 done 时以校验后的文本为准。
        yield ("usage", usage)
        # 注入层自报体积。meta 事件在模型开始跑之前就发了，那时还不知道注入多少；
        # 没有这条，外部无法判断"没调记忆工具却引用旧结论"是召回还是幻觉。
        yield (
            "memory_context",
            {
                "chars": meta.get("memory_context_chars", 0),
                "recall_chars": meta.get("memory_recall_chars", 0),
            },
        )
        yield (
            "done",
            {
                "status": status,
                "message_id": str(run.message_id),
                "conversation_id": str(run.conversation_id),
                "request_id": str(run.request_id),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "run_finalized": run_finalized,
                "answer": final_answer,
            },
        )

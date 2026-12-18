from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, AsyncIterator

from agentscope.agent import Agent, ContextConfig, ReActConfig
from agentscope.credential import OpenAICredential
from agentscope.event import ReplyEndEvent
from agentscope.message import AssistantMsg, Msg, SystemMsg, UserMsg
from agentscope.model import OpenAIChatModel
from agentscope.permission import PermissionBehavior
from agentscope.state import AgentState
from agentscope.tool import Toolkit
from agentscope.types import ReplyFinishedReason
from openai import APITimeoutError

from agent_service.agents.context_pruning import ContextPruningMiddleware
from agent_service.agents.context_probe import ContextProbeMiddleware
from agent_service.agents.time_budget import CONVERGENCE_SECONDS, TimeBudgetMiddleware
from agent_service.agents.memory_service import MemoryServiceMiddleware
from agent_service.agents.memory_mcp import build_memory_mcp
from agent_service.tools.memory_tools import ConversationReadTool
from agent_service.agents.profile_context import UserProfileMiddleware
from agent_service.agents.chat_context import ChatContextBuilder
from agent_service.clients.history_client import load_history_turns
from agent_service.agents.answer_format import answer_is_complete
from agent_service.agents.answer_guard import (
    digest_answer,
    guard_answer,
    revision_message,
    verify_payload,
)
from agent_service.agents.context import build_agent_system_prompt, unsupported_answer
from agent_service.agents.evidence_text import readable
from agent_service.agents.fiscal import (
    annual_year, cite_statement_fields, fiscal_answer, fiscal_quarter, million_usd,
    quarter_series_query, statement_fields, statement_scope_query,
)
from agent_service.agents.profiles import profile_of
from agent_service.domain.events import EventBridge
from agent_service.infrastructure.events.persist import persist_turn
from agent_service.agents.run_context import build_run_context, plan_payload
from agent_service.agents.verify import (
    VerifyResult,
    citation_only_issues,
    strip_citations,
    verify_answer,
    verify_raw_answer,
)
from agent_service.core.config import get_settings
from agent_service.tools.agentscope_tools import create_tools

logger = logging.getLogger(__name__)

AGENT_NAME = "investment_research_agent"
SYNTHESIS_MAX_TOKENS = 16384
SYNTHESIS_TIMEOUT_SECONDS = 240.0
PERSIST_GRACE_SECONDS = 150
SYNTHESIS_SYSTEM_PROMPT = """这一步只做最终成文，不得调用任何工具。
只使用用户消息中 <tool_observation> 里的原文，不得编造数字、事件和结论；取不到就写“未取到”。
每个数字后紧跟工具返回里给出的编号，原样照抄行首的 [fact_id] 或 call 属性，不要自己拼；括号内只写编号，不加媒体名、日期和链接。
历史回答里的编号一律作废，只引用本次 observation 给出的编号。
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
    return msg.get_text_content() or ""


def _fiscal_rules(question: str, previous: str = "") -> str:
    if "仅凭" in question and "利润表" in question:
        return (
            "\n先用财务工具检索所问公司的年报利润表字段，例如营业收入、净利润，核对可见粒度。"
            "这是字段覆盖问题。只列证据中已有的字段名称，紧接本轮方括号引用，禁止列出具体金额或推算数字。"
            "说明问题要求的粒度，逐项解释哪些输入已具备、还缺哪些拆分项，为什么无法从汇总值反推。"
            "仅判断本次所见字段，不能断言整份年报未披露，至少100字。"
        )
    if fiscal_quarter(question):
        return (
            "\n按财年年份查各季度单季度指标，净销售额查单季度营业收入。查询不带月日。"
            "只接受明确标注单季度的字段，严禁用累计列或把日期标签解释为实际截止日。"
            "说明证据口径和限制，至少80字，保留本轮引用。"
        )
    if not annual_year(question, previous) and "财年截止日" not in question:
        return ""
    rules = (
        "\n【财年核验】金额查询只用公司、财年年份、年报全年累计、指标和指定单位，"
        "不要按截止日查金额，不要加入月日。多期混列须另查单年年报，不能按自然季度选取。"
        "日期列只是数据标签，严禁据此写实际截止日。截止日只认明确的会计年度结束日字段或年报原文。"
        "回答至少80字，说明字段、币种与证据局限，仅引用本轮编号。"
    )
    if million_usd(question, previous) and "财年截止日" not in question:
        rules += (
            "金额取数指定百万美元。表头亿元配合报表币种USD或记账本位币美元即亿美元。"
            "必须同时写原值和换算值（原值乘100，数字后紧跟百万美元），各附引用。禁止推断汇率。"
        )
    return rules


async def _supplement_financials(ctx: Any, query: str) -> None:
    for tool in create_tools(ctx):
        if tool.definition.name != "mcp__ifind-global-stock__global_stock_financial":
            continue
        decision = await tool.check_permissions({"query": query}, None)
        if decision.behavior == PermissionBehavior.ALLOW:
            await tool.call(query=query)
        break


def _synthesis_context(question: str) -> list[Any]:
    value = (question or "").strip()
    return [UserMsg(name="user", content=value)] if value else []

def _synthesis_prompt(
    evidences: list[dict[str, Any]],
    *,
    question: str = "",
    draft: str = "",
    previous_question: str = "",
    extra_rules: str = "",
) -> str:
    blocks: list[str] = []
    for evidence in evidences:
        raw = str(evidence.get("raw_text") or evidence.get("raw_excerpt") or "").strip()
        if not raw:
            continue
        eid = str(evidence.get("id") or f"E{evidence.get('seq', 1)}")
        tool = str(evidence.get("tool") or "tool")
        label = f"[{eid}] " if evidence.get("id") and not evidence.get("facts") else ""
        blocks.append(
            f'<tool_observation tool="{tool}" call="{eid}">\n{label}{readable(raw)}\n</tool_observation>'
        )
    body = "\n\n".join(blocks)
    if len(body) > 60000:
        body = body[:60000] + "\n[原始证据过长，已截断]"
    question = (question or "").strip()
    draft = (draft or "").strip()
    question_block = f"用户问题：{question}\n\n" if question else ""
    if previous_question:
        question_block += (
            "上一轮用户问题仅供解析指代和延续单位、期间，不作为证据，当前问题优先：\n"
            f"<previous_question>{previous_question[:2000]}</previous_question>\n"
        )
    draft_block = f"<draft>\n{draft[:6000]}\n</draft>\n\n" if draft else ""
    return (
        f"{question_block}"
        "本轮工具调用已结束。请只基于以下结构化数据工具与公开网页的原始数据，把上一版草稿补全为完整最终答案，不要再调用工具。\n"
        "用户问题中的标的是唯一分析对象，不得写其他公司。\n"
        "正文至少80字，说明结论、证据字段、关键数据与待确认项。核对指定来源和单位，原文口径不符须说明。"
        "财年数据须有全年口径支持，单个日期或固定年结月日不足以确认全年值或实际截止日，证据不足时明确缺口。"
        "草稿可能有误，以原文为准。引用须完整保留方括号内的证据编号，禁止简写成纯数字序号。\n"
        "用 Markdown 自由组织答案，结构由你根据问题的性质决定；允许加粗、斜体、标题、列表、引用块和行内代码，禁止代码块、表格、图片和 []() 超链接；不要过程说明；有证据时至少出现一处有效引用。\n\n"
        f"{draft_block}{body}\n\n"
        "请给出完整分析，不要只写半句；无法从原文确认的内容直接标明。"
        f"{extra_rules}"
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



class AgentScopeRunner:
    """Single AgentScope runtime for one chat turn."""

    def __init__(self) -> None:
        self.settings = get_settings()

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
            # 与快路同一口径：混合推理模型默认开思考，ReAct 多步会把 token 烧在推理上。
            extra_body=(
                {"enable_thinking": bool(self.settings.llm_enable_thinking)}
                if getattr(self.settings, "llm_enable_thinking", None) is not None
                else None
            ),
            client_kwargs={
                "timeout": timeout
                if timeout is not None
                else self.settings.llm_timeout_seconds
            },
        )

    def _toolkit(self, ctx: Any) -> Toolkit:
        skill_paths = [
            str(path)
            for path in (getattr(ctx, "skill_paths", None) or [])
            if str(path).strip()
        ]
        # Skill+Script 工具与 MCP 工具统一由 create_tools 注入审计链
        # （manifest 声明 → ToolDefinition → AuditedTool → collector）。
        tools = list(create_tools(ctx))
        # 原文回读留在本地：api_db 只有 api-service 能查
        tools.append(ConversationReadTool(ctx))

        # 记忆检索走 MCP：身份按 run 注入 headers，模型看不到 user_id
        mcps: list[Any] = []
        run = getattr(ctx, "run", None)
        memory_mcp = build_memory_mcp(
            settings=self.settings,
            user_id=getattr(run, "user_id", None),
            tenant_id=getattr(run, "tenant_id", None),
            conversation_id=getattr(run, "conversation_id", None),
        )
        if memory_mcp is not None:
            mcps.append(memory_mcp)

        return Toolkit(tools=tools, skills_or_loaders=skill_paths, mcps=mcps)

    def _context_config(self) -> ContextConfig:
        return ContextConfig(
            tool_result_limit=max(6000, self.settings.tool_result_limit),
            trigger_ratio=0.7,
            compression_fallback_to_truncation=False,
        )

    def _react_config(self, ctx: Any) -> ReActConfig:
        # AgentScope 的 ReActConfig.max_iters 默认是 50；不显式传入会让普通
        # 提问也跑满几十次模型调用（每次都带完整工具目录，单次 5s 量级）。
        # 聊天和深度研究是两个 Agent，步数各由自己的 profile 决定。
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
        """与快路共用的历史窗口：配置值，封顶 4 轮。"""

        configured = int(getattr(self.settings, "history_turns", 3) or 3)
        return max(1, min(configured, 4))

    async def _load_history_context(
        self,
        run: Any,
        ctx: Any = None,
    ) -> tuple[list[Any], dict[str, Any]]:
        """从 Agent DB 读会话历史，只保留最近 N 轮作为上下文。

        取数与快路共用 ``ChatContextBuilder``；这里只把结果转成
        AgentScope 消息并整理成 meta 需要的字段。早期轮次不再生成业务摘要，
        超出上下文窗口时交给框架的 CompactionMiddleware 做默认压缩。
        """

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
        }
        messages = chat.scope_messages()
        if not messages and getattr(run, "history", None):
            messages = self._history_messages(run.history)
        return messages, info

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
    ) -> bool:
        """落库本轮结果。上下文无状态，不保存任何会话快照。"""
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
                elapsed_ms=int(ctx.budget.elapsed_ms()),
                run_id=run.run_id,
                worker_id=getattr(run, "worker_id", None),
                attempt=getattr(run, "attempt", None),
            )
        )
        # The turn is already produced; a cancellation (timeout, disconnect)
        # must not throw away the collected tool results before they are stored.
        return await _await_write(persist_task)

    async def stream(
        self,
        run: Any,
        *,
        seed_records: list[Any] | None = None,
        ctx: Any = None,
        chat: Any = None,
        emit_header: bool = True,
        upgrade_reason: str | None = None,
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

        # 上下文无状态：每轮从 Agent DB 读最近 N 轮，更早的轮次交给
        # 框架自己的上下文压缩处理。窗口与快路共用同一个 builder。
        if chat is None:
            recent_messages, history_info = await self._load_history_context(run, ctx)
        else:
            recent_messages = chat.scope_messages()
            history_info = {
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
                "size": self.settings.llm_context_size,
                "trigger_ratio": 0.7,
                "trigger_tokens": int(self.settings.llm_context_size * 0.7),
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
        agent: Agent | None = None
        bridge = EventBridge(ctx.collector, ctx.budget, getattr(ctx, "tool_registry", None))
        final_answer = ""
        final_verify = VerifyResult(passed=False, issues=["not_started"])
        status = "degraded"
        degraded = True
        revised = False
        answer_source = "agent"
        context_middleware = ContextPruningMiddleware()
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

        # 记忆服务：只在配置了地址时启用，未配置则整条链路与原来一致
        memory_middleware: MemoryServiceMiddleware | None = None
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

        if memory_service_url:
            memory_middleware = MemoryServiceMiddleware(
                base_url=memory_service_url,
                user_id_provider=lambda: getattr(ctx.run, "user_id", None),
                tenant_id_provider=lambda: getattr(ctx.run, "tenant_id", None),
                conversation_id_provider=lambda: getattr(ctx.run, "conversation_id", None),
                turn_provider=lambda: getattr(ctx, "turn", None),
                request_id_provider=lambda: getattr(ctx.run, "request_id", None),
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
            chain = []
            if profile_middleware is not None:
                chain.append(profile_middleware)
            chain.extend([context_middleware, time_budget, probe])
            if memory_middleware is not None:
                chain.append(memory_middleware)
            previous = recent_questions[-1] if recent_questions else ""
            fiscal_rules = (
                _fiscal_rules(run.question, previous)
                if self.settings.raw_passthrough and profile.key != "research" else ""
            )
            if fiscal_rules:
                ctx.annual_year = annual_year(run.question, previous)
            bulletin_rules = ""
            if "国家统计局" in run.question and "统计公报" in run.question and profile.key != "research":
                bulletin_rules = (
                    "\n指定国家统计局年度公报，必须先用网页搜索。查询保留国家统计局、报告年份、统计公报、"
                    "发布日期、表号和所问指标，时间不限。不要只搜标题或日期。以官网原文为准，严禁拿其他版次或累计值替代。"
                    "至少80字，列出发布日期、原文数据、指定单位及适用边界，每项紧跟本轮证据编号。"
                    "用户明确要求合计或相差时，允许列出有引用的同口径原数及加减算式，增速差用百分点。"
                )
            agent = Agent(
                name=profile.agent_name,
                system_prompt=build_agent_system_prompt(ctx) + fiscal_rules + bulletin_rules,
                model=model,
                toolkit=self._toolkit(ctx),
                context_config=self._context_config(),
                react_config=self._react_config(ctx),
                middlewares=chain,
            )
            if recent_messages:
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

                    raw_answer = _final_text(final_msg)
                    evidences = ctx.collector.public_evidences()
                    scope_query = statement_scope_query(run.question) if fiscal_rules else ""
                    checked = fiscal_answer(run.question, previous, evidences) if fiscal_rules else ""
                    supplement = scope_query if not evidences and not ctx.collector.records else ""
                    if fiscal_rules and fiscal_quarter(run.question) and (not checked or checked.startswith("未取到")):
                        supplement = quarter_series_query(run.question)
                    if supplement:
                        await _supplement_financials(ctx, supplement)
                        evidences = ctx.collector.public_evidences()
                        checked = fiscal_answer(run.question, previous, evidences)
                    # 本轮召回命中过长期记忆 → 允许"只靠记忆"的回答通过守卫
                    memory_only_ok = bool(
                        memory_middleware is not None
                        and getattr(memory_middleware, "last_hits", 0) > 0
                    )
                    guard = guard_answer(
                        checked or raw_answer or "",
                        evidences,
                        "; ".join(ctx.collector.error_messages()),
                        verify_numbers=not self.settings.raw_passthrough,
                        memory_only=memory_only_ok,
                        memory_text=getattr(profile_middleware, "last_injected_text", "")
                        if profile_middleware is not None
                        else "",
                    )
                    final_answer = guard.answer
                    final_verify = guard.verify
                    degraded = guard.degraded
                    revised = guard.repaired or bool(checked)

                    incomplete = not answer_is_complete(final_answer)
                    if incomplete:
                        logger.warning(
                            "incomplete agent answer len=%d head=%r tail=%r",
                            len(final_answer),
                            final_answer[:400],
                            final_answer[-400:],
                        )
                    citation_only = citation_only_issues(guard.verify)
                    fiscal_review = fiscal_rules and not checked and (
                        scope_query or "截止日" in run.question or "截至" in final_answer or "截止" in final_answer
                        or ("百万美元" in fiscal_rules and "百万美元" not in final_answer)
                    )
                    if evidences and (
                        fiscal_review
                        or incomplete
                        or (guard.degraded and not citation_only)
                        or (not guard.verify.passed and not citation_only)
                    ):
                        if incomplete or guard.degraded or fiscal_review:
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
                                statement_fields(evidences) if scope_query else evidences,
                                question=run.question,
                                draft="" if fiscal_review else guard.answer,
                                previous_question=previous,
                                extra_rules=fiscal_rules + bulletin_rules,
                            )
                        else:
                            revision_agent = Agent(
                                name=profile.agent_name,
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
                            revision_answer = revision_msg.get_text_content() or ""
                            if scope_query:
                                revision_answer = cite_statement_fields(revision_answer, evidences)
                            revision_guard = guard_answer(
                                revision_answer,
                                evidences,
                                "revision",
                                verify_numbers=not self.settings.raw_passthrough,
                                memory_only=memory_only_ok,
                                memory_text=getattr(profile_middleware, "last_injected_text", "")
                                if profile_middleware is not None
                                else "",
                            )
                            revision_ok = (
                                revision_guard.verify.passed
                                or citation_only_issues(revision_guard.verify)
                            )
                            complete = answer_is_complete(revision_guard.answer)
                            if not (revision_ok and complete):
                                logger.warning(
                                    "revision rejected complete=%s verification_ok=%s chars=%d",
                                    complete, revision_ok, len(revision_guard.answer),
                                )
                            if revision_ok and complete:
                                final_answer = revision_guard.answer
                                final_verify = revision_guard.verify
                                degraded = revision_guard.degraded or not revision_guard.verify.passed
                                revised = True
                            else:
                                final_answer = digest_answer(
                                    evidences,
                                    "修订回答未通过完整性检查" if not complete else "修订回答未通过证据校验",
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
                if self.settings.raw_passthrough:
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
        usage = {**ctx.budget.snapshot(), **bridge.usage()}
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

        async with asyncio.timeout(ctx.budget.timeout_seconds + PERSIST_GRACE_SECONDS):
            run_finalized = await self._persist(
                run,
                ctx,
                answer=final_answer,
                status=status,
                meta=meta,
                evidences=evidences,
                tool_audits=tool_audits,
                llm_audits=llm_audits,
                usage=usage,
            )

        verdict = verify_payload(final_verify, final_answer, evidences)
        verdict["repaired"] = revised
        verdict["degraded"] = degraded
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
                # 诊断字段：让 S01 能判断注入层实际注了什么，
                # 区分召回排序问题（文本里没三条件）与模型取用问题（有却没用）。
                "text": getattr(profile_middleware, "last_injected_text", ""),
                "memory_text": getattr(profile_middleware, "_last_memory_text", ""),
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

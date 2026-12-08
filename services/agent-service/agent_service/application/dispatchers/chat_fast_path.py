"""普通投研聊天的快路执行器。

与 ``AgentScopeRunner`` 的关系：**平行轨道，不互相调用**（升级除外）。
``AgentScopeRunner`` 用 AgentScope 的 Agent + ReAct 循环，每步重灌完整工具目录；
这里是一条直线：

    路由 → （可选）一次工具 → 一次成文 → 校验 → 落库

为什么值得分出来：换成推理模型后单步 11s 起，ReAct 的"步数"直接等于用户等待；
而零取数问题根本不需要工具目录，38k prompt token 全是白付的。实测单点取数从
2–3 次模型调用压到 1 次工具 + 1 次成文。

事件契约与 ``AgentScopeRunner`` 完全一致（meta/plan/thinking/delta/tool_start/
evidence/tool_end/verify/usage/done），所以 worker 落库、SSE 网关、前端都不用改。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import date, datetime, timedelta
from typing import Any, AsyncIterator

import httpx

from agent_service.agents.answer_guard import guard_answer, verify_payload
from agent_service.agents.evidence_collector import args_hash
from agent_service.agents.evidence_text import is_empty, readable
from agent_service.agents.history_window import (
    split_history,
    turns_from_history,
)
from agent_service.agents.planner import FILLABLE_ARGS, ExecutionPlan, make_plan
from agent_service.agents.router import (
    AGENT_LOOP,
    ANSWER_ONLY,
    Route,
    classify,
    contains_numeric_claim,
    primary_entity,
)
from agent_service.agents.run_context import build_run_context, plan_payload
from agent_service.clients.history_client import load_history_turns
from agent_service.core.config import Settings
from agent_service.domain.events import EventBridge
from agent_service.infrastructure.events.persist import persist_turn
from agent_service.infrastructure.llm.client import LlmError, get_llm_client
from agent_service.tools.agentscope_tools import create_tools

logger = logging.getLogger(__name__)

PERSIST_GRACE_SECONDS = 150
THINKING_THROTTLE_SECONDS = 1.2
ANSWER_MAX_CHARS = 1400

def _schema(tool: Any) -> dict[str, Any]:
    value = getattr(getattr(tool, "definition", None), "schema", None)
    return value if isinstance(value, dict) else {}


# 执行层能自己补齐的参数：清单之外的必填项，说明这个工具需要外部输入，不适合直接打。
_FILLABLE_ARGS = FILLABLE_ARGS


def _affinity(tool: Any, query: str) -> int:
    """工具描述与 query 的双字重合度。只用来在同一组里排先后，不做过滤。"""

    desc = str(getattr(getattr(tool, "definition", None), "description", "") or "")
    text = "".join(str(query or "").split())
    if not desc or len(text) < 2:
        return 0
    return sum(1 for i in range(len(text) - 1) if text[i : i + 2] in desc)


def _pick_tool(group: dict[str, Any], query: str = "") -> Any | None:
    """在 server 组里挑一个"一句 query 就能吃"的入口工具。

    先用工具自己的 JSON Schema 过滤掉需要额外必填项（文件路径之类）的；同一组里
    有多个候选时，按描述与 query 的字面重合度取最高，平手按注册顺序。工具改名、
    新增工具都不用改这里。
    """

    candidates = []
    for tool in group.values():
        schema = _schema(tool)
        props = set(schema.get("properties") or {})
        required = set(schema.get("required") or [])
        if "query" not in props or required - _FILLABLE_ARGS:
            continue
        candidates.append(tool)

    if not candidates:
        return next(iter(group.values()), None)
    if len(candidates) == 1:
        return candidates[0]

    order = {name: index for index, name in enumerate(group)}
    return max(
        candidates,
        key=lambda tool: (
            _affinity(tool, query),
            -order.get(tool.definition.name, 0),
        ),
    )

FAST_SYSTEM_PROMPT = """你是投资研究助手的快速应答通道，只回答这一次提问。

硬规则：
- 不得编造任何具体数字。没有工具数据支撑时，不要给出带单位的数值（价格、市值、比例、营收、增速、市盈率）。
- 问题确实需要具体数字才能回答时，用一句话说明"这需要查最新数据"，再给判断框架，不要猜。
- 术语先一句话说清是什么，再说怎么用；举例不要带具体标的的真实数据。
- 不要复述问题，不要客套开场，不要写"作为AI"。

格式：Markdown，可用 ## 小标题、- 要点、关键结论加粗；禁止表格、代码块、图片和 []() 超链接。
篇幅控制在 500 字以内。"""

EVIDENCE_SYSTEM_PROMPT = """你是投资研究助手的快速应答通道，本轮已有工具取回的数据。

硬规则：
- 只使用 <tool_observation> 里的内容，不得引入外部数字、事件或结论。
- 每个数字后紧跟该条 observation 的编号，形如 [E1-1]，原样照抄，不要自己拼。
- observation 里没有的，直接写"未取到"，不要补。
- 数据口径、时间点写清楚（例如"截至 2026-12-08 收盘"）。

格式：Markdown，可用 ## 小标题、- 要点、关键结论加粗；禁止表格、代码块、图片和 []() 超链接。
篇幅控制在 500 字以内。"""


EMPTY_RESULT_PATTERNS = (
    "查询结果为空",
    "查询无结果",
    "未查询到",
    "没有查询到",
    "暂无数据",
    "无相关数据",
    "未找到相关",
    "no data found",
    "result is empty",
)


def _looks_empty(evidence: dict[str, Any]) -> bool:
    """工具返回 200 但正文里没有一条记录时，这条证据等同于空。

    只看 ``empty_result`` 标记不够——不少 MCP 接口用正常返回体表达"没有结果"，
    而且 iFinD 这类接口外面还套一层 ``{"code":1,"data":"<转义 JSON>"}``，长度远超
    任何字数阈值。所以先解包看结构，再退回关键词判断。
    """

    text = str(evidence.get("raw_text") or evidence.get("raw_excerpt") or "")
    if is_empty(text):
        return True
    if len(text) > 400:
        return False
    low = text.lower()
    return any(pattern in low for pattern in EMPTY_RESULT_PATTERNS)


class ChatFastPathRunner:
    """一条 run 的直线执行器。"""

    def __init__(self, settings: Settings | None = None) -> None:
        from agent_service.core.config import get_settings

        self.settings = settings or get_settings()
        # 流式过程中累积的正文；一次 run 一个实例，不能做成类属性。
        self._streamed_text = ""

    # ------------------------------------------------------------------ 主流程
    async def stream(self, run: Any) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        from agent_service.agents.agentscope_runtime import AgentScopeRunner

        started = time.monotonic()
        ctx = build_run_context(run, self.settings)

        route: Route | None = None
        plan: ExecutionPlan | None = None
        allowed = list(getattr(ctx, "allowed_tools", []) or [])
        planner_enabled = bool(getattr(self.settings, "fast_path_planner_enabled", False))
        # 读历史和规划之间没有依赖，串行就是白等——两者都是 I/O，
        # 规划 13–16s、历史 1–3s，并行能省掉后者。
        if planner_enabled:
            recent_turns, plan = await asyncio.gather(
                self._recent_turns(run),
                self._make_plan(ctx, run),
            )
            if plan is not None:
                route = plan.to_route(allowed)
        else:
            recent_turns = await self._recent_turns(run)
        if route is None:
            route = classify(
                str(getattr(run, "question", "") or ""),
                allowed_tools=allowed,
            )
        meta: dict[str, Any] = {
            "engine": "fast_path",
            "conversation_id": str(run.conversation_id),
            "message_id": str(run.message_id),
            "request_id": str(run.request_id),
            "timeout_seconds": ctx.budget.timeout_seconds,
            "turn": ctx.turn,
            "stream_mode": self.settings.answer_stream_mode,
            "route": {"kind": route.kind, "reason": route.reason},
            "planner": plan.payload() if plan is not None else None,
        }
        yield ("meta", dict(meta))
        yield ("plan", self._plan_payload(ctx, route, plan))

        # 路由判为多步：直接交给原来的 loop，事件原样透传。
        if route.kind == AGENT_LOOP:
            async for item in AgentScopeRunner().stream(run):
                yield item
            return

        bridge = EventBridge(
            ctx.collector, ctx.budget, getattr(ctx, "tool_registry", None)
        )
        llm_audits: list[dict[str, Any]] = []
        answer = ""
        evidences: list[dict[str, Any]] = []
        records: list[Any] = []
        knowledge_only = route.kind == ANSWER_ONLY
        answer_source = "fast_answer" if knowledge_only else "fast_evidence"
        upgraded = False
        numeric_residual = False

        try:
            if route.kind == ANSWER_ONLY:
                async for item in self._stream_answer(
                    bridge,
                    self._answer_messages(run, recent_turns),
                    llm_audits,
                    max_tokens=int(
                        getattr(self.settings, "fast_path_answer_max_tokens", 2048)
                        or 2048
                    ),
                ):
                    yield item
                answer = self._streamed_text

                # 直答里出现带单位的数值断言 → 原地重写一次，而不是升级。
                # 概念题升级到 loop 并不会给出更可信的答案，只多花二十秒；
                # 真正要做的是把"举例数字"改成定性表述。
                if contains_numeric_claim(answer):
                    logger.info(
                        "fast_answer numeric claim, rewriting run=%s",
                        getattr(run, "run_id", None),
                    )
                    yield ("delta_reset", {"reason": "numeric_claim"})
                    async for item in self._stream_answer(
                        bridge,
                        self._rewrite_messages(run, answer),
                        llm_audits,
                        max_tokens=int(
                            getattr(self.settings, "fast_path_answer_max_tokens", 2048)
                            or 2048
                        ),
                    ):
                        yield item
                    answer = self._streamed_text
                    if contains_numeric_claim(answer):
                        numeric_residual = True
            else:
                if plan is not None and plan.calls:
                    records = await self._execute_plan(ctx, plan)
                    for record in records:
                        for event_name, data in bridge.record_events(record):
                            yield event_name, data
                else:
                    tool, record = await self._call_tool(ctx, route)
                    if record is not None:
                        records = [record]
                        for event_name, data in bridge.record_events(record):
                            yield event_name, data

                evidences = ctx.collector.public_evidences(records) if records else []
                if not records or not evidences:
                    upgraded = True
                    if not evidences:
                        logger.info(
                            "fast_path no evidence, escalating run=%s",
                            getattr(run, "run_id", None),
                        )
                else:
                    async for item in self._stream_answer(
                        bridge,
                        self._evidence_messages(run, recent_turns, evidences),
                        llm_audits,
                    ):
                        yield item
                    answer = self._streamed_text
                    knowledge_only = False

            if upgraded:
                meta["upgraded"] = True
                meta["route"]["kind"] = f"{route.kind}->agent_loop"
                yield ("meta", dict(meta))
                async for item in AgentScopeRunner().stream(
                    run, seed_records=list(ctx.collector.records)
                ):
                    yield item
                return

            evidences = ctx.collector.public_evidences(records) if records else []
            guard = guard_answer(
                answer,
                evidences,
                "; ".join(ctx.collector.error_messages()),
                verify_numbers=not self.settings.raw_passthrough,
                knowledge_only=knowledge_only,
            )
            final_answer = guard.answer
            degraded = guard.degraded or numeric_residual
            status = "done" if guard.verify.passed and not degraded else "degraded"
            if numeric_residual:
                answer_source = "knowledge_with_numbers"
            elif degraded:
                answer_source = "degraded"

            usage = self._usage(ctx, llm_audits, started)
            meta.update(
                {
                    "plan": self._plan_payload(ctx, route),
                    "verify": verify_payload(guard.verify, final_answer, evidences),
                    "errors": ctx.collector.error_messages()[:20],
                    "budget": usage,
                    "evidence_count": len(evidences),
                    "tool_runs": len(ctx.collector.audits()),
                    "llm_runs": len(llm_audits),
                    "repaired": guard.repaired,
                    "degraded": degraded,
                    "answer_source": answer_source,
                    "elapsed_ms": int((time.monotonic() - started) * 1000),
                }
            )
            run_finalized = await self._persist(run, ctx, final_answer, status, meta,
                                                evidences, llm_audits, usage)

            verdict = verify_payload(guard.verify, final_answer, evidences)
            verdict["repaired"] = guard.repaired
            verdict["degraded"] = degraded
            yield ("verify", verdict)
            yield ("usage", usage)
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
        except (TimeoutError, asyncio.TimeoutError):
            logger.warning("fast path timed out run=%s", getattr(run, "run_id", None))
            for item in self._timeout_tail(ctx, started, run):
                yield item
        except LlmError as exc:
            # 模型空正文（EMPTY_CONTENT）或上游报错会从这里冒出来。之前没人接，
            # 结果是整条 run 没有终态事件，前端等到连接断开只看到一片空白。
            logger.warning(
                "fast path llm failed run=%s code=%s",
                getattr(run, "run_id", None),
                getattr(exc, "code", ""),
            )
            for item in self._timeout_tail(
                ctx,
                started,
                run,
                reason="本次成文模型未返回内容",
                fallback="模型这一轮没有返回内容（可能是限流或上游异常），请稍后重试。",
            ):
                yield item

    # ------------------------------------------------------------------ 取数
    async def _make_plan(self, ctx: Any, run: Any) -> ExecutionPlan | None:
        """让模型决定这轮查哪几类数据。失败返回 None，调用方退回规则路由。"""

        tools = create_tools(ctx)
        if not tools:
            return None
        plan = await make_plan(
            str(getattr(run, "question", "") or ""),
            tools,
            self.settings,
            skill_paths=getattr(ctx, "skill_paths", None),
        )
        if plan is not None:
            logger.info(
                "plan run=%s calls=%s need_text=%s reason=%s",
                getattr(run, "run_id", None),
                [(call.skill, call.server, call.query) for call in plan.calls],
                plan.need_text,
                plan.reason,
            )
        return plan

    async def _execute_plan(self, ctx: Any, plan: ExecutionPlan) -> list[Any]:
        """按清单并发取数，返回本轮新增且真正有证据的记录。

        模型给的是 ``definition.server`` 的真实取值（``ifind-stock``、``web-search``
        这类），这里按注册名精确分组；具体打哪个工具、参数怎么填，全看工具自己的
        JSON Schema，不维护任何工具名映射表。

        并发不是必需，但只要清单里有 2 类以上数据，串行就是纯浪费——它们
        之间没有依赖。单个失败不影响其他，也不触发整体升级。
        """

        tools = create_tools(ctx)
        if not tools:
            return []

        by_server: dict[str, dict[str, Any]] = {}
        for item in tools:
            key = str(getattr(item.definition, "server", "") or "")
            by_server.setdefault(key, {})[item.definition.name] = item

        jobs: list[tuple[Any, dict[str, Any]]] = []
        for call in plan.calls:
            group = by_server.get(call.server) or {}
            if not group:
                logger.info("plan server unavailable: %s", call.server)
                continue
            tool = _pick_tool(group, call.query)
            if tool is None:
                continue
            args = self._args_for(tool, call.query)
            if args is None:
                logger.info(
                    "plan cannot fill args server=%s tool=%s",
                    call.server,
                    tool.definition.name,
                )
                continue
            jobs.append((tool, args))

        limit = int(getattr(self.settings, "fast_path_plan_workers", 3) or 3)
        jobs = jobs[: max(1, limit)]
        if not jobs:
            return []

        before = len(ctx.collector.records)
        await asyncio.gather(
            *(self._safe_call(tool, args) for tool, args in jobs),
            return_exceptions=True,
        )
        await self._retry_bare_query(ctx, jobs)
        # 一次工具调用会切出多条证据记录（同 split_group），事件只发一次，
        # 这里按组去重，只把每组第一条交给上层。
        fresh = ctx.collector.records[before:]
        picked: list[Any] = []
        seen: set[str] = set()
        for record in fresh:
            if getattr(record, "evidence", None) is None or _looks_empty(record.evidence):
                continue
            group = getattr(record, "split_group", "") or ""
            if group:
                if group in seen:
                    continue
                seen.add(group)
            picked.append(record)
        return picked

    @staticmethod
    def _args_for(tool: Any, query: str) -> dict[str, Any] | None:
        """按工具自己的 schema 造参数；补不齐必填项就返回 None（跳过这个工具）。

        日期区间、条数这类由执行层补：新闻/公告要 ``time_start``/``time_end``，
        网页搜索要 ``count``/``freshness``。字段名从 schema 读，所以接新 server
        时不用改代码。
        """

        schema = _schema(tool)
        props = set(schema.get("properties") or {})
        required = set(schema.get("required") or [])
        if "query" not in props:
            return None

        today = date.today()
        args: dict[str, Any] = {"query": query}
        if "time_start" in props:
            args["time_start"] = (today - timedelta(days=30)).isoformat()
        if "time_end" in props:
            args["time_end"] = today.isoformat()
        if "size" in props:
            args["size"] = 10
        if "count" in props:
            args["count"] = 6
        if "freshness" in props:
            args["freshness"] = "oneMonth"

        if required - set(args) or required - _FILLABLE_ARGS:
            return None
        return {key: value for key, value in args.items() if key in props}

    async def _retry_bare_query(
        self, ctx: Any, jobs: list[tuple[Any, dict[str, Any]]]
    ) -> None:
        """检索 0 条时用主体词补一枪。

        检索侧是精确匹配：模型把近义词堆进 query（实测「艾艾精工 并购」0 条），
        而单纯的主体名能命中一堆真实新闻。只对已经确认 0 条的工具重试，
        常态不增加调用成本。
        """

        for tool, args in jobs:
            query = str(args.get("query") or "").strip()
            parts = query.split()
            if len(parts) < 2:
                continue
            name = str(getattr(tool.definition, "name", ""))
            digest = args_hash(args)
            matches = [
                record
                for record in ctx.collector.records
                if record.args_hash == digest
                and (record.tool == name or str(record.tool).endswith(name))
            ]
            if not matches or not all(
                _looks_empty(getattr(record, "evidence", None) or {})
                for record in matches
            ):
                continue
            bare = parts[0]
            logger.info(
                "plan empty recall, retry entity only: %s %r -> %r",
                name,
                query,
                bare,
            )
            await self._safe_call(tool, {**args, "query": bare})

    @staticmethod
    async def _safe_call(tool: Any, args: dict[str, Any]) -> None:
        try:
            await tool.call(**args)
        except Exception:  # noqa: BLE001 - 单个工具失败不影响其他并发调用
            logger.warning(
                "plan tool failed: %s",
                getattr(getattr(tool, "definition", None), "name", "?"),
                exc_info=True,
            )

    async def _call_tool(self, ctx: Any, route: Route) -> tuple[Any, Any]:
        """按路由提示遍历候选工具，返回第一个真正取到证据的 (tool, record)。

        只认第一个命中会太脆：hint 是子串匹配，可能先命中"高频行情"这种需要
        分钟级参数的工具；也可能工具接受名称但库里有名称查不到。所以逐个试，
        参数填不出来或返回空就换下一个，全失败才让上层升级。
        """

        tools = {tool.definition.name: tool for tool in create_tools(ctx)}
        if not tools:
            return None, None
        candidates = [name for name in route.hints if name in tools]
        if not candidates:
            candidates = self._match_by_fragment(tools, route)
        if not candidates:
            return None, None

        for name in candidates[: int(getattr(self.settings, "fast_path_max_tools", 5) or 5)]:
            tool = tools[name]
            args = self._build_args(
                str(getattr(ctx.run, "question", "") or ""), tool.definition
            )
            if args is None:
                logger.info("fast_path cannot build args for %s, trying next", name)
                continue
            try:
                await tool.call(**args)
            except Exception:  # noqa: BLE001 - 单个工具失败不影响换下一个
                logger.warning("fast_path tool failed: %s", name, exc_info=True)
                continue
            record = next(
                (
                    item
                    for item in reversed(ctx.collector.records)
                    if item.tool in {tool.definition.name, tool.definition.agent_name}
                    and item.evidence is not None
                    and not item.evidence.get("empty_result")
                    and not _looks_empty(item.evidence)
                ),
                None,
            )
            if record is not None:
                return tool, record
            logger.info("fast_path tool %s returned no evidence, trying next", name)
        return None, None

    @staticmethod
    def _match_by_fragment(tools: dict[str, Any], route: Route) -> list[str]:
        """路由没给出候选时，按指标 key 在工具名里粗匹配一次。"""

        if not route.metrics:
            return []
        from agent_service.agents.tool_hint import METRICS

        fragments: list[str] = []
        for spec in METRICS:
            if spec.key in route.metrics:
                fragments.extend(spec.tool_hints)
        matched = [
            name
            for name in tools
            if any(fragment in name.lower() for fragment in fragments)
        ]
        return matched

    @staticmethod
    def _build_args(question: str, definition: Any) -> dict[str, Any] | None:
        """按 schema 的 required 字段尽力构造参数；构造不出就返回 None（交由升级）。"""

        schema = getattr(definition, "schema", None) or {}
        props = schema.get("properties") or {}
        required = [str(item) for item in (schema.get("required") or [])]
        entity = primary_entity(question)

        def fill(key: str) -> Any:
            low = key.lower()
            if any(token in low for token in ("code", "symbol", "ticker", "secu", "wind")):
                return entity
            if "name" in low:
                return entity
            if any(token in low for token in ("query", "keyword", "search", "question", "text", "q")):
                return question
            if any(token in low for token in ("date", "day", "trade", "period", "start", "end")):
                return datetime.now().strftime("%Y-%m-%d")
            if any(token in low for token in ("limit", "top", "count", "size", "page")):
                return None
            return None

        args: dict[str, Any] = {}
        for key in required:
            value = fill(key)
            if value is None or value == "":
                # required 里有填不了或没有值的字段：宁可升级，不要瞎传。
                return None
            args[key] = value

        if not args:
            # required 为空：只补一个最可能被需要的查询字段。
            for key in props:
                low = key.lower()
                if any(token in low for token in ("query", "keyword", "q", "search")):
                    return {key: question}
            if entity:
                for key in props:
                    if any(token in key.lower() for token in ("code", "symbol")):
                        return {key: entity}
            return {}
        return args

    # ------------------------------------------------------------------ 模型
    async def _stream_answer(
        self,
        bridge: EventBridge,
        messages: list[dict[str, str]],
        llm_audits: list[dict[str, Any]],
        *,
        max_tokens: int | None = None,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """流式调一次模型，把 reasoning 变 thinking、content 变 delta。"""

        started = time.monotonic()
        thinking_chars = 0
        emitted_at = 0.0
        text_parts: list[str] = []
        usage: dict[str, int] = {}
        self._streamed_text = ""

        try:
            async for kind, payload in self._stream_chat(messages, max_tokens=max_tokens):
                if kind == "thinking":
                    thinking_chars += len(payload)
                    now = time.monotonic()
                    if now - emitted_at >= THINKING_THROTTLE_SECONDS:
                        emitted_at = now
                        yield ("thinking", {"active": True, "chars": thinking_chars})
                elif kind == "delta":
                    if thinking_chars and emitted_at:
                        emitted_at = 0.0
                        yield ("thinking", {"active": False, "chars": thinking_chars})
                    text_parts.append(payload)
                    yield ("delta", {"text": payload})
                elif kind == "usage":
                    usage = payload
        except Exception:  # noqa: BLE001 - 流式失败退回非流式，保证有正文
            logger.exception("fast_path streaming failed, falling back to complete()")
            result = await asyncio.to_thread(
                get_llm_client().complete,
                messages,
                purpose="fast_path",
                max_tokens=max_tokens,
            )
            text_parts = [result.content]
            usage = {
                "prompt_tokens": int(getattr(result, "prompt_tokens", 0) or 0),
                "completion_tokens": int(getattr(result, "completion_tokens", 0) or 0),
            }
            if thinking_chars:
                yield ("thinking", {"active": False, "chars": thinking_chars})
            yield ("delta", {"text": result.content})

        text = "".join(text_parts)
        self._streamed_text = text
        llm_audits.append(
            {
                "purpose": "fast_path",
                "model": self.settings.llm_model,
                "prompt_tokens": int(usage.get("prompt_tokens", 0) or 0),
                "completion_tokens": int(usage.get("completion_tokens", 0) or 0),
                "latency_ms": int((time.monotonic() - started) * 1000),
                "text_chars": len(text),
                "thinking_chars": thinking_chars,
            }
        )
        if not text.strip():
            raise LlmError("EMPTY_CONTENT", "快路模型未返回正文")

    async def _stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
    ) -> AsyncIterator[tuple[str, Any]]:
        url = f"{self.settings.llm_base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": self.settings.llm_model,
            "messages": messages,
            "stream": True,
            "temperature": self.settings.llm_temperature,
            "max_tokens": int(max_tokens or self.settings.llm_max_tokens),
        }
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        timeout = httpx.Timeout(
            connect=15.0,
            read=float(self.settings.llm_timeout_seconds),
            write=30.0,
            pool=15.0,
        )
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", "ignore")[:500]
                    raise LlmError(
                        f"HTTP_{resp.status_code}", f"模型返回 {resp.status_code}: {body}"
                    )
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if not chunk or chunk == "[DONE]":
                        continue
                    try:
                        obj = json.loads(chunk)
                    except json.JSONDecodeError:
                        continue
                    usage = obj.get("usage")
                    if isinstance(usage, dict):
                        yield "usage", {
                            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                            "completion_tokens": int(usage.get("completion_tokens") or 0),
                        }
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    reasoning = delta.get("reasoning_content") or ""
                    if reasoning:
                        yield "thinking", reasoning
                    content = delta.get("content")
                    if isinstance(content, list):
                        content = "".join(
                            str(item.get("text") or "")
                            for item in content
                            if isinstance(item, dict)
                        )
                    if content:
                        yield "delta", str(content)

    # ------------------------------------------------------------------ prompt
    def _answer_messages(
        self, run: Any, recent_turns: list[dict[str, Any]]
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": FAST_SYSTEM_PROMPT}
        ]
        for item in recent_turns[-2:]:
            question = str(item.get("question") or "").strip()
            answer = str(item.get("answer") or "").strip()
            if question:
                messages.append({"role": "user", "content": question[:600]})
            if answer:
                messages.append({"role": "assistant", "content": answer[:600]})
        messages.append(
            {"role": "user", "content": str(getattr(run, "question", "") or "")}
        )
        return messages

    def _rewrite_messages(self, run: Any, draft: str) -> list[dict[str, str]]:
        """让模型把草稿里的具体数字改成定性表述，不新增内容。"""

        return [
            {
                "role": "system",
                "content": (
                    "你是编辑。任务是把给定草稿里所有具体数值断言改成定性表述，"
                    "不改结论、不新增内容。"
                    "删掉所有带单位的数字（价格、比例、倍数、金额、增速），"
                    "以及为举例而编的假想数字；需要举例时改写为不带数字的描述。"
                    "保留原本的 Markdown 结构。只输出改好的正文，不要解释。"
                ),
            },
            {
                "role": "user",
                "content": f"原问题：{str(getattr(run, 'question', '') or '')}\n\n草稿：\n{draft[:6000]}",
            },
        ]

    def _evidence_messages(
        self,
        run: Any,
        recent_turns: list[dict[str, Any]],
        evidences: list[dict[str, Any]],
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": EVIDENCE_SYSTEM_PROMPT}
        ]
        if recent_turns:
            last = recent_turns[-1]
            if last.get("question"):
                messages.append(
                    {"role": "user", "content": str(last["question"])[:400]}
                )
            if last.get("answer"):
                messages.append(
                    {"role": "assistant", "content": str(last["answer"])[:400]}
                )
        blocks: list[str] = []
        for item in evidences[:8]:
            body = str(item.get("raw") or item.get("raw_excerpt") or "").strip()
            if not body:
                continue
            blocks.append(
                f'<tool_observation tool="{item.get("tool")}" '
                f'call="{item.get("id")}">\n{readable(body)[:8000]}\n</tool_observation>'
            )
        body = "\n\n".join(blocks)[:24000]
        messages.append(
            {
                "role": "user",
                "content": (
                    f"用户问题：{str(getattr(run, 'question', '') or '')}\n\n"
                    f"{body}\n\n"
                    "请基于以上 observation 回答用户问题。"
                ),
            }
        )
        return messages

    # ------------------------------------------------------------------ 杂项
    async def _recent_turns(self, run: Any) -> list[dict[str, Any]]:
        info_turns: list[Any] = []
        try:
            result = await asyncio.to_thread(
                load_history_turns,
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                run.request_id,
                settings=self.settings,
            )
            info_turns = list(getattr(result, "turns", result) or [])
        except Exception:  # noqa: BLE001 - 历史读不到不影响本轮
            logger.warning("fast_path history load failed", exc_info=True)
        if not info_turns and getattr(run, "history", None):
            info_turns = turns_from_history(run.history)
        _, recent = split_history(
            info_turns, max(1, int(self.settings.history_turns))
        )
        return recent

    def _plan_payload(
        self, ctx: Any, route: Route, plan: ExecutionPlan | None = None
    ) -> dict[str, Any]:
        payload = plan_payload(ctx)
        payload.update(
            {
                "engine": "fast_path",
                "route": route.kind,
                "route_reason": route.reason,
                "metrics": list(route.metrics),
                "hints": list(route.hints),
                "allowed": list(route.hints) or list(ctx.allowed_tools)[:5],
            }
        )
        payload["planner"] = plan.payload() if plan is not None else None
        return payload

    def _usage(
        self, ctx: Any, llm_audits: list[dict[str, Any]], started: float
    ) -> dict[str, Any]:
        prompt = sum(int(item.get("prompt_tokens") or 0) for item in llm_audits)
        completion = sum(int(item.get("completion_tokens") or 0) for item in llm_audits)
        return {
            **ctx.budget.snapshot(),
            "llm_calls": len(llm_audits),
            "tool_calls": len(ctx.collector.audits()),
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }

    async def _persist(
        self,
        run: Any,
        ctx: Any,
        answer: str,
        status: str,
        meta: dict[str, Any],
        evidences: list[dict[str, Any]],
        llm_audits: list[dict[str, Any]],
        usage: dict[str, Any],
    ) -> bool:
        async def write() -> bool:
            return await asyncio.to_thread(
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
                tool_audits=ctx.collector.audits(),
                llm_audits=llm_audits,
                usage=usage,
                elapsed_ms=int(ctx.budget.elapsed_ms()),
                run_id=run.run_id,
                worker_id=getattr(run, "worker_id", None),
                attempt=getattr(run, "attempt", None),
            )

        task = asyncio.create_task(write())
        try:
            async with asyncio.timeout(ctx.budget.timeout_seconds + PERSIST_GRACE_SECONDS):
                return await task
        except (TimeoutError, asyncio.TimeoutError):
            task.cancel()
            logger.warning("fast_path persist timed out run=%s", getattr(run, "run_id", None))
            return False

    def _timeout_tail(
        self,
        ctx: Any,
        started: float,
        run: Any,
        *,
        reason: str = "本次回答超时未完成",
        fallback: str = "这次没能在时限内给出回答。可以拆成更具体的一问，或切换到研究模式。",
    ) -> list[tuple[str, dict[str, Any]]]:
        """超时或模型异常也必须有终态事件，否则 run 会一直挂在 running 上等租约回收。

        有证据时退回证据摘录，而不是给一句"没答上来"——用户至少能看到取到的数据。
        """

        evidences = ctx.collector.public_evidences()
        from agent_service.agents.context import degraded_answer

        answer = degraded_answer(evidences, reason) if evidences else fallback
        status = "degraded"
        return [
            ("delta_reset", {"reason": status}),
            ("delta", {"text": answer}),
            (
                "done",
                {
                    "status": status,
                    "message_id": str(run.message_id),
                    "conversation_id": str(run.conversation_id),
                    "request_id": str(run.request_id),
                    "elapsed_ms": int((time.monotonic() - started) * 1000),
                    "run_finalized": False,
                    "answer": answer,
                },
            ),
        ]

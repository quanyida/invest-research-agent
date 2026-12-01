from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import ToolBase, ToolChunk

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import args_hash
from agent_service.agents.run_context import RunContext
from agent_service.tools.definitions import ToolDefinition, definition_from_spec
from agent_service.tools.ifind_gateway import ToolOutcome
from agent_service.tools.runtime import ToolResult, ToolRuntime
from packages.tool_meta.registry import ToolSpec
from agent_service.tools.rewrite import validate_args

Executor = Callable[[dict[str, Any]], ToolOutcome]

_RUNTIME = ToolRuntime()

def display_name(internal: str) -> str:
    return internal.replace(".", "_")

def pretty_name(name: str) -> str:
    if name.startswith("ifind_"):
        return "ifind." + name[len("ifind_") :]
    if name.startswith("web_"):
        return "web." + name[len("web_") :]
    return name

def runtime_for(ctx: Any) -> ToolRuntime:
    runtime = getattr(ctx, "runtime", None)
    return runtime if isinstance(runtime, ToolRuntime) else _RUNTIME

def _default_timeout(ctx: Any) -> float:
    settings = getattr(ctx, "settings", None)
    return float(getattr(settings, "tool_timeout_seconds", 30.0) or 30.0)

class AuditedTool(ToolBase):
    """One tenant-scoped tool exposed to AgentScope with shared auditing.

    Web search is marked concurrency-safe so that several distinct queries
    emitted in one model reply run at the same time. iFinD tools stay
    sequential; the collector and budget are only mutated between awaits.
    Every call goes through :class:`ToolRuntime` for permission checks,
    JSON Schema validation, timeout control and uniform error handling.
    """

    is_read_only = True
    is_concurrency_safe = False

    def __init__(self, spec: ToolSpec, ctx: RunContext, executor: Executor) -> None:
        self.spec = spec
        self.ctx = ctx
        self.executor = executor
        self.definition: ToolDefinition = definition_from_spec(
            spec, default_timeout=_default_timeout(ctx)
        )
        self.name = self.definition.agent_name
        self.is_concurrency_safe = spec.provider == "web"
        if spec.provider == "ifind":
            suffix = " 直接查询 iFinD 结构化数据；参数必须符合 schema，不要编造参数。"
        elif spec.provider == "web":
            suffix = " 返回公开网页搜索结果；正文只引用来源编号，媒体名、日期、链接由系统在来源区展示。"
        else:
            suffix = ""
        self.description = spec.description + suffix
        self.input_schema = self.definition.schema

    async def check_permissions(self, tool_input: dict, context: Any) -> PermissionDecision:
        if self.spec.name not in self.ctx.allowed_tools:
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=f"tool {self.spec.name} is not available in this turn",
            )
        try:
            runtime_for(self.ctx).authorize(self.definition, self.ctx)
        except Exception as exc:  # noqa: BLE001 - 统一转成 DENY
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=str(exc)[:300],
            )
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="tenant-scoped read-only tool",
        )

    async def call(self, **kwargs: Any) -> ToolChunk:
        args = {key: value for key, value in kwargs.items() if not key.startswith("_")}
        if self.spec.provider == "ifind":
            try:
                validate_args(self.spec.name, args)
            except Exception as exc:
                record = self.ctx.collector.add_error(
                    self.spec.name,
                    args,
                    "BAD_REQUEST",
                    str(exc),
                )
                return ToolChunk(
                    content=[TextBlock(text=record.observation)],
                    state=ToolResultState.ERROR,
                )

        key = args_hash(args)
        existing = self.ctx.collector.lookup(self.spec.name, key)
        if existing is not None:
            return ToolChunk(
                content=[
                    TextBlock(
                        text=existing.observation
                        + "\n(同一参数已调用过，复用上一条 observation；未重复扣预算。)"
                    )
                ]
            )

        try:
            self.ctx.budget.take_tool()
        except BudgetExceeded:
            record = self.ctx.collector.add_error(
                self.spec.name,
                args,
                "TASK_TIMEOUT",
                "本轮执行时间已用尽；只能基于已有 observation 成文，或写“未取到”。",
            )
            return ToolChunk(
                content=[TextBlock(text=record.observation)],
                state=ToolResultState.ERROR,
            )

        result = await runtime_for(self.ctx).execute(
            self.definition, args, self.ctx, self.executor
        )
        return self._to_chunk(args, result)

    def _to_chunk(self, args: dict[str, Any], result: ToolResult) -> ToolChunk:
        if result.outcome is not None:
            record = self.ctx.collector.add_outcome(self.spec.name, args, result.outcome)
            record.channel = self.definition.channel or record.channel
            state = (
                ToolResultState.SUCCESS
                if result.outcome.status == "ok"
                else ToolResultState.ERROR
            )
            return ToolChunk(content=[TextBlock(text=record.observation)], state=state)

        if result.success:
            outcome = _outcome_from_payload(result)
            record = self.ctx.collector.add_outcome(self.spec.name, args, outcome)
            record.channel = self.definition.channel or record.channel
            return ToolChunk(
                content=[TextBlock(text=record.observation)],
                state=ToolResultState.SUCCESS,
            )

        record = self.ctx.collector.add_error(
            self.spec.name,
            args,
            result.error_code or "TOOL_ERROR",
            result.error or "tool execution failed",
            latency_ms=int((result.metadata or {}).get("latency_ms", 0) or 0),
        )
        record.channel = self.definition.channel or record.channel
        return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)

def _outcome_from_payload(result: ToolResult) -> ToolOutcome:
    data = result.data
    raw_text = (
        data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str)
    )
    return ToolOutcome(
        status="ok",
        evidence={
            "raw_text": raw_text,
            "raw_excerpt": raw_text[:2000],
            "query_text": str((result.metadata or {}).get("query_text", "") or ""),
            "facts": [],
        },
        error_code=None,
        latency_ms=int((result.metadata or {}).get("latency_ms", 0) or 0),
        cached=bool((result.metadata or {}).get("cached", False)),
        query_text=str((result.metadata or {}).get("query_text", "") or ""),
        upstream_calls=list((result.metadata or {}).get("upstream_calls", []) or []),
    )

def create_tools(ctx: RunContext) -> list[AuditedTool]:
    from packages.tool_meta.registry import get_tool
    from agent_service.tools.web_search import get_web_search

    tools: list[AuditedTool] = []
    web_client = None
    for name in ctx.allowed_tools:
        try:
            spec = get_tool(name)
        except KeyError:
            continue

        if spec.provider == "web":
            if web_client is None:
                web_client = get_web_search()
            executor: Executor = _web_executor(web_client, spec.name, ctx)
        else:
            executor = _ifind_executor(ctx, spec.name)
        tools.append(AuditedTool(spec, ctx, executor))
    return tools

def _ifind_executor(ctx: RunContext, tool_name: str) -> Executor:
    def run(args: dict[str, Any]) -> ToolOutcome:
        return ctx.gateway.call(
            tool_name,
            args,
            ctx.run.tenant_id,
            ctx.run.user_id,
        )

    return run

def _web_executor(client: Any, tool_name: str, ctx: RunContext) -> Executor:
    def run(args: dict[str, Any]) -> ToolOutcome:
        return client.call(
            tool_name,
            args,
            ctx.run.tenant_id,
            ctx.run.user_id,
        )

    return run
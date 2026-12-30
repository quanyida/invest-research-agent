"""Expose a bounded set of verified native FunctionTools per Run."""
import asyncio
from functools import partial
import json
import logging
import os
from time import perf_counter

from agentscope.middleware import MiddlewareBase
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolChunk, ToolGroup

from .official import discover, official_registry


log = logging.getLogger(__name__)
FALLBACK_GROUP = "investment_data_fallback"
_PLATFORM_PREFIX = "mcp__investment_data__"
_PLATFORM_QUERY = _PLATFORM_PREFIX + "get_data"
_COMPAT = {_PLATFORM_QUERY, _PLATFORM_PREFIX + "search_interfaces", _PLATFORM_PREFIX + "describe_interface"}
_DISCOVER = "discover_financial_tools"


def _limit(name, default, minimum, maximum):
    try:
        n = int(os.getenv(name, str(default)))
    except ValueError:
        n = default
    return max(minimum, min(maximum, n))


async def _query(native_query, interface, /, **params):
    # Native MCP transport with the existing end-to-end governance on the
    # independent tool. No AKShare endpoint is ever called by Agent Service.
    return await native_query.call(name=interface, params=params, max_rows=40)


class RunFinancialTools:
    def __init__(self, ctx, query, governance, definitions, lookup):
        self.ctx = ctx
        self.query = query
        self.governance = governance
        self.definitions = definitions
        self.lookup = lookup
        self.active = {}
        self.events = []
        self.lock = asyncio.Lock()
        self.total_limit = _limit("INVESTMENT_DATA_TOOL_MAX_ACTIVE", 14, 1, 32)
        self.initial_limit = _limit("INVESTMENT_DATA_TOOL_INITIAL_LIMIT", 6, 1, self.total_limit)
        self.extension_limit = _limit("INVESTMENT_DATA_TOOL_EXTENSION_LIMIT", 4, 1, self.total_limit)

    async def activate(self, query, initial=False):
        async with self.lock:
            started = perf_counter()
            cap = min(self.total_limit - len(self.active), self.initial_limit if initial else self.extension_limit)
            # Only record safe known interface identifiers, never free-text search terms.
            stats = {"duplicate_count": 0}
            prior_calls = sum(
                row.is_primary and (row.tool in self.active or row.tool == _PLATFORM_QUERY)
                for row in self.ctx.collector.records
            )
            event = {"phase": "initial" if initial else "extension",
                     "active_before": list(self.active),
                     "prior_financial_calls": prior_calls,
                     "query_length": len(query),
                     "known_interface_terms": [name for name in self.definitions
                                               if name in query][:8],
                     "trigger_context": ("initial" if initial else
                                         "after_financial_call" if prior_calls else
                                         "before_financial_call")}
            def record(status, found=0, added=()):
                self.events.append({**event, **stats, "status": status,
                                    "candidate_count": found, "added": list(added),
                                    "active_count": len(self.active),
                                    "elapsed_ms": round((perf_counter() - started) * 1000, 2)})
            if cap <= 0:
                record("capped")
                return [], True
            # Local, bounded keyword work; avoid doing pandas work in the Worker event loop.
            try:
                names, found = await asyncio.to_thread(discover, query, self.definitions, self.lookup, cap,
                                                       exclude=self.active, diagnostics=stats)
            except (ValueError, TypeError, OSError, KeyError):
                record("search_error")
                raise
            policy = self.ctx.mcp_policies[self.query.name]
            tools = []
            for name in names:
                if name in self.ctx.allowed_tools or name in self.ctx.mcp_policies:
                    continue  # add_tool replaces duplicates; never let discovery replace a tool
                definition = self.definitions[name]
                tools.append(FunctionTool(
                    partial(_query, self.query, name),
                    name=name, description=definition.description, input_schema=definition.parameters_schema(),
                    is_read_only=True, is_concurrency_safe=False,
                    permission=PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                                  message="Run-scoped read-only financial data tool"),
                    middlewares=[self.governance],
                ))
            if tools:
                await self.toolkit.add_tool(tools)
                for tool in tools:
                    name = tool.name
                    self.ctx.mcp_policies[name] = {**policy, "interface": name}
                    self.ctx.allowed_tools.append(name)
                    if policy["public_research"]:
                        self.ctx.mcp_tool_names = self.ctx.mcp_tool_names | {name}
                    self.active[name] = self.definitions[name].group
            added = [tool.name for tool in tools]
            record("registered" if added else "no_new_tools", found, added)
            return added, len(self.active) >= self.total_limit

    async def _discover(self, query: str):
        """Discover missing independent financial tools by data need."""
        try:
            names, capped = await self.activate(query)
        except (ValueError, TypeError, OSError, KeyError) as exc:
            log.warning("Local financial interface search failed (%s)", type(exc).__name__)
            return ToolChunk(content=[TextBlock(text="接口发现失败，可使用兼容工具。")], state=ToolResultState.ERROR)
        if not names:
            message = "已达到本轮独立工具上限。" if capped else "未发现更多符合白名单和参数契约的工具。"
            return ToolChunk(content=[TextBlock(text=message + "可按需启用兼容取数；不要猜测参数。")])
        return ToolChunk(content=[TextBlock(text="下轮可直接调用：" + "、".join(names) + "。已有工具保留。")])

    def tool(self):
        return FunctionTool(
            self._discover, name=_DISCOVER,
            description="仅用于扩展当前 Run 尚未激活的金融接口。初始化已尝试预激活；已有匹配工具直接调用。仅当明确缺少某项数据能力或需其他接口补充不足结果时，搜索该缺项。不是常规查询入口或固定前置步骤，不重复搜索已覆盖需求。",
            input_schema={"type": "object", "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 512,
                          "description": "尚未覆盖的数据项、市场及报告类型；不要包含已覆盖需求或私人信息。"},
            }, "required": ["query"], "additionalProperties": False},
            is_read_only=True, is_concurrency_safe=False,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW, message="Local catalog only"),
        )


async def prepare_discovery(ctx, clients, governance):
    platform = next((client for client in clients if client.name == "investment_data"), None)
    if platform is None or "read" not in ctx.allowed_permissions:
        return None
    discovered = await platform.list_tools()
    query = next((tool for tool in discovered if tool.name == _PLATFORM_QUERY), None)
    if query is None:
        return None
    definitions, rejected = await asyncio.to_thread(official_registry)
    if not definitions:
        raise ValueError("No verified AKShare interfaces")
    import akshare as ak
    run = RunFinancialTools(ctx, query, governance, definitions, ak.search)
    run.rejected_count = len(rejected)
    fallback = ToolGroup(name=FALLBACK_GROUP,
                         description="兼容查询：独立工具缺失，或需要翻页、刷新时才开启。",
                         instructions="首选当前已暴露的独立工具；参数不明时查契约，不要猜测。",
                         tools=[tool for tool in discovered if tool.name in _COMPAT])
    local = [tool for tool in discovered if tool.name not in _COMPAT]
    return run, [client for client in clients if client is not platform], local, fallback


class ToolSchemaAudit(MiddlewareBase):
    """Inspect actual outbound schemas; provider does not report schema-only tokens."""
    def __init__(self, discovery):
        self.discovery = discovery
        self.rounds = []
        self.activation_calls = 0

    async def on_model_call(self, agent, input_kwargs, next_handler):
        tools = input_kwargs.get("tools") or []
        names = [x.get("function", {}).get("name") for x in tools]
        active = [name for name in names if name in self.discovery.active]
        self.rounds.append({
            "active_groups": sorted({self.discovery.active[name] for name in active}),
            "active_interfaces": active,
            "schema_count": len(tools),
            "dynamic_schema_count": len(active),
            "schema_bytes": len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            "schema_token_status": "unavailable",
        })
        return await next_handler(**input_kwargs)

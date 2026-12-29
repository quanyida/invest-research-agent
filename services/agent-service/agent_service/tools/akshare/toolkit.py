"""Build native grouped FunctionTools over the existing governed MCP query."""
from functools import partial
import json
import math
import re

from agentscope.middleware import MiddlewareBase
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import FunctionTool, ToolChunk, ToolGroup, ToolMiddlewareBase

from .catalog import GROUP_DESCRIPTIONS, load_definitions


_RULES = (
    ("stock_financial_statement", r"财务|财报|基本面|营收|营业收入|净利润|现金流|资产负债|利润表"),
    ("stock_quote", r"股价|行情|走势|股指|指数收盘|成交量|分钟线|复权|[kK]线"),
    ("stock_financial_indicator", r"财务情况|财务指标|毛利率|净利率|净资产收益率|\\bROE\\b|盈利预测|分红"),
    ("stock_valuation", r"估值|市盈率|市净率|市销率"),
    ("stock_flow", r"资金流|资金净流|主力资金|北向资金"),
    ("stock_holder", r"股东|股东户数|持股变化"),
    ("stock_board", r"概念板块|行业板块"),
    ("stock_research", r"研报|机构观点|券商评级"),
    ("stock_announcement", r"披露公告|上市公司公告"),
    ("stock_company", r"主营构成|公司资料|公司简介"),
)
_MAX_PREACTIVATED_GROUPS = 2
_MAX_DYNAMIC_SCHEMAS = 96
FALLBACK_GROUP = "investment_data_fallback"
_PLATFORM_PREFIX = "mcp__investment_data__"
_PLATFORM_QUERY = _PLATFORM_PREFIX + "get_data"
_DISCOVERY_HELP = {
    _PLATFORM_PREFIX + "search_interfaces": (
        "仅在无法从当前独立工具或工具组确定接口时查目录；已看到适用接口时直接使用独立工具。"
    ),
    _PLATFORM_PREFIX + "describe_interface": (
        "仅在独立工具 Schema 不足以确认参数或字段口径时补查；不是已知接口的取数前置步骤。"
    ),
}
_FALLBACK_HELP = (
    "仅用于独立工具无法覆盖的接口或参数、翻页、按要求刷新或绕开缓存。"
    "已有适用独立工具时优先直接调用，不要把通用入口用于重复取数或重试同一上游故障。"
)


async def split_platform_exposure(clients):
    """Keep native transport/governance but move the generic query out of basic."""
    platform = next(client for client in clients if client.name == "investment_data")
    # RegistryMCPClient returns the same per-run catalog (no second network
    # discovery). MCPTool carries its own stateless client factory and policy.
    discovered = await platform.list_tools()
    query = next(tool for tool in discovered if tool.name == _PLATFORM_QUERY)
    basic = [tool for tool in discovered if tool is not query]
    for tool in basic:
        if suffix := _DISCOVERY_HELP.get(tool.name):
            tool.description += "\n" + suffix
    query.description += "\n" + _FALLBACK_HELP
    fallback = ToolGroup(
        name=FALLBACK_GROUP,
        description="金融数据中台通用取数兼容回退；默认不激活。",
        instructions=_FALLBACK_HELP,
        tools=[query],
    )
    return [client for client in clients if client is not platform], basic, fallback


def select_groups(question):
    """Conservative rules; unresolved or additional needs use native reset_tools."""
    if not isinstance(question, str):
        return []
    return [group for group, pattern in _RULES if re.search(pattern, question, re.I)][
        :_MAX_PREACTIVATED_GROUPS
    ]


class DynamicSchemaLimit(ToolMiddlewareBase):
    """Protect model payload size without changing native reset semantics."""
    def __init__(self, groups):
        self.sizes = {group.name: len(group.tools) for group in groups if group.name in GROUP_DESCRIPTIONS}

    async def on_tool_call(self, tool, input_kwargs, next_handler):
        selected = sum(size for name, size in self.sizes.items()
                       if input_kwargs.get(name) is True)
        if selected > _MAX_DYNAMIC_SCHEMAS:
            yield ToolChunk(
                content=[TextBlock(text=(
                    f"所选组共有 {selected} 个独立工具，上限为 {_MAX_DYNAMIC_SCHEMAS}；"
                    "本轮未改变已激活组。请保留当前阶段必需的组。"
                ))],
                state=ToolResultState.ERROR,
            )
            return
        async for chunk in next_handler(**input_kwargs):
            yield chunk


def configure_reset_tool(toolkit, groups):
    reset = toolkit.builtin_meta_tool.tool
    reset.is_concurrency_safe = False
    reset.description += (
        f" 每轮最多激活 {_MAX_DYNAMIC_SCHEMAS} 个独立金融工具。"
        "切组和使用新工具分轮；保留仍需要的组。"
        f" {FALLBACK_GROUP} 仅在独立工具无法满足需求时主动开启。"
    )
    # AgentScope 2.0.12 Toolkit constructs this native Meta Tool internally.
    reset._middlewares.append(DynamicSchemaLimit(groups))


async def _query(native_query, interface, /, **params):
    # MCPTool.call is the transport adapter, not the governed Toolkit call.
    # Governing the independent tool once keeps the native args and name in audit.
    return await native_query.call(name=interface, params=params, max_rows=40)


async def build_tool_groups(ctx, clients, governance):
    platform = next((client for client in clients if client.name == "investment_data"), None)
    if platform is None:
        return []
    query = next((tool for tool in await platform.list_tools()
                  if tool.name == _PLATFORM_QUERY), None)
    if query is None:
        return []
    policy = ctx.mcp_policies[query.name]
    used = set(ctx.mcp_policies) | set(ctx.allowed_tools)
    definitions = load_definitions()
    tools = {name: [] for name in GROUP_DESCRIPTIONS}
    direct_policies = {}
    for definition in definitions:
        if definition.name in used:
            raise ValueError(f"Duplicate independent financial tool: {definition.name}")
        tools[definition.group].append(FunctionTool(
            partial(_query, query, definition.name),
            name=definition.name,
            description=definition.description,
            input_schema=definition.parameters_schema(),
            is_read_only=True,
            is_concurrency_safe=False,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                          message="Run-scoped read-only financial data tool"),
            middlewares=[governance],
        ))
        direct_policies[definition.name] = {**policy, "interface": definition.name}
        used.add(definition.name)

    groups = [
        ToolGroup(name=name, description=f"{description}（{len(tools[name])} 个工具）",
                  instructions="直接按已暴露工具的参数取数；保留仍需使用的组，切组与新工具调用分轮。",
                  tools=tools[name])
        for name, description in GROUP_DESCRIPTIONS.items() if tools[name]
    ]
    ctx.mcp_policies.update(direct_policies)
    return groups


def preactivate(agent, question):
    available = {group.name: len(group.tools) for group in agent.toolkit.tool_groups}
    state = agent.state.tool_context
    selected = []
    used = 0
    for group in select_groups(question):
        if group in available and used + available[group] <= _MAX_DYNAMIC_SCHEMAS:
            selected.append(group)
            used += available[group]
    state.activated_groups[:] = selected
    return list(state.activated_groups)


class ToolSchemaAudit(MiddlewareBase):
    """Counts outbound schemas only; token size is a clearly labeled estimate."""
    def __init__(self, agent_groups):
        self.names = {tool.name for group in agent_groups if group.name in GROUP_DESCRIPTIONS for tool in group.tools}
        self.rounds = []
        self.initial_groups = []
        self.activation_calls = 0

    async def on_model_call(self, agent, input_kwargs, next_handler):
        tools = input_kwargs.get("tools") or []
        size = len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.rounds.append({
            "active_groups": list(agent.state.tool_context.activated_groups),
            "schema_count": len(tools),
            "dynamic_schema_count": sum(x.get("function", {}).get("name") in self.names for x in tools),
            "schema_tokens_estimated": math.ceil(size / 4) if tools else 0,
            "estimate_method": "serialized_schema_utf8_bytes_div_4",
        })
        return await next_handler(**input_kwargs)

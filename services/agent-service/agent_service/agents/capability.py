from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Iterable


# Query intent groups are vocabulary-level hints, not tool names. They let a
# news/search MCP server participate in selection when the user asks for the
# latest information even if the tool description uses a different synonym.
_INTENT_GROUPS: tuple[tuple[int, frozenset[str]], ...] = (
    (
        5,
        frozenset(
            {
                "新闻",
                "消息",
                "资讯",
                "公告",
                "舆情",
                "最新",
                "动态",
                "政策",
                "媒体",
                "公开",
                "网页",
                "搜索",
                "news",
                "web",
            }
        ),
    ),
    (
        3,
        frozenset(
            {
                "行情",
                "走势",
                "股价",
                "价格",
                "涨跌",
                "分时",
                "成交",
                "估值",
                "技术面",
                "k线",
            }
        ),
    ),
    (
        3,
        frozenset(
            {
                "财报",
                "财务",
                "营收",
                "利润",
                "现金流",
                "资产负债",
                "基本面",
                "业绩",
                "毛利",
            }
        ),
    ),
    (3, frozenset({"基金", "净值", "持仓", "基金经理"})),
    (3, frozenset({"宏观", "gdp", "cpi", "pmi", "利率", "经济", "指标"})),
    (3, frozenset({"债券", "收益率", "久期", "信用"})),
    (3, frozenset({"企业", "工商", "股权", "股东", "司法", "法律", "合规"})),
    (3, frozenset({"指数", "成分股", "板块", "行业"})),
)

def _unique(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result

def _tool_matches(tool: str, pattern: str) -> bool:
    prefix = pattern[:-1] if pattern.endswith("*") else pattern
    prefix = prefix.strip()
    if not prefix:
        return False
    return (
        tool == prefix
        or tool.startswith(prefix + ".")
        or tool.startswith(prefix)
    )

def _skill_tools(skills: list[Any], available: list[str]) -> list[str]:
    chosen: list[str] = []
    for skill in skills:
        for pattern in getattr(skill, "tools", ()) or ():
            for tool in available:
                if _tool_matches(tool, str(pattern)):
                    chosen.append(tool)
    return _unique(chosen)

def _question_keywords(question: str) -> set[str]:
    """英文词 + 中文二元组，用于轻量匹配 MCP 工具名和说明。"""
    text = str(question or "").lower()
    values = set(re.findall(r"[a-z0-9_]{2,}", text))
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(run) <= 4:
            values.add(run)
        values.update(run[index : index + 2] for index in range(len(run) - 1))
    return {item for item in values if len(item) >= 2}

def _rank_mcp_tools(question: str, registry: Any) -> list[tuple[int, int, Any]]:
    definitions = [
        item for item in registry.list() if item.source_type == "mcp"
    ]
    if not definitions:
        return []
    query_text = str(question or "").lower()
    keywords = _question_keywords(question)
    ranked: list[tuple[int, int, Any]] = []
    for index, definition in enumerate(definitions):
        haystack = " ".join(
            (
                definition.name,
                definition.agent_name,
                definition.description,
                definition.server,
                definition.source_id,
            )
        ).lower()
        score = sum(1 for token in keywords if token in haystack)
        for weight, terms in _INTENT_GROUPS:
            if any(term in query_text for term in terms) and any(
                term in haystack for term in terms
            ):
                score += weight
        ranked.append((score, index, definition))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return ranked

def _order_diverse(
    ranked: list[tuple[int, int, Any]],
) -> list[str]:
    """按相关度排序，并让每个 MCP Server 至少靠前出现一次。"""

    ordered: list[str] = []
    seen_servers: set[str] = set()
    for _, _, definition in ranked:
        server = definition.source_id or definition.server or definition.name
        if server in seen_servers:
            continue
        seen_servers.add(server)
        ordered.append(definition.name)
    chosen = set(ordered)
    for _, _, definition in ranked:
        if definition.name in chosen:
            continue
        ordered.append(definition.name)
        chosen.add(definition.name)
    return ordered

_MAX_EXPOSED = int(os.environ.get("TOOL_EXPOSURE_MAX", "15") or 15)


def _select_by_keywords(
    question: str,
    registry: Any,
    max_tools: int | None = None,
) -> list[str]:
    """只暴露和问题相关的工具：全部下发会让模型在 40+ 个工具里乱挑。

    评分大于 0 的工具优先；有命中时不再附带零分工具（例如概念题不该出现
    网页搜索），并把总暴露数量压到 ``max_tools``（默认 TOOL_EXPOSURE_MAX）。
    一个都没命中时退回全量排序，保证生僻问法仍能取到数。
    """

    ranked = _rank_mcp_tools(question, registry)
    if not ranked:
        return []
    cap = max(1, int(max_tools or _MAX_EXPOSED))
    positive = [item for item in ranked if item[0] > 0]
    pool = positive[:cap] if positive else ranked[:cap]
    return _order_diverse(pool)

def discover_agentscope_tools(
    question: str,
    settings: Any = None,
    *,
    registry: Any = None,
) -> list[str]:
    """按问题关键词从当前 MCP 目录选择本轮工具。"""

    if registry is None:
        from agent_service.tools.tool_registry import build_tool_registry

        registry = build_tool_registry(settings)
    available = registry.names()
    if not available:
        return []
    if not str(question or "").strip():
        return available
    return _select_by_keywords(question, registry)

@dataclass(frozen=True)
class CapabilitySelection:
    domain: str
    tools: list[str]
    skills: list[str]
    skill_paths: list[str]

def discover_capabilities(
    question: str,
    settings: Any = None,
    *,
    registry: Any = None,
    max_tools: int | None = None,
) -> CapabilitySelection:
    from agent_service.skills.registry import get_skill_registry
    from agent_service.tools.tool_registry import build_tool_registry

    if registry is None:
        registry = build_tool_registry(settings)
    available = registry.names()

    skill_enabled = bool(getattr(settings, "skill_context_enabled", True))
    skill_registry = get_skill_registry() if skill_enabled else None
    max_skills = max(1, int(getattr(settings, "skill_context_max_items", 3) or 3))

    # 先按关键词选出本轮工具，再让 skill 用“已选工具”做匹配。若这里传全量工具名，
    # 任何在 frontmatter 里声明了 tools 的 skill 都会恒定命中，挤掉其他同样相关的 skill。
    keyword_tools = (
        _select_by_keywords(question, registry, max_tools) if available else []
    )
    skills = (
        skill_registry.select(question, tool_names=keyword_tools, max_items=max_skills)
        if skill_registry is not None
        else []
    )

    skill_tools = _skill_tools(skills, available) if available else []
    tools = _unique([*skill_tools, *keyword_tools])
    if not tools:
        tools = list(available)

    return CapabilitySelection(
        domain="auto",
        tools=list(tools),
        skills=[skill.name for skill in skills],
        skill_paths=[skill.directory for skill in skills],
    )
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent_service.agents.router import Plan
from packages.tool_meta.registry import tool_specs

STOCK_TOOLS = [
    "ifind.stock_quote",
    "ifind.stock_financials",
    "ifind.stock_performance",
    "ifind.stock_holders",
    "ifind.stock_events",
    "ifind.stock_risk",
    "ifind.stock_summary",
]

GLOBAL_TOOLS = [
    "ifind.global_profile",
    "ifind.global_quotes",
    "ifind.global_financials",
    "ifind.global_events",
    "ifind.global_screen",
]

NEWS_TOOLS = ["ifind.news_search", "ifind.notice_search"]
MACRO_TOOLS = ["ifind.macro"]
INDEX_TOOLS = ["ifind.index", "ifind.stock_performance"]

CORE_TOOLS = [
    "ifind.stock_quote",
    "ifind.stock_financials",
    "ifind.stock_performance",
    "ifind.news_search",
    "ifind.notice_search",
    "ifind.macro",
    "ifind.index",
    "ifind.global_profile",
    "ifind.global_quotes",
    "ifind.global_financials",
]

MAX_TOOLS = 10

def _unique(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def resolve_agentscope_tools() -> list[str]:
    """Return the full tenant tool catalog for AgentScope's own planning."""
    from agent_service.core.config import get_settings

    settings = get_settings()
    return [
        spec.name
        for spec in tool_specs()
        if spec.provider != "web" or settings.web_search_ready
    ]


def resolve_allowed_tools(plan: Plan, domain: str) -> list[str]:
    """Return the small, per-turn tool surface exposed to the model."""
    if plan.unsupported:
        return []

    intent = plan.intent
    if domain == "global" or intent.startswith("global"):
        base = GLOBAL_TOOLS + NEWS_TOOLS + MACRO_TOOLS + INDEX_TOOLS
    elif intent == "macro":
        base = MACRO_TOOLS + INDEX_TOOLS + NEWS_TOOLS + ["ifind.stock_quote"]
    elif intent == "news":
        base = NEWS_TOOLS + [
            "ifind.stock_quote",
            "ifind.stock_events",
            "ifind.global_quotes",
            "ifind.global_events",
            "ifind.macro",
            "ifind.index",
        ]
    elif intent in {"index", "performance"}:
        base = INDEX_TOOLS + NEWS_TOOLS + MACRO_TOOLS + ["ifind.stock_quote"]
    elif intent in {"screen"}:
        base = ["ifind.screen"] + STOCK_TOOLS[:5] + NEWS_TOOLS
    elif intent in {"quote", "financials", "holders", "events", "risk", "compare"}:
        base = STOCK_TOOLS + NEWS_TOOLS + MACRO_TOOLS + INDEX_TOOLS
    else:
        base = CORE_TOOLS

    planned = [item.name for item in plan.tools]
    return _unique(planned + base)[:MAX_TOOLS]

def allowed_payload(allowed: list[str]) -> list[dict[str, Any]]:
    return [{"name": name} for name in allowed]

GLOBAL_MARKERS = (
    "美股", "港股", "海外", "纳斯达克", "纽交所", "标普", "nasdaq", "nyse",
    "hong kong", "us stock", "us equity", "global",
)
MACRO_MARKERS = (
    "宏观", "gdp", "cpi", "ppi", "pmi", "m2", "社融", "利率", "汇率", "通胀",
    "经济数据", "货币政策", "财政",
)
NEWS_MARKERS = (
    "新闻", "公告", "事件", "舆情", "报道", "政策", "动态", "消息", "快讯",
)
INDEX_MARKERS = ("指数", "板块", "上证", "深证", "创业板", "沪深300", "恒生", "行情走势")
HOLDER_MARKERS = ("股东", "持股", "股本", "解禁", "实控人", "机构持仓")
RISK_MARKERS = ("风险", "商誉", "质押", "诉讼", "违规", "退市", "减值")
SCREEN_MARKERS = ("选股", "筛选", "排名", "排行榜", "哪些股票", "列出")
PERF_MARKERS = ("走势", "行情", "涨幅", "跌幅", "回撤", "技术面", "k线", "日频", "成交量")

_TICKER_RE = re.compile(r"\b[A-Z]{2,5}\b")

STOCK_BASE = [
    "ifind.stock_quote",
    "ifind.stock_financials",
    "ifind.stock_performance",
    "ifind.stock_events",
    "ifind.news_search",
    "ifind.notice_search",
    "ifind.macro",
    "ifind.index",
    "ifind.global_profile",
    "web.search",
]

GLOBAL_BASE = [
    "ifind.global_profile",
    "ifind.global_quotes",
    "ifind.global_financials",
    "ifind.global_events",
    "ifind.global_screen",
    "ifind.news_search",
    "ifind.notice_search",
    "ifind.stock_quote",
    "ifind.macro",
    "web.search",
]

MACRO_BASE = [
    "ifind.macro",
    "ifind.index",
    "ifind.news_search",
    "ifind.notice_search",
    "ifind.stock_quote",
    "ifind.stock_performance",
    "ifind.global_quotes",
    "ifind.global_profile",
    "ifind.stock_financials",
    "web.search",
]

NEWS_BASE = [
    "ifind.news_search",
    "ifind.notice_search",
    "ifind.stock_quote",
    "ifind.stock_events",
    "ifind.global_quotes",
    "ifind.global_events",
    "ifind.macro",
    "ifind.index",
    "ifind.stock_financials",
    "web.search",
]

HOLDER_BASE = [
    "ifind.stock_holders",
    "ifind.stock_risk",
    "ifind.stock_quote",
    "ifind.stock_financials",
    "ifind.stock_events",
    "ifind.news_search",
    "ifind.notice_search",
    "ifind.stock_summary",
    "ifind.macro",
    "web.search",
]

SCREEN_BASE = [
    "ifind.screen",
    "ifind.global_screen",
    "ifind.stock_quote",
    "ifind.stock_financials",
    "ifind.stock_performance",
    "ifind.stock_events",
    "ifind.news_search",
    "ifind.macro",
    "ifind.index",
    "web.search",
]

PERF_BASE = [
    "ifind.stock_performance",
    "ifind.index",
    "ifind.stock_quote",
    "ifind.stock_financials",
    "ifind.news_search",
    "ifind.notice_search",
    "ifind.global_quotes",
    "ifind.macro",
    "ifind.stock_events",
    "web.search",
]

@dataclass(frozen=True)
class CapabilitySelection:
    domain: str
    tools: list[str]
    skills: list[str]
    skill_paths: list[str]
    skill_catalog: str
    tool_catalog: str

def detect_question_domain(question: str) -> str:
    text = str(question or "").lower()
    if not text:
        return "auto"
    if any(marker in text for marker in GLOBAL_MARKERS) or _TICKER_RE.search(str(question or "")):
        return "global"
    if any(marker in text for marker in MACRO_MARKERS):
        return "macro"
    if any(marker in text for marker in SCREEN_MARKERS):
        return "screen"
    if any(marker in text for marker in HOLDER_MARKERS):
        return "holders"
    if any(marker in text for marker in RISK_MARKERS):
        return "risk"
    if any(marker in text for marker in INDEX_MARKERS):
        return "index"
    if any(marker in text for marker in NEWS_MARKERS):
        return "news"
    if any(marker in text for marker in PERF_MARKERS):
        return "performance"
    return "stock"

def _base_for_domain(domain: str) -> list[str]:
    if domain == "global":
        return GLOBAL_BASE
    if domain == "macro":
        return MACRO_BASE
    if domain == "news":
        return NEWS_BASE
    if domain == "holders":
        return HOLDER_BASE
    if domain == "risk":
        return HOLDER_BASE
    if domain == "screen":
        return SCREEN_BASE
    if domain in {"index", "performance"}:
        return PERF_BASE
    if domain == "auto":
        return []
    return STOCK_BASE

def _question_keywords(question: str) -> set[str]:
    """英文词 + 中文二元组，用于轻量匹配 MCP 工具名和说明。"""
    text = str(question or "").lower()
    values = set(re.findall(r"[a-z0-9_]{2,}", text))
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(run) <= 4:
            values.add(run)
        values.update(run[index : index + 2] for index in range(len(run) - 1))
    return {item for item in values if len(item) >= 2}

def _select_mcp_tools(
    question: str,
    registry: Any,
    *,
    limit: int = 3,
) -> list[str]:
    definitions = [item for item in registry.list() if item.source_type == "mcp"]
    if not definitions:
        return []
    keywords = _question_keywords(question)
    scored: list[tuple[int, str]] = []
    for definition in definitions:
        haystack = f"{definition.name} {definition.description}".lower()
        score = sum(1 for token in keywords if token in haystack)
        if score:
            scored.append((score, definition.name))
    scored.sort(key=lambda item: (-item[0], item[1]))
    if not scored and len(definitions) <= limit:
        return [item.name for item in definitions[:limit]]
    return [name for _, name in scored[:limit]]

def discover_agentscope_tools(
    question: str,
    settings: Any = None,
    *,
    registry: Any = None,
) -> list[str]:
    """按问题选择本轮工具；不确定时退回完整目录，避免漏取数据。"""
    if registry is None:
        from agent_service.tools.tool_registry import build_builtin_registry

        registry = build_builtin_registry(settings)
    available = registry.names()
    if not available:
        return []
    if not str(question or "").strip():
        return available

    domain = detect_question_domain(question)
    base = _base_for_domain(domain)
    if not base:
        chosen = available
    else:
        chosen = _unique([name for name in base if name in available])
        if len(chosen) < 3:
            chosen = available
    mcp_tools = _select_mcp_tools(question, registry)
    return _unique(mcp_tools + chosen)[:MAX_TOOLS]

def discover_capabilities(
    question: str,
    settings: Any = None,
    *,
    registry: Any = None,
) -> CapabilitySelection:
    from agent_service.skills.registry import get_skill_registry
    from agent_service.tools.tool_registry import (
        build_builtin_registry,
        register_mcp_definitions,
    )

    if registry is None:
        registry = build_builtin_registry(settings)
        register_mcp_definitions(registry, settings)
    domain = detect_question_domain(question)
    tools = discover_agentscope_tools(question, settings, registry=registry)
    tool_set = set(tools)

    skill_enabled = bool(getattr(settings, "skill_context_enabled", True))
    skill_registry = get_skill_registry() if skill_enabled else None
    max_skills = max(1, int(getattr(settings, "skill_context_max_items", 3) or 3))
    skills = (
        skill_registry.select(question, tool_names=tools, max_items=max_skills)
        if skill_registry is not None
        else []
    )
    skill_chars = max(0, int(getattr(settings, "skill_context_max_chars", 1200) or 0))
    skill_lines: list[str] = []
    used = 0
    for skill in skills:
        line = skill.catalog_line(max_chars=200)
        if skill_chars > 0 and used + len(line) > skill_chars:
            break
        skill_lines.append(line)
        used += len(line)

    max_items = max(0, int(getattr(settings, "tool_context_max_items", 24) or 0))
    tool_lines: list[str] = []
    for name in tools:
        definition = registry.get(name)
        if definition is None:
            continue
        desc = " ".join(definition.description.split())
        if len(desc) > 96:
            desc = desc[:95] + "…"
        tool_lines.append(f"- {definition.agent_name} [{definition.source_type}]：{desc}")
        if max_items and len(tool_lines) >= max_items:
            break

    return CapabilitySelection(
        domain=domain,
        tools=list(tools),
        skills=[skill.name for skill in skills],
        skill_paths=[skill.directory for skill in skills],
        skill_catalog="\n".join(skill_lines),
        tool_catalog="\n".join(tool_lines),
    )
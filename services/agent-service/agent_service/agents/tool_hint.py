"""指标词典：把"问什么"翻译成"去哪几个工具里找"。

只做提示，不做裁决。返回的是工具名片段匹配结果而非完整工具名——Nacos 里的
工具会改名、增删，硬编码全名会让映射表在无人察觉时失效；子串匹配至少能退化。

真正的裁决权仍在调用方：命中片段就在本轮 ``allowed_tools`` 里挑，挑不到
就当没提示，交给上层兜底。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MetricSpec:
    """一个指标意图。``patterns`` 命中任一即算命中。"""

    key: str
    label: str
    patterns: tuple[str, ...]
    tool_hints: tuple[str, ...]


# 顺序即优先级：越靠前的越具体，命中就停。
METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        key="announcement",
        label="公告披露",
        patterns=("公告", "披露", "异动", "问询", "停牌", "复牌", "摘牌", "重组进展"),
        tool_hints=("notice", "announce", "disclosure", "filing"),
    ),
    MetricSpec(
        key="holder",
        label="股东与持仓",
        patterns=("股东", "持仓", "减持", "增持", "举牌", "十大流通"),
        tool_hints=("holder", "shareholder", "holding"),
    ),
    MetricSpec(
        key="financial",
        label="财务指标",
        patterns=(
            "营收",
            "营业收入",
            "净利",
            "净利润",
            "毛利",
            "毛利率",
            "现金流",
            "资产负债",
            "roe",
            "三季报",
            "年报",
            "季报",
            "财报",
            "业绩",
        ),
        tool_hints=("finance", "financial", "income", "balance", "report", "earning"),
    ),
    MetricSpec(
        key="valuation",
        label="估值",
        patterns=("市盈率", "市净率", "pe", "pb", "ps", "估值", "市值"),
        tool_hints=("basic", "summary", "valuation", "daily", "quote"),
    ),
    MetricSpec(
        key="quote",
        label="行情",
        patterns=(
            "收盘",
            "开盘",
            "涨跌",
            "涨幅",
            "跌幅",
            "股价",
            "现价",
            "换手",
            "成交额",
            "成交量",
            "最新价",
            "走势",
            "行情",
            "大盘",
            "指数",
        ),
        tool_hints=("daily", "snapshot", "price", "quote", "tick"),
    ),
    MetricSpec(
        key="news",
        label="资讯",
        patterns=("新闻", "消息", "传闻", "报道", "舆情", "动态"),
        tool_hints=("news", "search"),
    ),
    MetricSpec(
        key="business",
        label="主营业务",
        patterns=("主营", "做什么", "什么业务", "产品线", "在做什么"),
        tool_hints=("basic", "summary", "company", "profile"),
    ),
)

# 没有指标词、但明显要"查一下"的问题（"华为的芯片有哪些型号"），
# 优先从这些工具里挑候选，而不是把 49 个工具全展开。
_SEARCH_HINTS = ("search", "news", "web", "browse", "crawl")


def matched_metrics(question: str) -> list[MetricSpec]:
    text = (question or "").lower()
    if not text:
        return []
    return [spec for spec in METRICS if any(p in text for p in spec.patterns)]


def hint_for(question: str, allowed_tools: list[str], *, limit: int = 5) -> list[str]:
    """按指标命中顺序，返回本轮真实可用的候选工具名。"""

    if not allowed_tools:
        return []
    picked: list[str] = []
    for spec in matched_metrics(question):
        for fragment in spec.tool_hints:
            for name in allowed_tools:
                if fragment in name.lower() and name not in picked:
                    picked.append(name)
            if len(picked) >= limit:
                return picked
    return picked


def fallback_candidates(allowed_tools: list[str], *, limit: int = 5) -> list[str]:
    """指标没命中时的候选池：先搜索类，再按注册顺序补足。"""

    picked = [
        name
        for name in allowed_tools
        if any(fragment in name.lower() for fragment in _SEARCH_HINTS)
    ][:limit]
    for name in allowed_tools:
        if len(picked) >= limit:
            break
        if name not in picked:
            picked.append(name)
    return picked[:limit]

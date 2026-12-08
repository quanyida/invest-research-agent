"""工具参数解析：把"问题 + 工具 schema"变成一次可执行的调用。

为什么单独成模块：参数构造是快路最容易出错的环节，也是最容易被误当成
"通用适配"的环节。它依赖三件事——实体抽取、时间语义、schema 类型——
全塞在 ``ChatFastPathRunner`` 里，接一个新工具就要往里加一个 if。

三条原则：

1. **schema 是唯一事实**。字段名、类型、是否必填都从工具自己的 JSON Schema 读，
   不维护工具名映射表。
2. **补不出来就不补**。宁可让调用方升级到 loop，也不要瞎传一个会查错标的的值
   （例如把整句问题塞进 ``code``）。
3. **时间字段按语义分组**。区间起点、区间终点、单点日期不能都填今天——那会
   得到一个空区间，工具返回 200 但零条数据。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from agent_service.agents.router import primary_entity

# 区间起点候选：看近一个月的新闻/公告，是投研问答最常见的取样范围。
START_KEYS = ("time_start", "start_date", "begin_date", "from_date", "start")
END_KEYS = ("time_end", "end_date", "finish_date", "to_date", "end")
DAY_KEYS = ("trade_date", "date", "day", "query_date", "report_date")
# 这些字段表达"取最近一份"，不是具体日期。
LATEST_KEYS = ("period", "report_period", "quarter", "latest_period")
LIMIT_KEYS = ("size", "count", "limit", "top", "page_size")

DEFAULT_START_DAYS = 30
DEFAULT_SIZE = 10
DEFAULT_COUNT = 6
DEFAULT_FRESHNESS = "oneMonth"


class ToolArgumentResolver:
    """按 schema 造参数；补不齐必填项返回 ``None``。"""

    def __init__(self, *, today: date | None = None) -> None:
        self._today = today or date.today()

    # ------------------------------------------------------------------ 入口
    def resolve_query_tool(self, schema: dict[str, Any], query: str) -> dict[str, Any] | None:
        """面向"一句 query 就能吃"的检索类工具（新闻/公告/网页）。

        这类工具只有一个语义必填项（问题本身），日期与条数是执行层可补的固定档位。
        """

        props = set(schema.get("properties") or {})
        required = set(schema.get("required") or [])
        if "query" not in props:
            return None
        values = self._base_values(query)
        values = {key: value for key, value in values.items() if key in props}
        if required - set(values):
            return None
        return values

    def resolve_entity_tool(
        self, schema: dict[str, Any], question: str, *, entity: str = ""
    ) -> dict[str, Any] | None:
        """面向"标的 + 指标"的结构化工具。

        required 里的每个字段都要能给出**有语义**的值；给不出就返回 None，
        由调用方决定是否升级。空字符串和历史填今天的日期都算给不出。
        """

        props = dict(schema.get("properties") or {})
        required = [str(item) for item in (schema.get("required") or [])]
        subject = (entity or primary_entity(question) or "").strip()

        if required:
            values: dict[str, Any] = {}
            for key in required:
                value = self._fill(key, props.get(key) or {}, question, subject)
                if value in (None, ""):
                    return None
                values[key] = value
            return values

        # required 为空：优先给 query，其次给主体。
        for key in props:
            if _looks_like(key, ("query", "keyword", "q", "search")):
                return {key: question}
        if subject:
            for key in props:
                if _looks_like(key, ("code", "symbol", "ticker", "secu")):
                    return {key: subject}
        return {}

    # ------------------------------------------------------------------ 内部
    def _base_values(self, query: str) -> dict[str, Any]:
        today = self._today
        return {
            "query": query,
            "time_start": (today - timedelta(days=DEFAULT_START_DAYS)).isoformat(),
            "start_date": (today - timedelta(days=DEFAULT_START_DAYS)).isoformat(),
            "time_end": today.isoformat(),
            "end_date": today.isoformat(),
            "size": DEFAULT_SIZE,
            "count": DEFAULT_COUNT,
            "limit": DEFAULT_SIZE,
            "freshness": DEFAULT_FRESHNESS,
        }

    def _fill(
        self, key: str, spec: dict[str, Any], question: str, entity: str
    ) -> Any:
        low = key.lower()
        today = self._today
        if low in START_KEYS or _looks_like(low, ("time_start", "start_date", "begin_date")):
            return (today - timedelta(days=DEFAULT_START_DAYS)).isoformat()
        if low in END_KEYS or _looks_like(low, ("time_end", "end_date")):
            return today.isoformat()
        if low in DAY_KEYS or low.endswith("_date") or low in {"date", "day"}:
            return today.isoformat()
        if low in LATEST_KEYS or "period" in low:
            return "latest"
        if _looks_like(low, ("code", "symbol", "ticker", "secu", "wind")):
            return entity
        if "name" in low:
            return entity
        if _looks_like(low, ("query", "keyword", "search", "question", "text")):
            return question
        if low in LIMIT_KEYS:
            return DEFAULT_COUNT if spec.get("type") == "integer" else str(DEFAULT_COUNT)
        return None

    def coerce(self, schema: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        """按 schema 的 type 收一下类型：整数型字段别传字符串。"""

        props = schema.get("properties") or {}
        out: dict[str, Any] = {}
        for key, value in values.items():
            spec = props.get(key) or {}
            kind = str(spec.get("type") or "")
            if kind == "integer" and isinstance(value, str) and value.isdigit():
                out[key] = int(value)
            elif kind == "number" and isinstance(value, str):
                try:
                    out[key] = float(value)
                except ValueError:
                    out[key] = value
            else:
                out[key] = value
        return out


def _looks_like(key: str, tokens: tuple[str, ...]) -> bool:
    low = key.lower()
    return any(token in low for token in tokens)


def today_stamp() -> str:
    """给日志/口径用的当天日期串。"""

    return datetime.now().strftime("%Y-%m-%d")


def date_field_kind(key: str) -> str:
    """对外暴露一个轻量分类，便于测试与排障。"""

    low = key.lower()
    if low in START_KEYS:
        return "start"
    if low in END_KEYS:
        return "end"
    if low in DAY_KEYS:
        return "day"
    if low in LATEST_KEYS:
        return "latest"
    return "other"

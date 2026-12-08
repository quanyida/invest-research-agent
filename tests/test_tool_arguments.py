"""工具参数解析：时间语义、必填项、类型收口。"""
from __future__ import annotations

from datetime import date

import pytest

from agent_service.agents.tool_arguments import ToolArgumentResolver, date_field_kind

TODAY = date(2026, 12, 8)


def _resolver() -> ToolArgumentResolver:
    return ToolArgumentResolver(today=TODAY)


def test_query_tool_fills_range_not_same_day() -> None:
    """区间起点不能等于终点：那会查出一个空区间的 200。"""

    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "time_start": {"type": "string"},
            "time_end": {"type": "string"},
            "size": {"type": "integer"},
        },
        "required": ["query"],
    }
    args = ToolArgumentResolver(today=TODAY).resolve_query_tool(schema, "艾艾精工 并购")

    assert args == {
        "query": "艾艾精工 并购",
        "time_start": "2026-11-08",
        "time_end": "2026-12-08",
        "size": 10,
    }
    assert args["time_start"] < args["time_end"]


def test_query_tool_refuses_unknown_required_field() -> None:
    schema = {
        "properties": {"query": {"type": "string"}, "file_path": {"type": "string"}},
        "required": ["query", "file_path"],
    }
    assert _resolver().resolve_query_tool(schema, "x") is None


def test_entity_tool_requires_real_subject() -> None:
    schema = {
        "properties": {
            "code": {"type": "string"},
            "trade_date": {"type": "string"},
        },
        "required": ["code", "trade_date"],
    }
    resolver = _resolver()

    assert resolver.resolve_entity_tool(schema, "今天大盘怎么走") is None
    args = resolver.resolve_entity_tool(schema, "三未信安688489今天收盘多少")
    assert args == {"code": "688489", "trade_date": "2026-12-08"}


def test_entity_tool_prefers_query_field_when_nothing_required() -> None:
    schema = {"properties": {"keyword": {"type": "string"}, "limit": {"type": "integer"}}}
    args = _resolver().resolve_entity_tool(schema, "光模块 产能")
    assert args == {"keyword": "光模块 产能"}


def test_period_fields_become_latest_not_today() -> None:
    """报告期是"最近一期"，填今天会让工具按不存在的报告期去查。"""

    schema = {
        "properties": {"code": {"type": "string"}, "period": {"type": "string"}},
        "required": ["code", "period"],
    }
    args = _resolver().resolve_entity_tool(schema, "艾艾精工603580财务", entity="603580")
    assert args == {"code": "603580", "period": "latest"}


@pytest.mark.parametrize(
    ("field", "kind"),
    [
        ("time_start", "start"),
        ("end_date", "end"),
        ("trade_date", "day"),
        ("period", "latest"),
        ("query", "other"),
    ],
)
def test_date_field_kind(field: str, kind: str) -> None:
    assert date_field_kind(field) == kind


def test_coerce_casts_integer_fields() -> None:
    schema = {"properties": {"size": {"type": "integer"}, "query": {"type": "string"}}}
    out = _resolver().coerce(schema, {"size": "10", "query": "x"})
    assert out == {"size": 10, "query": "x"}

"""执行计划：解析、路由映射、失败回退。

不打真实模型，只验证四件事：

1. 模型输出能稳定解析成数据需求清单；
2. 清单能正确映射成 ``Route``，让执行器分支不用改；
3. server_type 能对齐到 MCP 注册名，参数能按类构造；
4. 任何异常输出都退回规则路由，不会把主流程带崩。
"""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

from agent_service.agents import planner
from agent_service.agents.planner import (
    ExecutionPlan,
    PlanCall,
    build_catalog,
    make_plan,
    parse_plan,
)
from agent_service.agents.router import ANSWER_ONLY, SINGLE_HOP
from agent_service.application.dispatchers.chat_fast_path import (
    ChatFastPathRunner,
    _pick_tool,
    _server_key,
)


def test_build_catalog_lists_data_servers():
    catalog = build_catalog()
    lines = catalog.splitlines()
    assert len(lines) == len(planner.SERVERS)
    assert lines[0].startswith("- stock：")
    assert any(line.startswith("- news：") for line in lines)


def test_catalog_covers_printable_servers():
    """清单里每一类都要有一句说明，否则模型不知道它管什么。"""

    for key, text in planner.SERVERS.items():
        assert text.strip(), key


def test_enterprise_excluded():
    """两步协议（discover → call）没法并发下发，刻意不给模型。"""

    assert "enterprise" not in planner.SERVERS


def test_parse_plan_happy_path():
    text = (
        '{"entity": "艾艾精工", "code": "603580", '
        '"calls": [{"server": "stock", "query": "艾艾精工 基础信息 财务 估值"}], '
        '"need_text": false, "reason": "要基本面"}'
    )
    plan = parse_plan(text)
    assert plan is not None
    assert plan.entity == "艾艾精工"
    assert plan.code == "603580"
    assert len(plan.calls) == 1
    assert plan.calls[0].server == "stock"
    assert plan.calls[0].query == "艾艾精工 基础信息 财务 估值"


def test_parse_plan_strips_markdown_fence():
    text = '```json\n{"calls": [], "need_text": true, "reason": "概念题"}\n```'
    plan = parse_plan(text)
    assert plan is not None
    assert plan.calls == ()
    assert plan.need_text is True


def test_parse_plan_unknown_server_falls_back():
    """模型给了清单但一类数据都对不上 → None，交给规则，不要降级成直答。"""

    text = '{"calls": [{"server": "made-up", "query": "x"}], "need_text": false}'
    assert parse_plan(text) is None


def test_parse_plan_drops_blank_query():
    text = '{"calls": [{"server": "stock", "query": "  "}], "need_text": false}'
    assert parse_plan(text) is None


def test_parse_plan_caps_calls():
    text = (
        '{"calls": ['
        '{"server": "stock", "query": "a"},'
        '{"server": "fund", "query": "b"},'
        '{"server": "news", "query": "c"},'
        '{"server": "bond", "query": "d"}'
        "]}"
    )
    plan = parse_plan(text)
    assert plan is not None
    assert len(plan.calls) == planner.MAX_CALLS


def test_parse_plan_garbage_returns_none():
    assert parse_plan("我不知道") is None
    assert parse_plan("") is None
    assert parse_plan('{"calls": "not-a-list"}') is not None  # 空清单按直答处理


def test_to_route_with_calls():
    plan = ExecutionPlan(calls=(PlanCall("stock", "艾艾精工 财务"),), reason="取数")
    route = plan.to_route(["get_stock_summary"])
    assert route.kind == SINGLE_HOP
    assert route.reason == "plan:1call"
    assert route.hints == ()


def test_to_route_text_only():
    route = ExecutionPlan(need_text=True).to_route(["web.search"])
    assert route.kind == SINGLE_HOP
    assert route.reason == "plan:text"


def test_to_route_knowledge():
    route = ExecutionPlan().to_route([])
    assert route.kind == ANSWER_ONLY
    assert route.reason == "plan:knowledge"


def test_payload_shape():
    plan = ExecutionPlan(calls=(PlanCall("news", "艾艾精工 最新动态"),), entity="艾艾精工")
    payload = plan.payload()
    assert payload["calls"] == [{"server": "news", "query": "艾艾精工 最新动态"}]
    assert payload["entity"] == "艾艾精工"


def test_server_key_maps_to_mcp_name():
    assert _server_key("stock") == "ifind-stock"
    assert _server_key("global_stock") == "ifind-global-stock"
    assert _server_key("news") == "ifind-news"


def test_pick_tool_matches_full_mcp_name():
    """工具注册成全名，短名必须能命中，否则会静默落到组内第一个工具。"""

    notice, news = object(), object()
    group = {"mcp__ifind-news__search_notice": notice, "mcp__ifind-news__search_news": news}
    assert _pick_tool(group, "search_news") is news
    assert _pick_tool(group, "search_trending_news") is None
    assert _pick_tool(group, "") is None


def test_args_for_news_carries_date_range():
    args = ChatFastPathRunner._args_for("news", "艾艾精工 最新动态")
    assert args["query"] == "艾艾精工 最新动态"
    assert args["time_end"] == date.today().isoformat()
    assert args["time_start"] == (date.today() - timedelta(days=30)).isoformat()
    assert isinstance(args["size"], int)


def test_args_for_stock_is_query_only():
    assert ChatFastPathRunner._args_for("stock", "艾艾精工 财务") == {
        "query": "艾艾精工 财务"
    }


def test_make_plan_swallows_model_error(monkeypatch):
    def boom(*args: Any, **kwargs: Any):
        raise RuntimeError("model down")

    monkeypatch.setattr(
        planner,
        "get_llm_client",
        lambda: SimpleNamespace(complete=boom),
    )
    plan = asyncio.run(make_plan("分析下艾艾精工", [object()], SimpleNamespace()))
    assert plan is None


def test_make_plan_returns_parsed_plan(monkeypatch):
    content = '{"calls": [{"server": "stock", "query": "艾艾精工 财务"}]}'
    monkeypatch.setattr(
        planner,
        "get_llm_client",
        lambda: SimpleNamespace(
            complete=lambda *a, **k: SimpleNamespace(content=content)
        ),
    )
    plan = asyncio.run(make_plan("艾艾精工今天收盘多少", [object()], SimpleNamespace()))
    assert plan is not None
    assert plan.calls[0].server == "stock"


def test_make_plan_without_tools_returns_none():
    assert asyncio.run(make_plan("分析下艾艾精工", [], SimpleNamespace())) is None

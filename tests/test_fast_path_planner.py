"""执行计划：skill 目录、解析、执行层映射、失败回退。

不打真实模型、不连 MCP，只验证五件事：

1. skill 目录由注册信息拼出来（skill 描述 + server + 工具名），不靠手写；
2. 模型输出能稳定解析成取数清单，未知入口一律不猜；
3. 清单能正确映射成 ``Route``；
4. 执行层按 schema 选工具、造参数，接新 server 不用改代码；
5. 任何异常输出都退回规则路由，不会把主流程带崩。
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
    build_skill_catalog,
    make_plan,
    parse_plan,
    server_index,
)
from agent_service.agents.router import AGENT_LOOP, ANSWER_ONLY, SINGLE_HOP
from agent_service.application.dispatchers.chat_fast_path import (
    ChatFastPathRunner,
    _pick_tool,
)

STOCK = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}
NEWS = {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "time_start": {"type": "string"},
        "time_end": {"type": "string"},
        "size": {"type": "integer"},
    },
    "required": ["query", "time_start", "time_end", "size"],
}
WEB = {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "count": {"type": "integer"},
        "freshness": {"type": "string"},
    },
    "required": ["query"],
}
NEEDS_FILE = {
    "type": "object",
    "properties": {"query": {"type": "string"}, "file_path": {"type": "string"}},
    "required": ["query", "file_path"],
}


def _tool(name: str, server: str, schema: dict[str, Any], description: str = "") -> Any:
    return SimpleNamespace(
        definition=SimpleNamespace(
            name=name, server=server, schema=schema, description=description
        )
    )


TOOLS = [
    _tool("mcp__ifind-stock__get_stock_summary", "ifind-stock", STOCK),
    _tool("mcp__ifind-stock__get_stock_shareholders", "ifind-stock", STOCK),
    _tool("mcp__ifind-news__search_news", "ifind-news", NEWS),
    _tool("mcp__web-search__web_search", "web-search", WEB),
]


def _skill(name: str, description: str, directory: str) -> Any:
    return SimpleNamespace(
        name=name,
        description=description,
        directory=directory,
        version="1.0",
        tags=(),
        tools=(),
    )


def _patch_skills(monkeypatch, skills):
    from agent_service.skills import registry as registry_module

    monkeypatch.setattr(
        registry_module,
        "get_skill_registry",
        lambda: SimpleNamespace(list=lambda: list(skills)),
    )


def test_server_index_groups_by_registered_server():
    index = server_index(TOOLS)
    assert index["ifind-stock"] == ["get_stock_shareholders", "get_stock_summary"]
    assert index["ifind-news"] == ["search_news"]
    assert index["web-search"] == ["web_search"]


def test_server_index_marks_tools_needing_extra_args():
    """必填项补不齐的入口（如 discover→call 两步协议）在目录里标 *，模型就不会白选。"""

    tools = TOOLS + [
        _tool(
            "mcp__ifind-enterprise__kuaicha_tool_call",
            "ifind-enterprise",
            {
                "type": "object",
                "properties": {"tool_name": {"type": "string"}, "params": {"type": "object"}},
                "required": ["tool_name", "params"],
            },
        )
    ]
    index = server_index(tools)
    assert index["ifind-enterprise"] == ["kuaicha_tool_call*"]
    assert "get_stock_summary*" not in index["ifind-stock"]


def test_skill_catalog_carries_nacos_descriptions(monkeypatch):
    """描述原样来自 skill 注册表，不是代码里手写的清单。"""

    _patch_skills(
        monkeypatch,
        [
            _skill("ifind-finance-data", "同花顺iFinD综合金融数据查询服务。", "/s/ifind"),
            _skill("web-search", "公开网页与新闻搜索。", "/s/web"),
        ],
    )
    catalog = build_skill_catalog(TOOLS)

    assert catalog.startswith("<agent-skills>")
    assert catalog.rstrip().endswith("</agent-skills>")
    assert "<name>ifind-finance-data</name>" in catalog
    assert "<description>同花顺iFinD综合金融数据查询服务。</description>" in catalog
    assert "<name>web-search</name>" in catalog
    # server 与工具名来自注册表
    assert '<server name="ifind-stock">' in catalog
    assert "get_stock_summary" in catalog
    assert '<server name="web-search">web_search</server>' in catalog


def test_skill_catalog_puts_orphan_servers_last(monkeypatch):
    """挂不到 skill 的 server 也要出现，否则新接 MCP 模型选不到。"""

    _patch_skills(monkeypatch, [_skill("web-search", "公开网页搜索。", "/s/web")])
    orphan = _tool("mcp__other__run", "other-mcp", STOCK)
    catalog = build_skill_catalog(TOOLS + [orphan])

    assert "<unassigned_servers>" in catalog
    assert '<server name="other-mcp">run</server>' in catalog
    assert catalog.index("<unassigned_servers>") < catalog.index("</agent-skills>")


def test_skill_catalog_without_registry_still_lists_servers(monkeypatch):
    from agent_service.skills import registry as registry_module

    def boom():
        raise RuntimeError("registry down")

    monkeypatch.setattr(registry_module, "get_skill_registry", boom)
    catalog = build_skill_catalog(TOOLS)
    assert '<server name="ifind-stock">' in catalog
    assert "<unassigned_servers>" in catalog


def test_parse_plan_happy_path():
    text = (
        '{"entity": "艾艾精工", "calls": [{"skill": '
        '"ifind-finance-data", "server": "ifind-stock", "query": "艾艾精工 财务 估值"}], '
        '"need_text": false, "reason": "要基本面"}'
    )
    plan = parse_plan(text, TOOLS)
    assert plan is not None
    assert plan.entity == "艾艾精工"
    assert len(plan.calls) == 1
    assert plan.calls[0].server == "ifind-stock"
    assert plan.calls[0].skill == "ifind-finance-data"
    assert plan.calls[0].query == "艾艾精工 财务 估值"


def test_parse_plan_drops_hallucinated_code():
    """模型给的代码一律不收：实测同一只票会被编成 300596（实际 603580）。"""

    text = (
        '{"entity": "艾艾精工", "code": "300596", "calls": [{"skill": '
        '"ifind-finance-data", "server": "ifind-stock", "query": "艾艾精工 财务"}], '
        '"need_text": false, "reason": "要基本面"}'
    )
    plan = parse_plan(text, TOOLS)
    assert plan is not None
    assert plan.code == ""
    assert plan.payload()["code"] == ""


def test_parse_plan_resolves_short_server_name():
    """模型省掉前缀（``stock``）时对到唯一的注册名，不要直接丢。"""

    text = '{"calls": [{"server": "stock", "query": "艾艾精工 财务"}]}'
    plan = parse_plan(text, TOOLS)
    assert plan is not None
    assert plan.calls[0].server == "ifind-stock"


def test_parse_plan_strips_markdown_fence():
    text = '```json\n{"calls": [], "need_text": true, "reason": "概念题"}\n```'
    plan = parse_plan(text, TOOLS)
    assert plan is not None
    assert plan.calls == ()
    assert plan.need_text is True


def test_parse_plan_unknown_server_returns_none():
    text = '{"calls": [{"server": "made-up", "query": "x"}], "need_text": false}'
    assert parse_plan(text, TOOLS) is None


def test_parse_plan_drops_blank_query():
    text = '{"calls": [{"server": "ifind-stock", "query": "  "}], "need_text": false}'
    assert parse_plan(text, TOOLS) is None


def test_parse_plan_caps_calls():
    text = (
        '{"calls": ['
        '{"server": "ifind-stock", "query": "a"},'
        '{"server": "ifind-news", "query": "b"},'
        '{"server": "web-search", "query": "c"},'
        '{"server": "ifind-stock", "query": "d"}'
        "]}"
    )
    plan = parse_plan(text, TOOLS)
    assert plan is not None
    assert len(plan.calls) == planner.MAX_CALLS


def test_parse_plan_garbage_returns_none():
    assert parse_plan("我不知道", TOOLS) is None
    assert parse_plan("", TOOLS) is None
    assert parse_plan('{"calls": "not-a-list"}', TOOLS) is not None


def test_to_route_with_calls():
    plan = ExecutionPlan(
        calls=(PlanCall("ifind-stock", "艾艾精工 财务", "ifind-finance-data"),),
        reason="取数",
    )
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


def test_to_route_recall_goes_agent_loop():
    """回溯既往对话只有 Agent 有记忆工具，快路接不住。"""

    route = ExecutionPlan(needs_recall=True).to_route(["get_stock_summary"])
    assert route.kind == AGENT_LOOP
    assert route.reason == "plan:recall"


def test_to_route_recall_wins_over_calls():
    """既要回溯又要取数时交给 Agent，它能同时做两件事。"""

    plan = ExecutionPlan(
        calls=(PlanCall("ifind-stock", "安克创新 行情", "ifind-finance-data"),),
        needs_recall=True,
    )
    assert plan.to_route([]).kind == AGENT_LOOP


def test_needs_retrieval_is_alias_of_need_text():
    plan = ExecutionPlan(need_text=True)
    assert plan.needs_retrieval is True
    assert ExecutionPlan().needs_retrieval is False


def test_parse_plan_reads_needs_recall():
    plan = parse_plan('{"calls": [], "needs_recall": true, "reason": "追问前文"}', TOOLS)
    assert plan is not None
    assert plan.needs_recall is True
    assert plan.needs_retrieval is False


def test_parse_plan_reads_new_retrieval_field():
    plan = parse_plan('{"calls": [], "needs_retrieval": true, "reason": "要新闻"}', TOOLS)
    assert plan is not None
    assert plan.needs_retrieval is True
    assert plan.needs_recall is False


def test_parse_plan_legacy_need_text_still_works():
    """模型偶发沿用旧字段名时不能静默丢档。"""

    plan = parse_plan('{"calls": [], "need_text": true}', TOOLS)
    assert plan is not None
    assert plan.needs_retrieval is True


def test_payload_exposes_both_flags():
    payload = ExecutionPlan(needs_recall=True, need_text=False).payload()
    assert payload["needs_recall"] is True
    assert payload["needs_retrieval"] is False


def test_payload_shape():
    plan = ExecutionPlan(
        calls=(PlanCall("ifind-news", "艾艾精工 最新动态", "ifind-finance-data"),),
        entity="艾艾精工",
    )
    payload = plan.payload()
    assert payload["calls"] == [
        {
            "skill": "ifind-finance-data",
            "server": "ifind-news",
            "query": "艾艾精工 最新动态",
        }
    ]
    assert payload["entity"] == "艾艾精工"


def test_pick_tool_matches_query_by_description():
    """同组两个工具都能吃 query 时，按描述与 query 的字面重合挑，不靠注册顺序。"""

    news = _tool(
        "mcp__ifind-news__search_news", "ifind-news", NEWS, "新闻资讯语义检索"
    )
    notice = _tool(
        "mcp__ifind-news__search_notice", "ifind-news", NEWS, "上市公司公告语义检索"
    )
    group = {notice.definition.name: notice, news.definition.name: news}

    assert _pick_tool(group, "艾艾精工 最近新闻") is news
    assert _pick_tool(group, "艾艾精工 最新公告") is notice


def test_pick_tool_keeps_tool_with_fillable_required_args():
    """新闻类工具必填日期，执行层能补，不能因此在选工具阶段被排除。"""

    news = _tool(
        "mcp__ifind-news__search_news", "ifind-news", NEWS, "新闻资讯语义检索"
    )
    assert _pick_tool({news.definition.name: news}, "艾艾精工 新闻") is news


def test_pick_tool_falls_back_to_first_when_nothing_fits():
    needs_file = _tool("mcp__x__upload", "x", NEEDS_FILE)
    group = {needs_file.definition.name: needs_file}
    assert _pick_tool(group) is needs_file


def test_args_for_fills_date_range_from_schema():
    tool = _tool("mcp__ifind-news__search_news", "ifind-news", NEWS)
    args = ChatFastPathRunner._args_for(tool, "艾艾精工 最新动态")
    assert args is not None
    assert args["query"] == "艾艾精工 最新动态"
    assert args["time_end"] == date.today().isoformat()
    assert args["time_start"] == (date.today() - timedelta(days=30)).isoformat()
    assert args["size"] == 10


def test_args_for_web_search_uses_own_schema():
    """web-search 的参数体系跟 iFinD 完全不同，靠 schema 适配，不写分支。"""

    tool = _tool("mcp__web-search__web_search", "web-search", WEB)
    assert ChatFastPathRunner._args_for(tool, "艾艾精工 控制权变更") == {
        "query": "艾艾精工 控制权变更",
        "count": 6,
        "freshness": "oneMonth",
    }


def test_args_for_query_only_tool():
    tool = _tool("mcp__ifind-stock__get_stock_summary", "ifind-stock", STOCK)
    assert ChatFastPathRunner._args_for(tool, "艾艾精工 财务") == {
        "query": "艾艾精工 财务"
    }


def test_args_for_unfillable_requirement_returns_none():
    tool = _tool("mcp__x__upload", "x", NEEDS_FILE)
    assert ChatFastPathRunner._args_for(tool, "艾艾精工") is None


def test_make_plan_swallows_model_error(monkeypatch):
    def boom(*args: Any, **kwargs: Any):
        raise RuntimeError("model down")

    monkeypatch.setattr(
        planner,
        "get_llm_client",
        lambda: SimpleNamespace(complete=boom),
    )
    plan = asyncio.run(make_plan("分析下艾艾精工", TOOLS, SimpleNamespace()))
    assert plan is None


def test_make_plan_returns_parsed_plan(monkeypatch):
    content = '{"calls": [{"server": "ifind-stock", "query": "艾艾精工 财务"}]}'
    monkeypatch.setattr(
        planner,
        "get_llm_client",
        lambda: SimpleNamespace(
            complete=lambda *a, **k: SimpleNamespace(content=content)
        ),
    )
    monkeypatch.setattr(planner, "build_skill_catalog", lambda *a, **k: "<agent-skills/>")
    plan = asyncio.run(make_plan("艾艾精工今天收盘多少", TOOLS, SimpleNamespace()))
    assert plan is not None
    assert plan.calls[0].server == "ifind-stock"


def test_make_plan_without_tools_returns_none():
    assert asyncio.run(make_plan("分析下艾艾精工", [], SimpleNamespace())) is None
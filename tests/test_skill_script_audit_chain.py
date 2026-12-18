"""Skill+Script 工具走统一审计链：MCP 下线后 web_search 仍进证据链。

覆盖改造点：
- manifest 声明的脚本工具生成 ToolDefinition（source_type=script，provider 透传）
- 定义可注册进 ToolRegistry，并出现在本轮工具集
- 经 AuditedTool → ToolRuntime → EvidenceCollector 写证据（含 web 渠道解析）
- 网络/脚本异常转成 error outcome，不中断主流程
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.budget import Budget
from agent_service.tools.agentscope_tools import create_tools
from agent_service.tools.definitions import ToolDefinition
from agent_service.tools.skill_script_tools import (
    build_skill_script_definitions,
    call_skill_script,
)
from agent_service.tools.tool_registry import ToolRegistry

WEB_SKILL = Path(__file__).resolve().parents[1] / ".cache" / "nacos" / "skills" / "web-search"


def _web_results(count: int = 2) -> dict:
    rows = [
        {
            "title": f"标题{i}",
            "url": f"https://example.com/news/{i}",
            "snippet": f"摘要{i}",
            "published_at": "2026-12-01T00:00:00+00:00",
            "source": "示例财经",
        }
        for i in range(count)
    ]
    payload = {"provider": "google_news", "query": "测试", "count": count, "results": rows}
    payload["raw_text"] = json.dumps(payload, ensure_ascii=False)
    return payload


def _ctx(definition: ToolDefinition, collector: EvidenceCollector):
    registry = ToolRegistry([definition])
    return SimpleNamespace(
        tool_registry=registry,
        allowed_tools=[definition.name],
        skill_paths=[str(WEB_SKILL)],
        collector=collector,
        budget=Budget(timeout_seconds=60.0, max_tools=5, max_models=9, convergence_seconds=50.0),
        runtime=None,
        allowed_permissions=("read", "write"),
        tool_allowed_permissions=("read", "write"),
        annual_year="",
        run=SimpleNamespace(user_id="u1", tenant_id="t1"),
    )


def test_manifest_generates_audited_definition():
    defs = build_skill_script_definitions([str(WEB_SKILL)])
    assert len(defs) == 1
    d = defs[0]
    assert d.name == "web_search"
    assert d.source_type == "script"
    assert d.provider == "web"
    assert d.source_kind == "search"
    assert d.is_read_only is True
    assert d.metadata["function"] == "web_search"
    assert d.metadata["script_path"].endswith("search.py")


@pytest.mark.asyncio
async def test_script_call_writes_web_evidence_through_audited_tool(monkeypatch):
    import agent_service.tools.skill_script_tools as mod

    async def fake_call(definition, args):
        payload = _web_results(2)
        from agent_service.tools.outcome import ToolOutcome

        return ToolOutcome(
            status="ok",
            evidence=payload,
            error_code=None,
            latency_ms=12,
            cached=False,
            query_text=str(args.get("query") or ""),
            upstream_calls=[{"tool": definition.name}],
            raw_text=payload["raw_text"],
        )

    monkeypatch.setattr(mod, "call_skill_script", fake_call)

    definition = build_skill_script_definitions([str(WEB_SKILL)])[0]
    collector = EvidenceCollector(turn=1)
    ctx = _ctx(definition, collector)

    # create_tools 现在应把 script 定义包成 AuditedTool（而非跳过）
    tools = create_tools(ctx)
    assert len(tools) == 1
    chunk = await tools[0].call(query="测试", count=2)

    # 证据写入 collector，且按 web 渠道拆成多条可点击证据（每个来源一条）
    assert collector.records, "脚本调用应写入证据台账"
    web_records = [r for r in collector.records if r.channel == "web"]
    assert len(web_records) == 2, "2 条搜索结果应拆成 2 条证据"
    primary = web_records[0]
    assert primary.evidence is not None
    items = primary.evidence.get("source_items") or []
    assert len(items) == 1
    assert items[0]["url"].startswith("https://example.com/")
    assert primary.evidence.get("source_url")
    # 正文里的引用编号应存在
    assert primary.evidence.get("citation_id")


@pytest.mark.asyncio
async def test_script_exception_becomes_error_outcome(monkeypatch):
    import agent_service.tools.skill_script_tools as mod

    def boom(**kwargs):
        raise RuntimeError("network down")

    # 让脚本加载器返回一个必定抛错的同步函数，验证 call_skill_script 的兜底
    monkeypatch.setattr(mod, "_load_callable", lambda script, func: boom)

    definition = build_skill_script_definitions([str(WEB_SKILL)])[0]
    out = await call_skill_script(definition, {"query": "测试"})
    assert out.status == "error"
    assert out.error_code == "SCRIPT_ERROR"
    assert "network down" in (out.raw_text or "")

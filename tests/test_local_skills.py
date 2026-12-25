import json
import shutil
from types import SimpleNamespace

import pytest

from packages import local_skills, local_tools
from packages.env import ROOT
from agent_service.agents.capability import discover_capabilities


def test_local_catalog(monkeypatch):
    from api_service.api.routes import catalog

    monkeypatch.setenv("WEB_SEARCH_ENABLED", "1")
    monkeypatch.setattr(catalog, "require_principal", lambda request: None)
    rows = catalog.list_tools(None)["items"]
    assert {r["name"] for r in rows} >= {"memory-recall", "web-search"}
    assert all(set(row) == {"name", "kind", "description", "version", "tags", "capabilities"} for row in rows)
    selected = discover_capabilities(SimpleNamespace())
    assert set(selected.tools) >= {"web_search", "memory_search", "knowledge_search", "memory_page",
                                   "session_overview", "conversation_search", "conversation_read"}
    disabled = discover_capabilities(SimpleNamespace(skill_context_enabled=False))
    assert disabled.tools == selected.tools
    assert disabled.skills == [] and disabled.skill_paths == []
    assert all(row["kind"] == "tool" for row in rows)


@pytest.mark.asyncio
async def test_tavily_not_registered_by_default_even_with_a_saved_key(monkeypatch):
    from api_service.api.routes import catalog
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.agents.run_context import build_run_context

    monkeypatch.delenv("WEB_SEARCH_ENABLED", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "fixture-key-not-sent")
    monkeypatch.setattr(catalog, "require_principal", lambda request: None)
    ctx = build_run_context(SimpleNamespace(question="lookup"), SimpleNamespace())
    assert "web_search" not in ctx.allowed_tools
    assert "memory_search" in ctx.allowed_tools
    assert "web-search" not in {r["name"] for r in catalog.list_tools(None)["items"]}
    toolkit = AgentScopeRunner()._toolkit(ctx)
    assert "web_search" not in {s["function"]["name"] for s in await toolkit.get_tool_schemas()}


def test_invalid_duplicate_and_removed_skills(tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "1")
    monkeypatch.setattr(local_tools, "TOOLS", tmp_path)
    src = ROOT / "tool_configs/web-search"
    for name in ("first", "second"):
        shutil.copytree(src, tmp_path / name)
    assert [path.name for path, _ in local_tools.local_tools()] == ["first"]
    (tmp_path / "first/http.json").write_text("bad", "utf8")
    assert [path.name for path, _ in local_tools.local_tools()] == ["second"]
    (tmp_path / "second/http.json").unlink()
    assert not discover_capabilities(None).tools


@pytest.mark.asyncio
async def test_local_worker_invoke(tmp_path, monkeypatch):
    import httpx
    from unittest.mock import AsyncMock
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.agents.run_context import build_run_context
    from agent_service.skills.http import functions

    monkeypatch.setattr(local_tools, "TOOLS", tmp_path / "tools")
    monkeypatch.setattr(local_skills, "SKILLS", tmp_path / "skills")
    demo = tmp_path / "tools" / "demo"
    demo.mkdir(parents=True)
    workflow = tmp_path / "skills" / "demo"
    workflow.mkdir(parents=True)
    config = json.loads((ROOT / "tool_configs/web-search/http.json").read_bytes())
    config["operations"][0].update(name="demo_lookup", service="demo")
    (workflow / "SKILL.md").write_text("""---
name: demo
version: "1"
description: demo lookup
---
Read me""", "utf8")
    (demo / "http.json").write_text(json.dumps(config), "utf8")
    monkeypatch.setenv("SKILL_SERVICES_JSON", json.dumps({"demo": {"url": "https://demo.test",
                                                                 "allow": ["POST /search"]}}))
    ctx = build_run_context(SimpleNamespace(question="lookup"), SimpleNamespace(tool_timeout_seconds=30))
    assert ctx.allowed_tools == ["demo_lookup"] and ctx.allowed_skills == ["demo"]
    toolkit = AgentScopeRunner()._toolkit(ctx)
    assert "demo lookup" in await toolkit.get_skill_instructions()
    mock = AsyncMock(return_value=httpx.Response(200, request=httpx.Request("POST", "https://demo.test"),
                                               json={"results": [{"title": "verified", "url": "https://demo.test"}]}))
    monkeypatch.setattr(httpx.AsyncClient, "request", mock)
    result = [chunk async for chunk in await next(functions(ctx))(query="q")]
    assert "verified" in result[0].content[0].text
    assert mock.call_args.args == ("POST", "https://demo.test/search")


@pytest.mark.parametrize("invalid", ["oversized", "schema", "unauthorized", "symlink"])
def test_reject_invalid_files(tmp_path, monkeypatch, invalid):
    monkeypatch.setattr(local_tools, "TOOLS", tmp_path)
    tool = shutil.copytree(ROOT / "tool_configs/web-search", tmp_path / "web-search")
    config = tool / "http.json"
    if invalid == "oversized":
        config.write_bytes(config.read_bytes() + b" " * (2 * 1024 * 1024))
    elif invalid == "schema":
        obj = json.loads(config.read_text("utf8"))
        obj["operations"][0]["parameters"]["properties"]["user_id"] = {"type": "string"}
        config.write_text(json.dumps(obj), "utf8")
    elif invalid == "unauthorized":
        config.write_text(config.read_text("utf8").replace("/search", "/private"), "utf8")
    else:
        original = type(config).is_symlink
        monkeypatch.setattr(type(config), "is_symlink", lambda path: path == config or original(path))
    assert not discover_capabilities(None).tools

from types import SimpleNamespace

import pytest

from agent_service.tools.loader import ToolLoader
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
    from agent_service.agents.run_context import build_run_context

    monkeypatch.delenv("WEB_SEARCH_ENABLED", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "fixture-key-not-sent")
    monkeypatch.setattr(catalog, "require_principal", lambda request: None)
    ctx = build_run_context(SimpleNamespace(question="lookup"), SimpleNamespace())
    assert "web_search" not in ctx.allowed_tools
    assert "memory_search" in ctx.allowed_tools
    assert "web-search" not in {r["name"] for r in catalog.list_tools(None)["items"]}
    toolkit = await ToolLoader().toolkit(ctx)
    assert "web_search" not in {s["function"]["name"] for s in await toolkit.get_tool_schemas()}

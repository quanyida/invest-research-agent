import json
import shutil
from types import SimpleNamespace

import pytest

from packages import local_skills
from packages.env import ROOT
from agent_service.agents.capability import discover_capabilities


def test_local_catalog(monkeypatch):
    from api_service.api.routes import catalog

    monkeypatch.setattr(catalog, "require_principal", lambda request: None)
    rows = catalog.list_tools(None)["items"]
    assert {r["name"] for r in rows} >= {"memory-recall", "web-search"}
    assert all(set(row) == {"name", "kind", "description", "version", "tags", "capabilities"} for row in rows)
    selected = discover_capabilities(SimpleNamespace())
    assert set(selected.tools) >= {"web_search", "memory_search", "knowledge_search", "memory_page",
                                   "session_overview", "conversation_search", "conversation_read"}
    assert not discover_capabilities(SimpleNamespace(skill_context_enabled=False)).tools


def test_invalid_duplicate_and_removed_skills(tmp_path, monkeypatch):
    monkeypatch.setattr(local_skills, "SKILLS", tmp_path)
    src = ROOT / "skills/web-search"
    for name in ("first", "second"):
        path = shutil.copytree(src, tmp_path / name)
        md = path / "SKILL.md"
        md.write_text(md.read_text("utf8").replace("name: web-search", "name: " + name), "utf8")
    assert discover_capabilities(None).skills == ["first"]
    (tmp_path / "first/http.json").write_text("bad", "utf8")
    assert discover_capabilities(None).skills == ["second"]
    (tmp_path / "second/http.json").unlink()
    assert not discover_capabilities(None).tools


@pytest.mark.asyncio
async def test_local_worker_invoke(tmp_path, monkeypatch):
    import httpx
    from unittest.mock import AsyncMock
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.agents.run_context import build_run_context
    from agent_service.skills.http import functions

    monkeypatch.setattr(local_skills, "SKILLS", tmp_path)
    demo = tmp_path / "demo"
    demo.mkdir()
    config = json.loads((ROOT / "skills/web-search/http.json").read_bytes())
    config["operations"][0].update(name="demo_lookup", service="demo")
    (demo / "SKILL.md").write_text("""---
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


@pytest.mark.parametrize("invalid", ["oversized", "metadata", "unauthorized", "symlink"])
def test_reject_invalid_files(tmp_path, monkeypatch, invalid):
    monkeypatch.setattr(local_skills, "SKILLS", tmp_path)
    skill = shutil.copytree(ROOT / "skills/web-search", tmp_path / "web-search")
    md = skill / "SKILL.md"
    config = skill / "http.json"
    if invalid == "oversized":
        md.write_bytes(md.read_bytes() + b" " * (2 * 1024 * 1024))
    elif invalid == "metadata":
        md.write_text(md.read_text("utf8").replace("name: web-search", "name: other"), "utf8")
    elif invalid == "unauthorized":
        config.write_text(config.read_text("utf8").replace("/search", "/private"), "utf8")
    else:
        original = type(md).is_symlink
        monkeypatch.setattr(type(md), "is_symlink", lambda path: path == md or original(path))
    assert not discover_capabilities(None).tools

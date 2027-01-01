import json
from copy import deepcopy
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.model import OpenAIChatModel

from agent_service.agents.run_context import build_run_context
from agent_service.tools.loader import ToolLoader
from agent_service.tools.tool.context import history as sample_module
from packages import tool_manifest as manifest

FIXTURE = Path(__file__).parent / "fixtures/tool_schemas_cd2e066.json"


@pytest.fixture
def edit_registry(tmp_path, monkeypatch):
    cfg = yaml.safe_load(manifest.REGISTRY.read_text("utf8"))
    copytree(manifest.REGISTRY.parent / "skill", tmp_path / "skill")
    path = tmp_path / "registry.yaml"
    monkeypatch.setattr(manifest, "REGISTRY", path)

    def save():
        path.write_text(yaml.safe_dump(cfg, allow_unicode=True), "utf8")
        return ToolLoader(path)
    return cfg, save


def run_ctx(root, **kwargs):
    return build_run_context(
        SimpleNamespace(user_id="user", tenant_id="tenant", conversation_id="cid",
                        run_type=kwargs.pop("run_type", "chat")),
        SimpleNamespace(memory_service_url="http://memory", api_service_url="http://api",
                        file_workspace_root=str(root), **kwargs),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["chat", "research"])
async def test_real_agent_wire_matches_pre_migration_schemas(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "1")
    monkeypatch.delenv("AKTOOLS_MCP_URL", raising=False)
    ctx = run_ctx(tmp_path, run_type=mode)
    agent = Agent(name="probe", system_prompt="BASE",
                  model=OpenAIChatModel(credential=OpenAICredential(api_key="fixture"), model="fixture"),
                  toolkit=await ToolLoader().toolkit(ctx))
    wire = await agent._prepare_model_input()
    schemas = {row["function"]["name"]: row["function"]["parameters"] for row in wire["tools"]}
    calculation = schemas.pop("calculate_evidence")
    assert calculation["required"] == ["operation", "inputs"]
    assert calculation["additionalProperties"] is False
    historical = json.loads(FIXTURE.read_text("utf8"))
    retired = {"download_file", "grep", "read_file", "list_files"}
    assert retired <= historical.keys()
    assert retired.isdisjoint(schemas)
    assert schemas == {k: v for k, v in historical.items() if k not in retired}
    assert wire["messages"][0].get_text_content() == "BASE"
    assert set(ctx.allowed_tools) == schemas.keys() | {"calculate_evidence"}


@pytest.mark.parametrize(("mutation", "expected"), [
    (lambda cfg: cfg["tools"][0].pop("input_schema"), "input_schema"),
    (lambda cfg: cfg["tools"][0]["implementation"].update(module="agent_service.tools.tool.missing"), "missing"),
    (lambda cfg: cfg["tools"][0]["implementation"].update(function="missing"), "missing"),
    (lambda cfg: cfg["tools"][0]["input_schema"].update(type="bad"), "bad"),
    (lambda cfg: cfg["tools"][0]["input_schema"]["properties"].update(user_id={"type": "string"}), "identity"),
    (lambda cfg: cfg["tools"].append(cfg["tools"][0]), "duplicate"),
    (lambda cfg: cfg["tools"][0].update(type="skill"), "name/type"),
    (lambda cfg: cfg["tools"][0]["execution"].update(timeout_seconds=-1), "timeout"),
    (lambda cfg: cfg["tools"][0]["execution"].update(retry=2), "retry"),
    (lambda cfg: cfg["tools"][0]["operation"].update(path="/admin"), "not authorized"),
])
def test_validation_fails_with_tool_and_reason(edit_registry, mutation, expected):
    cfg, save = edit_registry
    mutation(cfg)
    with pytest.raises(manifest.RegistryError, match=expected) as exc:
        save().load()
    assert "tools[search_conversation_messages]" in str(exc.value)


@pytest.mark.parametrize("text", ["version: [", "version: 1\nversion: 1\n", "!!python/object:subprocess.Popen {}"])
def test_invalid_or_unsafe_yaml_is_rejected(tmp_path, text):
    path = tmp_path / "registry.yaml"
    path.write_text(text, "utf8")
    with pytest.raises(manifest.RegistryError, match="invalid YAML"):
        ToolLoader(path).load()


@pytest.mark.asyncio
async def test_disable_and_internal_do_not_leak_into_toolkit(edit_registry, tmp_path):
    cfg, save = edit_registry
    calculation = next(spec for spec in cfg["tools"] if spec["name"] == "calculate_evidence")
    calculation["enabled"] = False
    spec = deepcopy(calculation)
    spec.update(name="internal_only", enabled=True, exposure={"llm": False, "internal": True})
    cfg["tools"].append(spec)
    loader = save()
    ctx = run_ctx(tmp_path)
    toolkit = await loader.toolkit(ctx)
    names = {row["function"]["name"] for row in await toolkit.get_tool_schemas()}
    assert "search_conversation_messages" in names
    assert {"calculate_evidence", "internal_only", "download_file", "grep", "read_file", "list_files"}.isdisjoint(
        names | set(ctx.allowed_tools)
    )
    assert [row[0]["name"] for row in loader.load().get_internal_tools()] == ["internal_only"]


@pytest.mark.asyncio
async def test_new_configured_python_tool_binds_each_run_without_runtime_import(edit_registry, tmp_path, monkeypatch):
    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk

    async def sample(ctx, /, **kwargs):
        return ToolChunk(content=[TextBlock(text=f"{ctx.run.user_id}:{kwargs['ticker']}")],
                         state=ToolResultState.SUCCESS)

    monkeypatch.setattr(sample_module, "sample", sample, raising=False)
    cfg, save = edit_registry
    example = dict(name="sample_financial_data", type="tool", enabled=True, category="akshare",
                   description="Example",
                   input_schema={"type": "object", "properties": {"ticker": {"type": "string"}},
                                 "required": ["ticker"], "additionalProperties": False},
                   implementation={"module": sample_module.__name__, "function": "sample"},
                   execution={"timeout_seconds": 2, "retry": 0},
                   exposure={"llm": True, "internal": False})
    cfg["tools"].append(example)
    loader = save()
    for user in ("alice", "bob"):
        ctx = run_ctx(tmp_path)
        ctx.run.user_id = user
        toolkit = await loader.toolkit(ctx)
        tool = next(tool for tool in loader.python_tools(ctx) if tool.name == example["name"])
        assert example["name"] in {s["function"]["name"] for s in await toolkit.get_tool_schemas()}
        result = await tool.call(ticker="688155")
        assert result.content[0].text == f"{user}:688155"
        assert (await tool.call(ticker="688155", user_id="other")).content[0].text == "INVALID_ARGUMENTS"


@pytest.mark.asyncio
async def test_mcp_disable_respected_without_connection(edit_registry, tmp_path, monkeypatch):
    from agentscope.mcp import MCPClient
    cfg, save = edit_registry
    cfg["mcp"][0]["enabled"] = False
    spec = AsyncMock()
    monkeypatch.setenv("AKTOOLS_MCP_URL", "http://127.0.0.1:8080/mcp")
    monkeypatch.setattr(MCPClient, "list_tools", spec)
    toolkit = await save().toolkit(run_ctx(tmp_path))
    assert not any(row["function"]["name"].startswith("mcp__aktools__")
                   for row in await toolkit.get_tool_schemas())
    spec.assert_not_called()

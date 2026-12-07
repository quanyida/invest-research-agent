import asyncio
import json
from types import SimpleNamespace

import mcp.types as mcp_types
import pytest

from agentscope.agent import Agent
from agentscope.event import ReplyEndEvent
from agentscope.message import Msg, TextBlock, ToolCallBlock, ToolResultState, UserMsg
from agentscope.model import ChatResponse
from agentscope.tool import MCPTool, ToolChunk, Toolkit

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.budget import Budget, BudgetExceeded
from agent_service.agents.capability import (
    discover_agentscope_tools,
    discover_capabilities,
)
from agent_service.agents.context import build_agent_system_prompt
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.domain.events import EventBridge
from agent_service.mcp import manager as mcp_manager_module
from agent_service.mcp.manager import (
    MCPManager,
    MCPServerConfig,
    definition_from_mcp_tool,
    get_mcp_manager,
    reset_mcp_manager,
)
from agent_service.skills.registry import SkillRegistry
from agent_service.tools.agentscope_tools import AuditedTool, create_tools
from agent_service.tools.definitions import (
    ToolDefinition,
    normalize_parameters_schema,
)
from agent_service.tools.outcome import ToolOutcome
from agent_service.tools.runtime import ToolRuntime
from agent_service.tools.tool_registry import (
    ToolConflict,
    ToolRegistry,
)


def _outcome(text: str = "ok", status: str = "ok") -> ToolOutcome:
    return ToolOutcome(
        status=status,
        evidence={"raw_text": text, "facts": []},
        error_code=None if status == "ok" else status.upper(),
        latency_ms=1,
        cached=False,
        query_text="q",
        upstream_calls=[],
    )


def _spec(name: str = "web.search", provider: str = "web") -> ToolDefinition:
    return ToolDefinition(
        tool_id=f"mcp:{provider}:search",
        name=name,
        description="test search",
        parameters_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
        },
        source_type="mcp",
        source_id=provider,
        provider=provider,
        source_kind="search",
        source_kind_label="网页搜索结果",
        metadata={"agent_name": name.replace(".", "_")},
    )
def _definition(
    *,
    name: str = "test.echo",
    permission: str = "read",
    timeout: float = 5.0,
    enabled: bool = True,
) -> ToolDefinition:
    return ToolDefinition(
        tool_id=f"builtin:test:{name}",
        name=name,
        description="echo a number",
        parameters_schema={
            "type": "object",
            "properties": {"x": {"type": "integer"}},
            "required": ["x"],
        },
        source_type="builtin",
        source_id="test",
        permission=permission,
        timeout_seconds=timeout,
        enabled=enabled,
        provider="test",
    )


def _runtime_ctx(
    allowed: list[str] | None = None,
    permissions: list[str] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        allowed_tools=allowed,
        allowed_permissions=permissions or [],
        settings=SimpleNamespace(tool_timeout_seconds=5.0),
    )


def _mcp_tool(
    *,
    server: str = "demo",
    upstream: str = "calc.add",
    description: str = "add two numbers",
    schema: dict | None = None,
    read_only: bool = True,
    text: str = "sum=3",
    state: ToolResultState = ToolResultState.SUCCESS,
) -> MCPTool:
    spec = mcp_types.Tool(
        name=upstream,
        description=description,
        inputSchema=schema
        or {
            "type": "object",
            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
            "required": ["a", "b"],
        },
        annotations=None,
    )
    tool = MCPTool(server, spec, session=object())
    tool.is_read_only = read_only

    async def call(**kwargs):
        return ToolChunk(content=[TextBlock(text=text)], state=state)

    tool.call = call
    return tool


def test_normalize_parameters_schema_fills_object_defaults():
    assert normalize_parameters_schema(None) == {
        "type": "object",
        "properties": {},
        "required": [],
    }
    assert normalize_parameters_schema({"properties": {"q": {}}})["type"] == "object"
    assert normalize_parameters_schema({"properties": {"q": {}}})["required"] == []


def test_registry_registers_and_resolves_agent_name():
    registry = ToolRegistry()
    definition = registry.register(_spec())

    assert registry.get("web.search") is definition
    assert registry.get("web_search") is definition
    assert registry.agent_names() == ["web_search"]


def test_registry_rejects_agent_name_conflicts():
    registry = ToolRegistry()
    registry.register(_definition(name="a.b"))

    with pytest.raises(ToolConflict):
        registry.register(_definition(name="a_b"))


def test_registry_enable_disable_and_unregister_source():
    registry = ToolRegistry([_definition()])

    registry.set_enabled("test.echo", False)
    assert registry.list() == []
    assert registry.list(enabled_only=False)[0].name == "test.echo"

    registry.set_enabled("test.echo", True)
    assert [item.name for item in registry.list()] == ["test.echo"]
    assert registry.unregister_source("builtin", "test") == 1
    assert registry.names() == []


def test_registry_catalog_respects_character_budget():
    registry = ToolRegistry([_definition(name="a.one"), _definition(name="a.two")])
    text = registry.render_catalog(max_chars=60)

    assert len(text.splitlines()) == 1


def test_definition_from_mcp_tool_maps_schema_and_permission():
    tool = _mcp_tool(read_only=True)
    definition = definition_from_mcp_tool(tool, server="demo", timeout_seconds=8)

    assert definition.tool_id == "mcp:demo:calc.add"
    assert definition.name == tool.name
    assert definition.source_type == "mcp"
    assert definition.provider == "mcp"
    assert definition.source_kind == "external"
    assert definition.permission == "read"
    assert definition.timeout_seconds == 8
    assert definition.parameters_schema["type"] == "object"
    assert definition.parameters_schema["properties"]
    assert "demo" not in definition.description


def test_definition_from_mcp_tool_marks_non_read_only_as_write():
    definition = definition_from_mcp_tool(
        _mcp_tool(read_only=False), server="demo"
    )

    assert definition.permission == "write"
    assert definition.is_read_only is False


def test_definition_from_mcp_tool_rejects_missing_name():
    broken = SimpleNamespace(name="", description="x", input_schema=None)

    with pytest.raises(ValueError):
        definition_from_mcp_tool(broken, server="demo")


def test_server_config_public_payload_hides_credentials():
    config = MCPServerConfig(
        name="demo",
        url="https://secret.example/mcp",
        headers={"Authorization": "Bearer TOPSECRET"},
        command="python",
        env={"API_KEY": "TOPSECRET"},
    )

    payload = json.dumps(config.public_payload(), ensure_ascii=False)

    assert "secret.example" not in payload
    assert "TOPSECRET" not in payload
    assert payload.find("TOPSECRET") == -1


class _FakeMCPClient:
    instances: list["_FakeMCPClient"] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.connected = False
        self.closed = False
        self.tools = list(type(self).tools)
        type(self).instances.append(self)

    async def connect(self) -> None:
        if type(self).fail_connect:
            raise RuntimeError("boom")
        self.connected = True

    async def list_tools(self):
        return list(self.tools)

    async def close(self, ignore_errors: bool = True) -> None:
        self.closed = True


def _install_fake_mcp_client(monkeypatch) -> type[_FakeMCPClient]:
    _FakeMCPClient.instances = []
    _FakeMCPClient.tools = []
    _FakeMCPClient.fail_connect = False
    monkeypatch.setattr(mcp_manager_module, "MCPClient", _FakeMCPClient)
    return _FakeMCPClient


def test_mcp_manager_connects_discovers_and_stops(monkeypatch):
    fake = _install_fake_mcp_client(monkeypatch)
    fake.tools = [_mcp_tool()]
    manager = MCPManager(
        [
            MCPServerConfig(
                name="demo",
                url="https://secret.example/mcp",
                headers={"Authorization": "Bearer TOPSECRET"},
                timeout_seconds=5,
            )
        ]
    )
    registry = ToolRegistry()

    async def run():
        await manager.start(registry)
        assert manager.is_connected("demo")
        definition = registry.get("mcp__demo__calcxadd")
        assert definition is not None
        assert definition.source_type == "mcp"
        status = manager.status()
        assert status[0]["connected"] is True
        assert status[0]["tools"] == 1
        assert "TOPSECRET" not in json.dumps(status, ensure_ascii=False)
        await manager.stop(registry)

    asyncio.run(run())

    assert manager.is_connected("demo") is False
    assert registry.get("mcp__demo__calcxadd") is None
    assert fake.instances[0].connected is True
    assert fake.instances[0].closed is True


def test_mcp_manager_connect_failure_does_not_raise(monkeypatch):
    fake = _install_fake_mcp_client(monkeypatch)
    fake.fail_connect = True
    manager = MCPManager([MCPServerConfig(name="demo", url="https://x.example")])
    registry = ToolRegistry()

    asyncio.run(manager.start(registry))

    assert manager.is_connected("demo") is False
    assert registry.names() == []


def test_mcp_manager_call_returns_unified_outcome(monkeypatch):
    _install_fake_mcp_client(monkeypatch)
    tool = _mcp_tool(text="sum=7")
    manager = MCPManager([MCPServerConfig(name="demo", url="https://x.example")])
    manager._tools[tool.name] = ("demo", tool)

    outcome = asyncio.run(manager.call(tool.name, {"a": 3, "b": 4}))

    assert outcome.status == "ok"
    assert outcome.evidence["raw_text"] == "sum=7"
    assert outcome.evidence["server"] == "demo"
    assert outcome.evidence["upstream_tool"] == "calc.add"
    assert outcome.upstream_calls == [tool.name]

def test_mcp_manager_call_treats_running_final_chunk_as_success(monkeypatch):
    _install_fake_mcp_client(monkeypatch)
    tool = _mcp_tool(text="sum=7", state=ToolResultState.RUNNING)
    manager = MCPManager([MCPServerConfig(name="demo", url="https://x.example")])
    manager._tools[tool.name] = ("demo", tool)

    outcome = asyncio.run(manager.call(tool.name, {"a": 3, "b": 4}))

    assert outcome.status == "ok"
    assert outcome.error_code is None
    assert outcome.evidence["raw_text"] == "sum=7"


def test_mcp_manager_call_converts_error_state(monkeypatch):
    _install_fake_mcp_client(monkeypatch)
    tool = _mcp_tool(text="bad", state=ToolResultState.ERROR)
    manager = MCPManager([MCPServerConfig(name="demo", url="https://x.example")])
    manager._tools[tool.name] = ("demo", tool)

    outcome = asyncio.run(manager.call(tool.name, {"a": 1, "b": 2}))

    assert outcome.status == "error"
    assert outcome.error_code == "ERROR"


def test_mcp_manager_call_consumes_async_generator(monkeypatch):
    _install_fake_mcp_client(monkeypatch)
    tool = _mcp_tool()

    async def stream(**kwargs):
        yield ToolChunk(content=[TextBlock(text="partial")], state=ToolResultState.SUCCESS)
        yield ToolChunk(content=[TextBlock(text="final")], state=ToolResultState.SUCCESS)

    tool.call = stream
    manager = MCPManager([MCPServerConfig(name="demo", url="https://x.example")])
    manager._tools[tool.name] = ("demo", tool)

    outcome = asyncio.run(manager.call(tool.name, {}))

    assert outcome.status == "ok"
    assert outcome.evidence["raw_text"] == "final"


def test_mcp_manager_call_unknown_tool_raises():
    manager = MCPManager()

    with pytest.raises(LookupError):
        asyncio.run(manager.call("missing", {}))


def test_mcp_manager_refresh_replaces_discovered_tools(monkeypatch):
    fake = _install_fake_mcp_client(monkeypatch)
    first = _mcp_tool(upstream="calc.add")
    second = _mcp_tool(upstream="calc.mul")
    fake.tools = [first]
    manager = MCPManager([MCPServerConfig(name="demo", url="https://x.example")])
    registry = ToolRegistry()

    async def run():
        await manager.start(registry)
        assert registry.get(first.name) is not None
        fake.instances[0].tools = [second]
        assert await manager.refresh("demo", registry) == 1
        await manager.stop(registry)

    asyncio.run(run())

    assert registry.get(first.name) is None


def test_from_settings_never_loads_builtin_servers():
    disabled = SimpleNamespace(
        mcp_enabled=False,
        mcp_servers_json=json.dumps([{"name": "demo", "url": "https://x.example"}]),
    )
    enabled = SimpleNamespace(
        mcp_enabled=True,
        mcp_servers_json=json.dumps([{"name": "demo", "url": "https://x.example"}]),
        tool_timeout_seconds=6,
        mcp_connect_timeout_seconds=2,
    )

    assert MCPManager.from_settings(disabled).configs() == []
    assert MCPManager.from_settings(enabled).configs() == []


def test_mcp_manager_singleton_can_be_reset():
    reset_mcp_manager(None)
    first = get_mcp_manager(SimpleNamespace(mcp_enabled=False, mcp_servers_json=""))
    second = get_mcp_manager(SimpleNamespace(mcp_enabled=False, mcp_servers_json=""))
    try:
        assert first is second
    finally:
        reset_mcp_manager(None)


def test_runtime_authorizes_allowed_tools():
    runtime = ToolRuntime()
    definition = _definition()

    asyncio.run(runtime.execute(definition, {"x": 1}, _runtime_ctx(["test.echo"]), lambda args: _outcome()))

    denied = asyncio.run(
        runtime.execute(definition, {"x": 1}, _runtime_ctx(["other.tool"]), lambda args: _outcome())
    )
    assert denied.success is False
    assert denied.error_code == "TOOL_FORBIDDEN"


def test_runtime_rejects_disabled_tool():
    runtime = ToolRuntime()
    definition = _definition(enabled=False)
    result = asyncio.run(
        runtime.execute(definition, {"x": 1}, _runtime_ctx(["test.echo"]), lambda args: _outcome())
    )

    assert result.error_code == "TOOL_DISABLED"


def test_runtime_requires_write_permission_for_side_effect_tools():
    runtime = ToolRuntime()
    definition = _definition(permission="write")

    denied = asyncio.run(
        runtime.execute(definition, {"x": 1}, _runtime_ctx(["test.echo"]), lambda args: _outcome())
    )
    allowed = asyncio.run(
        runtime.execute(
            definition,
            {"x": 1},
            _runtime_ctx(["test.echo"], ["write"]),
            lambda args: _outcome(),
        )
    )

    assert denied.error_code == "TOOL_PERMISSION_REQUIRED"
    assert allowed.success is True


def test_runtime_validates_json_schema():
    runtime = ToolRuntime()
    result = asyncio.run(
        runtime.execute(_definition(), {}, _runtime_ctx(["test.echo"]), lambda args: _outcome())
    )

    assert result.success is False
    assert result.error_code == "BAD_REQUEST"


def test_runtime_blocks_prototype_pollution_keys():
    runtime = ToolRuntime()
    result = asyncio.run(
        runtime.execute(
            _definition(),
            {"x": 1, "__proto__": {}},
            _runtime_ctx(["test.echo"]),
            lambda args: _outcome(),
        )
    )

    assert result.error_code == "BAD_REQUEST"


def test_runtime_times_out_and_captures_exceptions():
    runtime = ToolRuntime()

    async def slow(args):
        await asyncio.sleep(0.5)
        return _outcome()

    timed_out = asyncio.run(
        runtime.execute(
            _definition(timeout=0.1),
            {"x": 1},
            _runtime_ctx(["test.echo"]),
            slow,
        )
    )

    def boom(args):
        raise RuntimeError("kaboom")

    failed = asyncio.run(
        runtime.execute(_definition(), {"x": 1}, _runtime_ctx(["test.echo"]), boom)
    )

    assert timed_out.error_code == "TOOL_TIMEOUT"
    assert failed.error_code == "TOOL_ERROR"
    assert "RuntimeError" in (failed.error or "")


def test_runtime_accepts_async_executor_and_uniform_result():
    runtime = ToolRuntime()

    async def executor(args):
        return _outcome(f"echo={args['x']}")

    result = asyncio.run(
        runtime.execute(_definition(), {"x": 4}, _runtime_ctx(["test.echo"]), executor)
    )

    assert result.success is True
    assert result.data["raw_text"] == "echo=4"
    assert result.source["source_type"] == "builtin"
    assert result.metadata["tool_id"] == "builtin:test:test.echo"


def test_runtime_propagates_cancellation():
    runtime = ToolRuntime()

    async def slow(args):
        await asyncio.sleep(5)
        return _outcome()

    async def run():
        task = asyncio.create_task(
            runtime.execute(
                _definition(timeout=30),
                {"x": 1},
                _runtime_ctx(["test.echo"]),
                slow,
            )
        )
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())


def _write_skill(root, name: str, description: str, *, enabled: bool = True) -> None:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        "metadata:\n"
        "  version: '2.0'\n"
        "  tags: [stock, finance]\n"
        "  tools: [demo.add]\n"
        f"  enabled: {'true' if enabled else 'false'}\n"
        "---\n"
        f"# {name}\n正文 {name}\n",
        encoding="utf-8",
    )


def test_skill_registry_discovers_metadata_and_loads_body(tmp_path):
    _write_skill(tmp_path, "alpha", "股票财报分析")
    _write_skill(tmp_path, "beta", "宏观利率研究")
    _write_skill(tmp_path, "hidden", "停用技能", enabled=False)
    registry = SkillRegistry(tmp_path)

    assert registry.names() == ["alpha", "beta"]
    assert registry.require("alpha").version == "2.0"
    assert registry.require("alpha").tags == ("stock", "finance")
    assert "正文 alpha" in registry.load("alpha")
    assert registry.get("hidden") is not None
    assert "hidden" in registry.names(enabled_only=False)


def test_skill_registry_selects_by_question_and_tool_dependency(tmp_path):
    _write_skill(tmp_path, "alpha", "股票财报分析")
    _write_skill(tmp_path, "beta", "宏观利率研究")
    registry = SkillRegistry(tmp_path)

    by_question = registry.select("分析股票财报", max_items=1)
    by_tool = registry.select("随便问问", tool_names=["demo.add"], max_items=1)

    assert [item.name for item in by_question] == ["alpha"]
    assert [item.name for item in by_tool] == ["alpha"]


def test_skill_registry_handles_empty_and_bad_skills(tmp_path):
    folder = tmp_path / "broken"
    folder.mkdir()
    (folder / "SKILL.md").write_text("no front matter", encoding="utf-8")

    registry = SkillRegistry(tmp_path)

    assert registry.names() == []
    assert registry.select("anything") == []


def test_capability_selection_prefers_matching_mcp_tool(monkeypatch, tmp_path):
    _write_skill(tmp_path, "alpha", "股票财报分析")
    skill_registry = SkillRegistry(tmp_path)
    monkeypatch.setattr(
        "agent_service.skills.registry.get_skill_registry", lambda: skill_registry
    )
    registry = ToolRegistry()
    registry.register(definition_from_mcp_tool(_mcp_tool(), server="demo"))
    registry.register(definition_from_mcp_tool(_mcp_tool(upstream="weather.forecast", description="weather forecast"), server="weather"))
    settings = SimpleNamespace(
        skill_context_enabled=True,
        skill_context_max_items=1,
        skill_context_max_chars=1200,
    )

    selection = discover_capabilities("帮我查 demo 的 add 工具", settings, registry=registry)

    assert selection.tools[0] in {item.name for item in registry.list() if item.source_type == "mcp"}
    assert selection.skills == ["alpha"]


def test_capability_selection_carries_no_tool_catalog():
    """工具目录只由 Toolkit 提供，选择结果不再带目录文本。"""

    registry = ToolRegistry([definition_from_mcp_tool(_mcp_tool(), server="demo")])
    settings = SimpleNamespace(skill_context_enabled=False)

    selection = discover_capabilities("查询宁德时代财报", settings, registry=registry)

    assert selection.tools
    assert not hasattr(selection, "tool_catalog")

def test_discover_tools_returns_all_when_question_empty():
    registry = ToolRegistry([_definition()])

    assert discover_agentscope_tools("", SimpleNamespace(), registry=registry) == ["test.echo"]


def test_system_prompt_has_no_skill_section_and_no_tool_catalog():
    """Skill 目录与工具目录都由 AgentScope Toolkit 注入，提示词不得重复。"""

    ctx = SimpleNamespace(
        turn=1,
        allowed_tools=["mcp__demo__calcxadd"],
        settings=SimpleNamespace(raw_passthrough=False),
        skill_paths=["/tmp/skills/alpha"],
        tool_context_block="- mcp__demo__calcxadd [mcp]：add two numbers",
    )

    prompt = build_agent_system_prompt(ctx)

    # AgentScope 会在 system prompt 末尾追加 <agent-skills> 并注册 Skill 查看器
    assert "【Skill】" not in prompt
    assert "skill_viewer" not in prompt
    assert "agent-skills" not in prompt
    # 工具目录由 Toolkit 提供，系统提示词里不得再罗列工具名或描述
    assert "【工具】" not in prompt
    assert "mcp__demo__calcxadd" not in prompt
    assert "add two numbers" not in prompt


class _FakeMCPCallManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def call(self, name: str, args: dict) -> ToolOutcome:
        self.calls.append((name, args))
        return _outcome("sum=9")


def test_create_tools_wraps_mcp_tools_with_untrusted_notice():
    registry = ToolRegistry([definition_from_mcp_tool(_mcp_tool(), server="demo")])
    definition = registry.list()[0]
    ctx = SimpleNamespace(
        allowed_tools=[definition.name],
        allowed_permissions=["read"],
        settings=SimpleNamespace(tool_timeout_seconds=5),
        collector=EvidenceCollector(turn=1),
        budget=Budget(timeout_seconds=60),
        runtime=ToolRuntime(default_timeout=5),
        run=SimpleNamespace(tenant_id="tenant-a", user_id="user-a"),
        tool_registry=registry,
    )
    manager = _FakeMCPCallManager()
    reset_mcp_manager(manager)
    try:
        tools = create_tools(ctx)
        assert len(tools) == 1
        tool = tools[0]
        assert "不可信数据" in tool.description
        chunk = asyncio.run(tool.call(a=4, b=5))
    finally:
        reset_mcp_manager(None)

    assert chunk.state == ToolResultState.SUCCESS
    assert manager.calls == [(definition.name, {"a": 4, "b": 5})]
    record = ctx.collector.records[0]
    assert record.source_type == "mcp"
    assert record.tool_id == "mcp:demo:calc.add"
    assert record.channel == "mcp"
    assert record.source_kind_label == "MCP 工具"


def test_audited_tool_records_mcp_outcome_with_string_upstreams():
    registry = ToolRegistry([definition_from_mcp_tool(_mcp_tool(), server="demo")])
    definition = registry.list()[0]
    ctx = SimpleNamespace(
        allowed_tools=[definition.name],
        allowed_permissions=["read"],
        settings=SimpleNamespace(tool_timeout_seconds=5),
        collector=EvidenceCollector(turn=1),
        budget=Budget(timeout_seconds=60),
        runtime=ToolRuntime(default_timeout=5),
        run=SimpleNamespace(tenant_id="tenant-a", user_id="user-a"),
    )
    outcome = ToolOutcome(
        status="ok",
        evidence={"raw_text": "sum=9", "facts": []},
        error_code=None,
        latency_ms=1,
        cached=False,
        query_text="q",
        upstream_calls=[definition.name],
    )
    tool = AuditedTool(ctx, lambda args: outcome, definition=definition)

    chunk = asyncio.run(tool.call(a=4, b=5))

    assert chunk.state == ToolResultState.SUCCESS
    record = ctx.collector.records[0]
    assert record.status == "ok"
    assert record.upstreams == [definition.name]

def test_audited_tool_uses_runtime_latency_when_outcome_omits_it():
    registry = ToolRegistry([definition_from_mcp_tool(_mcp_tool(), server="demo")])
    definition = registry.list()[0]
    ctx = SimpleNamespace(
        allowed_tools=[definition.name],
        allowed_permissions=["read"],
        settings=SimpleNamespace(tool_timeout_seconds=5),
        collector=EvidenceCollector(turn=1),
        budget=Budget(timeout_seconds=60),
        runtime=ToolRuntime(default_timeout=5),
        run=SimpleNamespace(tenant_id="tenant-a", user_id="user-a"),
    )
    outcome = ToolOutcome(
        status="ok",
        evidence={"raw_text": "sum=9", "facts": []},
        error_code=None,
        latency_ms=0,
        cached=False,
        query_text="q",
        upstream_calls=[],
    )

    async def executor(args):
        await asyncio.sleep(0.02)
        return outcome

    tool = AuditedTool(ctx, executor, definition=definition)

    chunk = asyncio.run(tool.call(a=4, b=5))

    assert chunk.state == ToolResultState.SUCCESS
    record = ctx.collector.records[0]
    assert record.latency_ms >= 10

def test_transport_error_records_event_source_fields():
    registry = ToolRegistry([definition_from_mcp_tool(_mcp_tool(), server="demo")])
    definition = registry.list()[0]
    collector = EvidenceCollector(turn=1)
    record = collector.add_outcome(
        definition.name,
        {"a": 1, "b": 2},
        _outcome("sum=3"),
        channel=definition.channel,
        source_type=definition.source_type,
        tool_id=definition.tool_id,
        source_kind=definition.source_kind,
        source_kind_label=definition.source_kind_label,
    )
    bridge = EventBridge(collector, Budget(timeout_seconds=60), registry)

    events = dict(bridge.record_events(record))

    assert events["tool_start"]["source_type"] == "mcp"
    assert events["tool_start"]["tool_id"] == "mcp:demo:calc.add"
    assert events["tool_end"]["source_kind_label"] == "MCP 工具"
    assert events["tool_end"]["duration_ms"] == record.latency_ms


def test_audited_tool_permission_check_follows_runtime():
    definition = definition_from_mcp_tool(_mcp_tool(), server="demo")
    ctx = SimpleNamespace(
        allowed_tools=[definition.name],
        allowed_permissions=[],
        settings=SimpleNamespace(tool_timeout_seconds=5),
    )
    tool = AuditedTool(ctx, lambda args: _outcome(), definition=definition)

    allowed = asyncio.run(tool.check_permissions({}, None))
    ctx.allowed_tools = ["other.tool"]
    denied = asyncio.run(tool.check_permissions({}, None))

    assert allowed.behavior.value == "allow"
    assert denied.behavior.value == "deny"


def test_runtime_isolates_tenant_tool_surfaces():
    runtime = ToolRuntime()
    definition = _definition()
    tenant_a = _runtime_ctx(["test.echo"])
    tenant_b = _runtime_ctx(["other.tool"])

    allowed = asyncio.run(
        runtime.execute(definition, {"x": 1}, tenant_a, lambda args: _outcome())
    )
    hidden = asyncio.run(
        runtime.execute(definition, {"x": 1}, tenant_b, lambda args: _outcome())
    )

    assert allowed.success is True
    assert hidden.error_code == "TOOL_FORBIDDEN"


class _TwoRoundModel:
    model = "fake-two-round"
    stream = False
    context_size = 1_000_000
    formatter = SimpleNamespace(supported_input_media_types=set())

    def __init__(self) -> None:
        self.calls = 0

    async def count_tokens(self, messages, tools=None):
        return 1

    async def __call__(self, messages, tools=None, tool_choice=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return ChatResponse(
                content=[
                    ToolCallBlock(
                        id="call-1",
                        name="web_search",
                        input='{"query":"q"}',
                    )
                ],
                is_last=True,
            )
        return ChatResponse(content=[TextBlock(text="最终回答")], is_last=True)


def test_native_tool_call_loop_returns_final_answer():
    ctx = SimpleNamespace(
        allowed_tools=["web.search"],
        budget=Budget(timeout_seconds=60),
        collector=EvidenceCollector(turn=1),
        settings=SimpleNamespace(tool_timeout_seconds=5),
        runtime=ToolRuntime(default_timeout=5),
    )
    tool = AuditedTool(ctx, lambda args: _outcome("observation"), definition=_spec())
    model = _TwoRoundModel()
    agent = Agent(
        name="two_round_probe",
        system_prompt="test",
        model=model,
        toolkit=Toolkit(tools=[tool]),
    )
    final = None
    reason = None

    async def run():
        nonlocal final, reason
        async for item in agent.reply_stream(
            UserMsg(name="user", content="test"), yield_final_msg=True
        ):
            if isinstance(item, Msg):
                final = item
            elif isinstance(item, ReplyEndEvent):
                reason = item.finished_reason

    asyncio.run(run())

    assert model.calls == 2
    assert ctx.budget.tools_used == 1
    assert len(ctx.collector.records) == 1
    assert final is not None
    assert "最终回答" in final.get_text_content()
    assert reason is not None

def test_budget_stops_at_configured_tool_limit():
    budget = Budget(timeout_seconds=60, max_tools=2)

    budget.take_tool()
    budget.take_tool()

    with pytest.raises(BudgetExceeded) as caught:
        budget.take_tool()

    assert str(caught.value) == "TOOL_LIMIT"


def test_audited_tool_reports_tool_limit():
    ctx = SimpleNamespace(
        allowed_tools=["web.search"],
        budget=Budget(timeout_seconds=60, max_tools=1),
        collector=EvidenceCollector(turn=1),
        settings=SimpleNamespace(tool_timeout_seconds=5),
        runtime=ToolRuntime(default_timeout=5),
    )
    tool = AuditedTool(ctx, lambda args: _outcome("observation"), definition=_spec())

    first = asyncio.run(tool.call(query="first"))
    second = asyncio.run(tool.call(query="second"))

    assert first.state == ToolResultState.SUCCESS
    assert second.state == ToolResultState.ERROR
    assert "工具调用次数已达上限" in second.content[0].text

def test_mcp_manager_applies_nacos_read_only_override(monkeypatch):
    fake = _install_fake_mcp_client(monkeypatch)
    fake.tools = [_mcp_tool(read_only=False)]
    manager = MCPManager(
        [
            MCPServerConfig(
                name="demo",
                url="https://x.example",
                read_only_tools=("calc.add",),
            )
        ]
    )
    registry = ToolRegistry()

    asyncio.run(manager.start(registry))

    definition = registry.get("mcp__demo__calcxadd")
    assert definition is not None
    assert definition.permission == "read"


def test_capability_selects_news_tool_for_latest_question():
    registry = ToolRegistry()
    registry.register(
        definition_from_mcp_tool(
            _mcp_tool(
                server="ifind-stock",
                upstream="get_stock_performance",
                description="股票行情走势与历史表现",
            ),
            server="ifind-stock",
        )
    )
    registry.register(
        definition_from_mcp_tool(
            _mcp_tool(
                server="web-search",
                upstream="web_search",
                description="搜索公开网页与新闻，获取政策、行业动态和公司新闻。",
            ),
            server="web-search",
        )
    )
    registry.register(
        definition_from_mcp_tool(
            _mcp_tool(
                server="ifind-news",
                upstream="news_search",
                description="新闻资讯、公告与舆情检索",
            ),
            server="ifind-news",
        )
    )
    settings = SimpleNamespace(
        skill_context_enabled=False,
    )

    selection = discover_capabilities(
        "烽火通信最近走势怎么样？结合最新消息分析一下。",
        settings,
        registry=registry,
    )

    assert "mcp__web-search__web_search" in selection.tools
    assert "mcp__ifind-news__news_search" in selection.tools
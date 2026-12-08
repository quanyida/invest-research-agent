from types import SimpleNamespace

from agent_service.agents.run_context import build_run_context, plan_payload
from agent_service.skills.registry import SkillRegistry
from agent_service.tools.agentscope_tools import create_tools
from agent_service.tools.definitions import ToolDefinition
from agent_service.tools.tool_registry import ToolRegistry


def _definition(name: str, description: str) -> ToolDefinition:
    return ToolDefinition(
        tool_id=f"mcp:demo:{name}",
        name=name,
        description=description,
        parameters_schema={"type": "object", "properties": {}},
        source_type="mcp",
        source_id="demo",
        provider="mcp",
        metadata={"agent_name": name.replace(".", "_")},
    )


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        task_timeout_seconds=180.0,
        max_steps=6,
        tool_timeout_seconds=30.0,
        skill_context_enabled=True,
        skill_context_max_items=3,
        skill_context_max_chars=1200,
        raw_passthrough=False,
    )


def _run(question: str = "分析股票财报，并查询 demo add") -> SimpleNamespace:
    return SimpleNamespace(
        question=question,
        history=[],
        turn=1,
        tenant_id="tenant",
        user_id="user",
        conversation_id="conversation",
        message_id="message",
        request_id="request",
    )


def _skill_registry(tmp_path) -> SkillRegistry:
    folder = tmp_path / "alpha"
    folder.mkdir()
    (folder / "SKILL.md").write_text(
        "---\n"
        "name: alpha\n"
        "description: 股票财报分析\n"
        "metadata:\n"
        "  version: '2.0'\n"
        "  tags: [stock, finance]\n"
        "  tools: [demo.add]\n"
        "---\n"
        "# alpha\n正文\n",
        encoding="utf-8",
    )
    return SkillRegistry(tmp_path)


def _registry() -> ToolRegistry:
    return ToolRegistry(
        [
            _definition("demo.add", "add two numbers"),
            _definition("demo.weather", "weather forecast"),
        ]
    )


def test_agentscope_context_has_no_question_specific_plan():
    ctx = build_run_context(_run(), _settings())

    assert ctx.plan.intent == "agentscope_auto"
    assert ctx.domain == "auto"
    assert ctx.entities == []


def test_agentscope_context_selects_mcp_catalog(monkeypatch, tmp_path):
    registry = _registry()
    monkeypatch.setattr(
        "agent_service.agents.run_context.build_tool_registry", lambda settings: registry
    )
    monkeypatch.setattr(
        "agent_service.skills.registry.get_skill_registry",
        lambda: _skill_registry(tmp_path),
    )

    ctx = build_run_context(_run(), _settings())
    selected = set(ctx.allowed_tools)

    assert selected
    assert selected <= set(registry.names())
    assert len(selected) <= 10
    assert len(create_tools(ctx)) == len(selected)
    assert ctx.allowed_skills == ["alpha"]
    assert ctx.skill_paths
    assert "demo.add" in ctx.allowed_tools
    assert not hasattr(ctx, "tool_context_block")


def test_plan_payload_marks_agentscope_auto_mode():
    ctx = build_run_context(_run(), _settings())
    payload = plan_payload(ctx)

    assert payload["mode"] == "agentscope_auto"
    assert payload["intent"] == "agentscope_auto"
    assert payload["tools"] == []
    assert set(payload["allowed"]) == set(ctx.allowed_tools)


def test_lazy_context_skips_tool_registry(monkeypatch):
    """概念题不该建 49 个工具的注册表：构造时不装配，用到时再装。"""

    calls: list[int] = []

    def fake_registry(settings):
        calls.append(1)
        return _registry()

    monkeypatch.setattr(
        "agent_service.agents.run_context.build_tool_registry", fake_registry
    )

    ctx = build_run_context(_run("市盈率TTM是什么"), _settings(), with_capabilities=False)
    assert calls == []
    assert ctx.tool_registry is None
    assert ctx.allowed_tools == []
    assert ctx.capabilities_ready is False

    ctx.ensure_capabilities()
    assert len(calls) == 1
    assert ctx.capabilities_ready is True
    assert ctx.tool_registry is not None

    # 再调一次不重复装配
    ctx.ensure_capabilities()
    assert len(calls) == 1
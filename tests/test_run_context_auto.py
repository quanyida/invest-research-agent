from types import SimpleNamespace

from agent_service.agents.run_context import build_run_context, plan_payload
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


def test_agentscope_context_has_no_question_specific_plan():
    ctx = build_run_context(_run(), _settings())

    assert ctx.plan.intent == "agentscope_auto"
    assert ctx.domain == "auto"
    assert ctx.entities == []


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
        from agent_service.agents.capability import CapabilitySelection
        return CapabilitySelection(operations={"demo": {}})

    monkeypatch.setattr(
        "agent_service.agents.run_context.discover_capabilities", fake_registry
    )

    ctx = build_run_context(_run("市盈率TTM是什么"), _settings(), with_capabilities=False)
    assert calls == []
    assert ctx.operations == {}
    assert ctx.allowed_tools == []
    assert ctx.capabilities_ready is False

    ctx.ensure_capabilities()
    assert len(calls) == 1
    assert ctx.capabilities_ready is True
    assert ctx.operations == {"demo": {}}

    # 再调一次不重复装配
    ctx.ensure_capabilities()
    assert len(calls) == 1
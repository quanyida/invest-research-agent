from dataclasses import replace
from types import SimpleNamespace

from agent_service.core.config import get_settings

from agent_service.agents.run_context import build_run_context, plan_payload
from agent_service.tools.agentscope_tools import create_tools
from packages.tool_meta.registry import tool_specs


def _context():
    run = SimpleNamespace(
        question="Analyze US stock SMTC",
        history=[],
        turn=1,
        tenant_id="tenant",
        user_id="user",
        conversation_id="conversation",
        message_id="message",
        request_id="request",
    )
    settings = SimpleNamespace(
        task_timeout_seconds=180.0,
        max_tool_calls=4,
        max_steps=6,
    )
    return build_run_context(run, settings, object())


def test_agentscope_context_has_no_question_specific_plan():
    ctx = _context()
    assert ctx.plan.intent == "agentscope_auto"
    assert ctx.domain in {"auto", "stock", "global"}
    assert ctx.entities == []

def test_agentscope_context_selects_tool_catalog(monkeypatch):
    configured = replace(get_settings(), web_search_api_key='test-key')
    monkeypatch.setattr('agent_service.core.config.get_settings', lambda: configured)
    ctx = _context()
    available = {spec.name for spec in tool_specs()}
    selected = set(ctx.allowed_tools)
    assert selected
    assert selected <= available
    assert len(selected) <= 10
    assert len(create_tools(ctx)) == len(selected)
    assert len(ctx.allowed_skills) == 1
    assert ctx.skill_paths

def test_plan_payload_marks_agentscope_auto_mode():
    ctx = _context()
    payload = plan_payload(ctx)
    assert payload["mode"] == "agentscope_auto"
    assert payload["intent"] == "agentscope_auto"
    assert payload["tools"] == []
    assert set(payload["allowed"]) == set(ctx.allowed_tools)

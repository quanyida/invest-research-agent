import json
from types import SimpleNamespace

import pytest

from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.model import OpenAIChatModel

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.run_context import build_run_context
from agent_service.agents.tool_guidance import ToolGuidanceMiddleware
from packages import local_skills


def runtime(enabled, permissions=("read",)):
    settings = SimpleNamespace(
        skill_context_enabled=enabled, tool_allowed_permissions=permissions,
        api_service_url="http://127.0.0.1:8000", memory_service_url="http://127.0.0.1:8765",
    )
    ctx = build_run_context(SimpleNamespace(run_type="chat"), settings)
    toolkit = AgentScopeRunner._toolkit(None, ctx)
    return Agent(
        name="test", system_prompt="BASE",
        model=OpenAIChatModel(credential=OpenAICredential(api_key="test"), model="test"),
        toolkit=toolkit, middlewares=[ToolGuidanceMiddleware(ctx)],
    )


@pytest.mark.asyncio
async def test_first_model_request_keeps_tools_with_skill_off_and_reveals_body_on_demand(monkeypatch, tmp_path):
    skills = tmp_path / "skills"
    workflow = skills / "validation-workflow"
    workflow.mkdir(parents=True)
    (workflow / "SKILL.md").write_text(
        "---\nname: validation-workflow\ndescription: Verify filings\n---\n"
        "逐项把结论与来源对应\n", encoding="utf-8",
    )
    monkeypatch.setattr(local_skills, "SKILLS", skills)
    monkeypatch.setenv("SKILL_SERVICES_JSON", json.dumps({
        "akshare": {"url": "http://127.0.0.1:8090", "allow": ["POST /v1/facts"]},
    }))
    def names(payload):
        return {row["function"]["name"] for row in payload["tools"]}

    off = await runtime(False)._prepare_model_input()
    on_agent = runtime(True)
    on = await on_agent._prepare_model_input()
    required = {"web_search", "memory_search", "search_conversation_messages", "get_financial_facts"}
    assert required <= names(off)
    assert names(on) == names(off) | {"Skill"}
    off_system = off["messages"][0].get_text_content()
    on_system = on["messages"][0].get_text_content()
    assert "validation-workflow" not in off_system
    assert "validation-workflow" in on_system and "逐项把结论与来源对应" not in on_system
    viewer = on_agent.toolkit.builtin_skill_viewer.tool
    result = await viewer.call("validation-workflow", on_agent.state)
    assert "逐项把结论与来源对应" in result.content[0].text
    assert names(await on_agent._prepare_model_input()) == names(on)
    assert off_system.endswith(on_system.split("【取数与证据】", 1)[-1])
    assert all(name in on_system.split("【取数与证据】", 1)[1] for name in required)


@pytest.mark.asyncio
@pytest.mark.parametrize("directory_exists", [False, True])
async def test_no_workflows_omits_skill_viewer_but_keeps_fixed_tools(monkeypatch, tmp_path, directory_exists):
    skills = tmp_path / "skills"
    if directory_exists:
        skills.mkdir()
    monkeypatch.setattr(local_skills, "SKILLS", skills)
    monkeypatch.setenv("SKILL_SERVICES_JSON", json.dumps({
        "akshare": {"url": "http://127.0.0.1:8090", "allow": ["POST /v1/facts"]},
    }))
    payload = await runtime(True)._prepare_model_input()
    system = payload["messages"][0].get_text_content()
    names = {row["function"]["name"] for row in payload["tools"]}
    assert "<agent-skills>" not in system and "Skill" not in names
    assert {"search_conversation_history", "search_conversation_messages", "memory_search",
            "get_financial_facts", "web_search"} <= names
    rules = system.split("【取数与证据】", 1)[1]
    assert all(name in rules for name in names & {
        "search_conversation_history", "memory_search", "get_financial_facts", "web_search",
    })


@pytest.mark.asyncio
async def test_workflow_http_json_is_ignored_and_unconfigured_akshare_not_advertised(monkeypatch, tmp_path):
    monkeypatch.setenv("SKILL_SERVICES_JSON", "{}")
    folder = tmp_path / "custom-workflow"
    folder.mkdir()
    (folder / "SKILL.md").write_text(
        "---\nname: custom-workflow\ndescription: Workflow only\n---\nprivate body\n", encoding="utf-8"
    )
    (folder / "http.json").write_text('{"operations": [{"name": "unexpected"}]}', encoding="utf-8")
    monkeypatch.setattr(local_skills, "SKILLS", tmp_path)
    payload = await runtime(True)._prepare_model_input()
    system = payload["messages"][0].get_text_content()
    names = {row["function"]["name"] for row in payload["tools"]}
    assert "custom-workflow" in system and "private body" not in system
    assert "unexpected" not in names and "get_financial_facts" not in names
    assert "get_financial_facts" not in system
    denied = await runtime(False, ())._prepare_model_input()
    assert "【取数与证据】" not in denied["messages"][0].get_text_content()

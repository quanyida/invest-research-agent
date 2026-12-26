import asyncio
import json
import uuid
from types import SimpleNamespace
from contextlib import nullcontext

from agent_service.tools.tool.context import history as tools
from agent_service.tools.loader import ToolLoader
from agent_service.agents.budget import Budget
from agent_service.agents.capability import discover_capabilities
from agent_service.agents.evidence_collector import EvidenceCollector


def test_history_registry_binds_private_tools_without_workflow_skills():
    cfg = SimpleNamespace(skill_context_enabled=False)
    caps = discover_capabilities(cfg)
    ctx = SimpleNamespace(settings=cfg, operations=caps.operations, allowed_tools=caps.tools,
                          allowed_permissions=("read",), skill_paths=caps.skill_paths)
    toolkit = asyncio.run(ToolLoader().toolkit(ctx))
    assert caps.skills == []
    native = {op["name"]:op for op in caps.operations.values() if op["service"]=="conversation_history"}
    assert set(native)=={"search_conversation_history","search_conversation_messages"}
    for op in native.values():
        assert not {"user_id","tenant_id","conversation_id"} & op["parameters"]["properties"].keys()
        assert op["parameters"]["additionalProperties"] is False
    assert toolkit is not None


def test_tool_scope_is_bound_and_rejects_extra_arguments():
    names = ["search_conversation_messages"]
    ctx = SimpleNamespace(allowed_tools=names,allowed_permissions=("read",),
        settings=SimpleNamespace(tool_timeout_seconds=2),budget=Budget(timeout_seconds=5,max_tools=2),
        collector=EvidenceCollector(turn=1))
    schema = dict(type="object",properties={"query":{"type":"string"}},additionalProperties=False)
    tool = SimpleNamespace(name=names[0],input_schema=schema)
    called = []
    async def request(**args):
        called.append(args)
        yield SimpleNamespace(metadata={"response":tools.envelope("not_found")})
    async def call(args):
        out, = [chunk async for chunk in tools.Audit(ctx, {"timeout_seconds": 2}).on_tool_call(tool,args,request)]
        return json.loads(out.content[0].text)
    assert asyncio.run(call({"query":"xyz","conversation_id":str(uuid.uuid4())}))["status"]=="invalid_argument"
    assert called==[]
    assert asyncio.run(call({"query":"xyz"}))["status"]=="not_found"
    assert called==[{"query":"xyz"}]
    assert asyncio.run(call({"query":"xyz"}))["status"]=="budget_exhausted"


def test_budget_result_is_valid_json_and_never_skips_an_upstream_page():
    mid=str(uuid.uuid4())
    original=dict(id=mid,content="央行" * 20000)
    raw=tools.envelope("ok",[original,dict(id=str(uuid.uuid4()),content="second")])
    raw["next_cursor"]="opaque"
    trimmed=tools.bounded_result(raw,maximum=900)
    wire=tools._serialize(trimmed)
    assert len(wire.encode("utf8"))<=900
    assert json.loads(wire)["status"]=="truncated"
    assert "token_budget" in trimmed["truncation_reasons"] and "next_cursor" not in trimmed
    assert trimmed["items"][0]["id"]==mid and trimmed["items"][0]["content_truncated"]
    assert original["content"].startswith(trimmed["items"][0]["content"])


def test_period_and_role_are_preserved_and_foreign_period_is_excluded(monkeypatch):
    cfg = SimpleNamespace()
    run = SimpleNamespace(tenant_id=uuid.uuid4(),user_id=uuid.uuid4(),
                          conversation_id=uuid.uuid4(),request_id=uuid.uuid4())
    month_uid = str(uuid.uuid4())
    author_refs = [str(uuid.uuid4()),str(uuid.uuid4())]
    seed = [dict(kind="user_statement",category="decisions",text="CATL 2024年报用户决定暂缓",
                 source_message_ids=author_refs),
            dict(kind="assistant_analysis",category="facts",text="CATL 2025Q1 毛利率 25%",
                 source_message_ids=[month_uid])]
    row = dict(segment_index=1,version=1,start_turn=1,end_turn=10,summary_json={"items":seed},
               search_terms=tools.schema.search_terms("CATL 2024年报用户决定暂缓 CATL 2025Q1 毛利率 25%"))
    turn = {"created_at":"2026-01-01"}
    monkeypatch.setattr(tools,"_client_for",lambda _:SimpleNamespace(
        fetch_rows=lambda **kwargs:SimpleNamespace(complete=True,rows=[])))
    monkeypatch.setattr(tools.schema,"partition",lambda _: [SimpleNamespace(index=1,turns=[turn])])
    monkeypatch.setattr(tools.summary_service,"_tenant",lambda _:nullcontext())
    monkeypatch.setattr(tools.summary_service,"_segments",lambda *_: [row])
    result = tools.search_segments(cfg,run,query="宁德时代决定",stock_codes=["300750"],period="2024FY")
    assert result["status"]=="ok"
    assert result["items"][0]["items"]==[seed[0]]
    assert result["items"][0]["source_message_ids"]==author_refs
    foreign = tools.search_segments(cfg,run,query="宁德时代决定",stock_codes=["300751"],period="2024FY")
    assert foreign["status"]=="not_found"
    assert tools.search_segments(cfg,run,query="CATL",period="next year")["status"]=="invalid_argument"

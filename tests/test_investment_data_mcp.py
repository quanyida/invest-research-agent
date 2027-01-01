import json
from datetime import datetime, timezone

import pytest
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.model import OpenAIChatModel
from agentscope.mcp import MCPClient
from agentscope.tool import MCPTool
from mcp.types import TextContent, Tool, ToolAnnotations
from types import SimpleNamespace

from agent_service.tools.loader import ToolLoader

from agent_service.agents.run_context import build_run_context


def ctx_for():
    return build_run_context(
        SimpleNamespace(run_type="chat"),
        SimpleNamespace(tool_allowed_permissions=("read",), tool_max_calls_per_run=8),
    )


async def agent_for(ctx):
    return Agent(
        name="probe", system_prompt="BASE",
        model=OpenAIChatModel(credential=OpenAICredential(api_key="test"), model="test"),
        toolkit=await ToolLoader().toolkit(ctx),
    )


SERVER = "investment_data"
from agent_service.tools.financial_scripts.contracts import BUSINESS_ENDPOINTS,PREFIX
TOOL_PARAMETERS = {n:["request","offset","limit","refresh"] for n in sorted(BUSINESS_ENDPOINTS)} | {
    "search_documents":["symbol","kind","published_from","published_to","market","category","keyword","institution","offset","limit","refresh"],
    "download_document":["reference_id"],"grep_document":["document_id","query","limit"],
    "read_document":["document_id","start","end","char_offset"],
}
NAMES = {"mcp__investment_data__" + name for name in TOOL_PARAMETERS}


def envelope(data, *, interface, source=None, status="valid"):
    return {
        "meta": {"provider": "AKShare", "interface": interface, "cache": {"hit": False},
                 "retrieved_at": datetime.now(timezone.utc).isoformat()},
        "data": data,
        "quality": {"status": status, "warnings": []},
        "source": {"provider": "AKShare", "interface": interface} | (source or {}),
    }


def business_payload(endpoint,params,part,result=None,view="company_history"):
    """Build a deterministic platform contract fixture, not a fake Evidence ID."""
    import hashlib
    rows=part["data"]["rows"]
    part["meta"].setdefault("parameters",{})
    part["meta"]["snapshot_id"]=hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    indices=list(range(len(rows)))
    part["data"].update(source_row_indices=indices,source_total_rows=len(rows))
    part["meta"]["projection_sha256"]=hashlib.sha256(json.dumps([indices,rows],sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    if result is None:
        result={"status":"ok","records":[{"values":r,"source_ref":"source_1","source_row_index":i,"scope":"matched"} for i,r in enumerate(rows)],
                "source_refs":["source_1"],"issues":[]}
    return {"contract":"business_query_v1","endpoint":endpoint,"view":view,"request":params,"result":result,
            "parts":[{"ref":"source_1","envelope":part}],
            "reads":[{"interface":part["meta"]["interface"],"status":"ok","snapshot_id":part["meta"]["snapshot_id"],"cache_hit":False}]}


@pytest.fixture
def platform(monkeypatch):
    monkeypatch.delenv("AKTOOLS_MCP_URL", raising=False)
    monkeypatch.setenv("INVESTMENT_DATA_MCP_URL", "http://127.0.0.1:8080/mcp")
    monkeypatch.delenv("INVESTMENT_DATA_MCP_ENABLED", raising=False)
    calls = []
    payloads = {}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def list_tools(self, **kwargs):
            calls.append("discover")
            return SimpleNamespace(tools=[
                Tool(name=name, description=name,
                     inputSchema={"type": "object", "properties": {prop: {} for prop in props}},
                     annotations=ToolAnnotations(readOnlyHint=True))
                for name, props in (TOOL_PARAMETERS | {"unadvertised_tool": []}).items()
            ])

        async def call_tool(self, name, *, arguments, **kwargs):
            calls.append(name)
            return SimpleNamespace(
                content=[TextContent(type="text", text=json.dumps(payloads[name], ensure_ascii=False))],
                structured_content=None, is_error=False,
            )

    def sdk(mcp):
        assert mcp.is_stateful is False
        assert mcp.enable_tools == list(TOOL_PARAMETERS)
        return Client()

    monkeypatch.setattr(MCPClient, "_create_sdk_client", sdk)
    return calls, payloads


@pytest.mark.asyncio
async def test_platform_is_explicitly_opt_in(platform, monkeypatch):
    calls, _ = platform
    for enabled in (None, "false"):
        if enabled is not None:
            monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", enabled)
        ctx = ctx_for()
        toolkit = await ToolLoader().toolkit(ctx)
        assert NAMES.isdisjoint(row["function"]["name"] for row in await toolkit.get_tool_schemas())
        assert not ctx.skill_paths
    assert not calls


@pytest.mark.asyncio
async def test_platform_native_tools_and_skills(platform,monkeypatch):
    from agent_service.tools.financial_scripts.runtime import SKILL_NAMES,TOOL,HIDDEN
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED","true")
    ctx=ctx_for();agent=await agent_for(ctx);wire=await agent._prepare_model_input()
    system=wire["messages"][0].get_text_content();names={row["function"]["name"] for row in wire["tools"]}
    assert names.intersection(NAMES)==NAMES-HIDDEN and "Skill" in names and TOOL in names
    assert not HIDDEN.intersection(names) and await agent.toolkit.get_tool("mcp__investment_data__get_data") is None
    for skill in sorted(SKILL_NAMES|{"research-document-workflow"}):
        assert skill in system
        path=next(p for p in ToolLoader().load().skills.values() if p[0]["name"]==skill)[1]
        import frontmatter
        doc=frontmatter.load(path/"SKILL.md")
        assert doc["license"]=="MIT" and doc["compatibility"]
        result=await agent.toolkit.builtin_skill_viewer.tool.call(skill,agent.state)
        assert result.content[0].text and (TOOL in result.content[0].text if skill in SKILL_NAMES else "read_document" in result.content[0].text)



@pytest.mark.asyncio
async def test_platform_results_feed_existing_evidence_collector(platform, monkeypatch):
    from agentscope.message import ToolCallBlock, ToolResultState

    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", "true")
    _, payloads = platform
    params={"symbol":"600519","statement":"income"}
    table_part=envelope({"type":"table","columns":["净利润"],"rows":[{"净利润":42}]},interface="stock_fixture")
    payloads["get_financial_statements"]=business_payload("get_financial_statements",params,table_part)
    payloads["read_document"] = envelope(
        {"type": "document_excerpt", "document_id": "doc_01", "next_position": 3, "sections": [
            {"text": "第一条原文", "page": 1, "locator": "page:1"},
            {"text": "第二条原文", "page": 2, "locator": "page:2"},
        ]},
        interface="read_document", source={"title": "年报", "url": "https://example.com/report.pdf",
                                          "file_sha256": "c" * 64, "file_version": 1},
    )
    payloads["grep_document"] = {"matches": [{"page": 1, "snippet": "原文"}]}
    ctx = ctx_for()
    agent = await agent_for(ctx)

    async def call(action, **args):
        if action=="get_financial_statements":
            return await _internal_query(ctx,agent,args)
        name = f"mcp__investment_data__{action}"
        request = ToolCallBlock(id=f"call_{action}", name=name, input=json.dumps(args))
        return [part async for part in agent.toolkit.call_tool(request, agent.state)][-1]

    report = await call("read_document", document_id="doc_01")
    structured = await call("get_financial_statements",request={"view":"company_history",**params})
    await call("grep_document", document_id="doc_01", query="原文")
    assert report.state == structured.state == ToolResultState.SUCCESS
    first, second, table, grep = [r.evidence for r in ctx.collector.records]
    assert first["file_location"] == {"page": 1}
    assert second["file_location"] == {"page": 2}
    assert first["source_url"] == "https://example.com/report.pdf#page=1"
    assert first["id"] != second["id"]
    assert first["id"] in report.content[0].text and second["id"] in report.content[0].text
    assert table["source_interface"] == "stock_fixture" and table["source_raw_json"]
    assert table["id"] in structured.content[0].text
    assert grep is None
    payloads["search_documents"] = envelope({
        "type": "document_reference", "references": [{"title": "披露文件", "reference_id": "fixture_ref"}],
    }, interface="stock_fixture")
    ref = await call("search_documents",symbol="600519",kind="announcement",published_from="20240101",published_to="20241231")
    assert ref.state == ToolResultState.SUCCESS and "fixture_ref" in ref.content[0].text
    assert ctx.collector.records[-1].evidence is None


async def _internal_query(ctx,agent,args):
    from agent_service.tools.mcp.middleware import MCPGovernance
    native=agent.toolkit.financial_scripts.queries[PREFIX+"get_financial_statements"]
    assert await agent.toolkit.get_tool(native.name) is None
    async def next_handler(**kwargs):yield await native.call(**kwargs)
    return [c async for c in MCPGovernance(ctx,internal_tools={native.name}).on_tool_call(native,args,next_handler)][-1]


@pytest.mark.parametrize("trusted", [False, True])
@pytest.mark.asyncio
async def test_structured_source_link_roundtrip_preserves_raw_evidence(platform, monkeypatch, trusted):
    from agentscope.message import ToolCallBlock
    from uuid import uuid4
    from agent_service.agents.evidence_collector import public_evidence_payload
    from agent_service.infrastructure.events.persist import _evidence_row
    from api_service.api.routes.conversations import _evidence_payload
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", "true")
    _, payloads = platform
    wrong = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=sh600519#lrb-0"
    right = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?code=SZ001270&type=web"
    interface = "stock_profit_sheet_by_report_em"
    response = envelope({"type": "table", "columns": ["SECUCODE", "SECURITY_CODE"],
                         "rows": [{"SECUCODE": "001270.SZ", "SECURITY_CODE": "001270"}]}, interface=interface,
                        source={"source_url": right if trusted else wrong,
                                "source_link_kind": "query_subject" if trusted else None})
    response["meta"]["parameters"] = {"symbol": "SZ001270"}
    params={"symbol":"001270","statement":"income"}
    payloads["get_financial_statements"]=business_payload("get_financial_statements",params,response)
    ctx = ctx_for()
    agent = await agent_for(ctx)
    await _internal_query(ctx,agent,{"request":{"view":"company_history",**params}})
    e = ctx.collector.records[-1].evidence
    assert json.loads(e["source_raw_json"]) == response
    stored = _evidence_row(uuid4(), uuid4(), uuid4(), e)
    live, history = public_evidence_payload(e), _evidence_payload(stored, turn=1)
    for item in (live, history):
        assert item["source_url"] == (right if trusted else None)
        assert item["source_link_kind"] == ("query_subject" if trusted else None)
        assert item["presentation"]["type"] == "table"
    assert live["citation_id"] == history["citation_id"]
    assert json.loads(stored.payload["source_raw_json"]) == response

@pytest.mark.parametrize("mutation",["view","projection","record","reference"])
@pytest.mark.asyncio
async def test_business_source_integrity_fails_before_collection(platform,monkeypatch,mutation):
    from agentscope.message import ToolResultState
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED","true")
    _,payloads=platform
    params={"symbol":"600519","statement":"income"}
    part=envelope({"type":"table","columns":["value"],"rows":[{"value":42}]},interface="stock_fixture")
    response=business_payload("get_financial_statements",params,part)
    if mutation=="view":response["view"]="period_snapshot"
    elif mutation=="projection":part["data"]["rows"][0]["value"]=43
    elif mutation=="record":response["result"]["records"][0]["values"]={"value":99}
    else:response["result"]["records"][0]["source_ref"]="source_99"
    payloads["get_financial_statements"]=response
    ctx=ctx_for();agent=await agent_for(ctx)
    result=await _internal_query(ctx,agent,{"request":{"view":"company_history",**params}})
    assert result.state==ToolResultState.ERROR
    assert not any(r.evidence and r.evidence.get("id") for r in ctx.collector.records)

@pytest.mark.asyncio
async def test_direct_native_all_tools_no_financial_skill_and_exact_run_cache(platform,monkeypatch):
    from agentscope.message import ToolCallBlock, ToolResultState
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED","true")
    monkeypatch.setenv("INVESTMENT_DATA_NATIVE_MCP_ENABLED","true")
    calls,payloads=platform
    params={"symbol":"600519","statement":"income"}
    part=envelope({"type":"table","columns":["value"],"rows":[{"value":42}]},interface="stock_fixture")
    payloads["get_financial_statements"]=business_payload("get_financial_statements",params,part)
    ctx=ctx_for();agent=await agent_for(ctx);wire=await agent._prepare_model_input()
    names={r["function"]["name"] for r in wire["tools"]}
    assert names.intersection(NAMES)==NAMES and len(NAMES)==41
    assert "run_financial_skill" not in names
    assert not any(s in ctx.allowed_skills for s in ("stock-financial","stock-valuation"))
    assert isinstance(await agent.toolkit.get_tool(PREFIX+"get_financial_statements"),MCPTool)
    async def call(id,**kw):
        req=ToolCallBlock(id=id,name=PREFIX+"get_financial_statements",input=json.dumps({"request":{"view":"company_history",**params},**kw}))
        return [p async for p in agent.toolkit.call_tool(req,agent.state)][-1]
    first=await call("one");second=await call("two")
    assert first.state==second.state==ToolResultState.SUCCESS
    assert calls.count("get_financial_statements")==1
    assert len(ctx.collector.public_evidences())==1
    assert ctx.collector.records[0].evidence["id"]==ctx.collector.records[-1].evidence["id"]
    assert ctx.collector.records[-1].cached
    assert ctx.budget.tools_used==2
    more=envelope({"type":"table","columns":["value"],"rows":[{"value":43}]},interface="stock_fixture")
    payloads["get_financial_statements"]=business_payload("get_financial_statements",params,more)
    changed=await call("three",offset=1)
    assert changed.state==ToolResultState.ERROR
    assert "SNAPSHOT_CHANGED" in changed.content[0].text
    assert len(ctx.collector.public_evidences())==1
    other=ctx_for();agent2=await agent_for(other)
    req=ToolCallBlock(id="other",name=PREFIX+"get_financial_statements",input=json.dumps({"request":{"view":"company_history",**params}}))
    result=[r async for r in agent2.toolkit.call_tool(req,agent2.state)][-1]
    assert result.state==ToolResultState.SUCCESS
    assert calls.count("get_financial_statements")==3


@pytest.mark.asyncio
async def test_document_search_hints_to_evidence_through_native_mcp(platform, monkeypatch):
    from agentscope.message import ToolCallBlock, ToolResultState
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", "true")
    monkeypatch.setenv("INVESTMENT_DATA_NATIVE_MCP_ENABLED", "true")
    _, payloads = platform
    payloads["grep_document"] = {
        "document_id": "doc_01", "result_type": "search_matches", "citation_eligible": False,
        "next_actions": [{"tool": "read_document",
                          "arguments": {"document_id": "doc_01", "start": 2, "end": 2}}],
        "matches": [{"page": 2, "position": 2, "snippet": "original excerpt"}],
    }
    payloads["read_document"] = envelope(
        {"type": "document_excerpt", "document_id": "doc_01", "sections": [
            {"text": "original excerpt and context", "page": 2, "position": 2},
        ]},
        interface="read_document", source={"title": "Annual report", "url": "https://example.com/report.pdf",
                                          "file_sha256": "c" * 64, "file_version": 1},
    )
    ctx = ctx_for()
    agent = await agent_for(ctx)

    async def call(action, args):
        block = ToolCallBlock(id="call_" + action, name=PREFIX + action, input=json.dumps(args))
        return [part async for part in agent.toolkit.call_tool(block, agent.state)][-1]

    hit = await call("grep_document", {"document_id": "doc_01", "query": "original"})
    assert hit.state == ToolResultState.SUCCESS
    result = json.loads(hit.content[0].text)
    assert result["citation_eligible"] is False and ctx.collector.records[-1].evidence is None
    hint = result["next_actions"][0]
    report = await call(hint["tool"], hint["arguments"])
    assert report.state == ToolResultState.SUCCESS
    ev = ctx.collector.records[-1].evidence
    assert ev["file_location"] == {"page": 2}
    assert ev["id"] in report.content[0].text
    assert ev["source_url"] == "https://example.com/report.pdf#page=2"

@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["chat", "research"])
async def test_current_native_mcp_toolkit_excludes_legacy_file_workspace(platform, monkeypatch, tmp_path, mode):
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", "true")
    monkeypatch.setenv("INVESTMENT_DATA_NATIVE_MCP_ENABLED", "true")
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    monkeypatch.setenv("SKILL_CONTEXT_ENABLED", "true")
    ctx = build_run_context(
        SimpleNamespace(run_type=mode, tenant_id="tenant", user_id="user", conversation_id="test"),
        SimpleNamespace(memory_service_url="http://memory", api_service_url="http://api",
                        file_workspace_root=str(tmp_path), tool_allowed_permissions=("read",)),
    )
    agent = await agent_for(ctx)
    wire = await agent._prepare_model_input()
    names = {row["function"]["name"] for row in wire["tools"]}
    local = {"Skill", "search_conversation_messages", "calculate_evidence",
             "memory_search", "knowledge_search", "memory_page", "session_overview",
             "conversation_search", "conversation_read"}
    # Old FILE_WORKSPACE_ROOT config cannot restore deleted model tools.
    assert names == NAMES | local and len(names) == 50
    assert {"download_file", "grep", "read_file", "list_files"}.isdisjoint(ctx.allowed_tools)
    assert ctx.allowed_skills == ["research-document-workflow"]

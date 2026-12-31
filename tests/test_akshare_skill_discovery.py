"""Skill-driven discovery tests: real AgentScope loop; deterministic model/MCP fixture."""
import json
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import frontmatter
import pytest
from agentscope.agent import Agent
from agentscope.message import AssistantMsg, UserMsg, ToolResultState

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.tools.akshare.catalog import CATALOG_PATH, GROUP_SKILLS, load_definitions
from agent_service.tools.akshare.skill_reference import FinancialSkillAudit, REFERENCE_TOOL
from agent_service.tools.loader import ToolLoader
from tests.test_dynamic_akshare_runtime import Script, bridge, invoke, active_wire, QUOTE, FINANCE
from tests.test_investment_data_mcp import ctx_for
from tests.test_otel_tracing import captured, new_run

FIN_SKILL = "akshare-stock-financial"
QUOTE_SKILL = "akshare-stock-quote"
HOLD_SKILL = "akshare-stock-holder"
HOLDER = "stock_zh_a_gdhs"
CASH = "stock_cash_flow_sheet_by_report_em"
VALUATION = "stock_hk_indicator_eniu"


def test_nine_immutable_official_mappings_and_all_reference_indexes():
    rows = json.loads(CATALOG_PATH.read_text("utf8"))["interfaces"]
    expected = {r["name"]: r["doc_file"] for r in rows}
    root = Path(__file__).resolve().parents[1] / "services/agent-service/agent_service/tools/skill"
    assert len(GROUP_SKILLS) == 9 and len(expected) == 392
    defs = {d.name:d for d in load_definitions()}
    all_names = []
    for group, skill_name in GROUP_SKILLS.items():
        folder = root / skill_name
        doc = frontmatter.load(folder / "SKILL.md")
        assert doc["name"] == skill_name
        assert all(doc.get(k) for k in ("license","compatibility","metadata","description"))
        assert re.search("[\u4e00-\u9fff]",doc["description"])
        assert all(h in doc.content for h in ("能力范围","适用场景","工具发现与使用","数据查询规范","数据质量与证据要求","参考资料"))
        index = (folder / "references/interface-index.md").read_text("utf8")
        guide = (folder / "references/data-guide.md").read_text("utf8")
        entries = re.findall(r"\| \[`([a-zA-Z_][\w]*)`\]",index)
        assert len(entries) == len(set(entries))
        assert set(entries) == {n for n,f in expected.items() if f==group+".md"}
        assert all(defs[n].group == group for n in entries)
        assert "不得" in doc.content and "discover_financial_tools" in doc.content
        assert "read_financial_skill_reference" in doc.content and "query=" in doc.content
        assert "准确接口名" in doc.content and "interface-index.md" in doc.content
        assert len(guide) >= 150  # actual domain guidance
        all_names.extend(entries)
    assert len(all_names) == len(set(all_names)) == 392


@pytest.mark.asyncio
async def test_initial_metadata_only_no_search_no_selector_no_independent_tools(bridge, monkeypatch):
    import akshare as ak
    from agent_service.tools.akshare import selector, catalog_recall
    from agent_service.core.config import get_settings
    def forbidden(*args, **kwargs):
        raise AssertionError("No financial search or Jev before Reply")
    monkeypatch.setattr(ak,"search",forbidden)
    monkeypatch.setattr(selector,"select",forbidden)
    monkeypatch.setattr(catalog_recall,"recall",forbidden)
    monkeypatch.setenv("INVESTMENT_TOOL_SELECTOR_ENABLED","true")
    monkeypatch.setenv("INVESTMENT_TOOL_SELECTOR_CATALOG_ENABLED","true")
    ctx = ctx_for()
    ctx.settings = replace(get_settings(),investment_tool_selector_enabled=True)
    ctx.run.question = "分析贵州茅台近三年投资价值"
    tk = await ToolLoader().toolkit(ctx)
    assert not tk.financial_discovery.active and not tk.financial_discovery.events
    agent = Agent(name="probe",system_prompt="BASE",model=Script([]),toolkit=tk)
    wire = await agent._prepare_model_input()
    system=wire["messages"][0].get_text_content()
    assert set(re.findall(r"<name>(akshare-stock-[^<]+)</name>",system)) == set(GROUP_SKILLS.values())
    assert "financial-data-workflow" not in system and "research-document-workflow" not in system
    assert "## 能力范围" not in system and "<dir>" not in system and "stock_profit_sheet_by_report_em" not in system
    names={t["function"]["name"] for t in wire["tools"]}
    assert {"Skill",REFERENCE_TOOL,"discover_financial_tools"} <= names
    assert not set(tk.financial_discovery.definitions).intersection(names)
    assert not bridge


async def run_script(actions, *, history=(), question="查询财务"):
    runner=AgentScopeRunner()
    runner.settings=replace(runner.settings,memory_service_url="",user_profile_enabled=False)
    model=Script(actions)
    runner._model=lambda:model
    run=new_run()
    run.question=question
    run.turn=2 if history else 1
    chat=SimpleNamespace(scope_messages=lambda:list(history),history_source="benchmark",history_complete=True,
                         history_pages=0,recent_turns=[])
    result=[]
    async def delivered(item):
        result.append(item)
        return False
    async for _ in runner.stream(run,chat=chat,deliver_result=delivered):
        pass
    assert len(result)==1
    return result[0],model


@pytest.mark.asyncio
async def test_single_skill_reference_discovery_evidence_and_trace(bridge,captured):
    result,model=await run_script([
        ("Skill",{"skill":FIN_SKILL}),
        (REFERENCE_TOOL,{"skill":FIN_SKILL,"reference":"interface-index.md","query":FINANCE}),
        ("discover_financial_tools",{"query":FINANCE}),
        (FINANCE,{"symbol":"SH600519"}),
        None,
    ])
    data=result.meta["dynamic_tool_groups"]
    audit=data["skill_audit"]
    assert audit["metadata_names"]==sorted(GROUP_SKILLS.values())
    assert audit["activated_skills"]==[FIN_SKILL]
    assert audit["body_read_count"]==1 and audit["reference_read_count"]==1
    assert all(e["status"]=="success" for e in audit["skill_events"])
    assert len(data["discovery_events"])==1 and data["discovery_events"][0]["added"]==[FINANCE]
    assert data["discovery_events"][0]["activated_skills"]==[FIN_SKILL]
    assert model.wire_names[0]==model.wire_names[1]==model.wire_names[2]
    assert FINANCE not in model.wire_names[2] and FINANCE in model.wire_names[3]
    assert result.evidences and result.evidences[0]["source_interface"]==FINANCE
    assert result.usage["selector_calls"]==0
    spans=captured.get_finished_spans()
    by_name={s.name:s for s in spans}
    assert {"skill_metadata","execute_tool Skill","execute_tool "+REFERENCE_TOOL,
            "tool_discovery","akshare_search","official_contract_validation",
            "independent_tool_generation","dynamic_tool_registration",
            "execute_tool "+FINANCE} <= set(by_name)
    assert by_name["execute_tool Skill"].attributes["invest.skill.name"]==FIN_SKILL
    assert by_name["execute_tool "+REFERENCE_TOOL].attributes["invest.skill.reference"]=="interface-index.md"
    assert json.loads(by_name["dynamic_tool_registration"].attributes["invest.discovery.registered"])==[FINANCE]
    assert by_name["execute_tool Skill"].end_time <= by_name["tool_discovery"].start_time
    assert by_name["dynamic_tool_registration"].end_time <= by_name["execute_tool "+FINANCE].start_time
    assert all("jev_" not in s.name for s in spans)


@pytest.mark.asyncio
async def test_multi_skill_cross_domain_and_prior_history_no_state_leak(bridge):
    first, _ = await run_script([
        ("Skill",{"skill":FIN_SKILL}),
        ("discover_financial_tools",{"query":FINANCE}),
        (FINANCE,{"symbol":"SH600519"}),
        ("Skill",{"skill":HOLD_SKILL}),
        ("discover_financial_tools",{"query":HOLDER}),
        (HOLDER,{"symbol":"20230930"}),
        None,
    ], question="财务与机构持仓")
    assert set(first.meta["dynamic_tool_groups"]["skill_audit"]["activated_skills"])=={FIN_SKILL,HOLD_SKILL}
    history=[UserMsg("user","查询贵州茅台（600519）财务"),
             AssistantMsg("agent","已研究贵州茅台财务。")]
    second, model=await run_script([
        ("Skill",{"skill":FIN_SKILL}),
        ("discover_financial_tools",{"query":CASH}),
        (CASH,{"symbol":"SH600519"}),
        None,
    ],history=history,question="那现金流呢？")
    assert not {FINANCE,HOLDER,CASH}.intersection(model.wire_names[0])
    assert second.meta["dynamic_tool_groups"]["skill_audit"]["activated_skills"]==[FIN_SKILL]
    assert second.meta["dynamic_tool_groups"]["discovery_events"][0]["added"]==[CASH]
    assert {r["name"] for r in second.meta["dynamic_tool_groups"]["tool_calls"]}=={CASH}


@pytest.mark.asyncio
async def test_no_need_ordinary_chat_and_no_match_do_not_register(bridge,monkeypatch):
    import akshare as ak
    original=ak.search
    calls=[]
    def search(*a,**kw):
        calls.append(a[0])
        return original(*a,**kw)
    monkeypatch.setattr(ak,"search",search)
    result,_=await run_script([None],question="你好")
    info=result.meta["dynamic_tool_groups"]
    assert not info["skill_audit"]["activated_skills"] and not info["discovery_events"] and not calls
    result,_=await run_script([
        ("Skill",{"skill":FIN_SKILL}),
        ("discover_financial_tools",{"query":"zzzzxzxyy"}),
        None,
    ])
    info=result.meta["dynamic_tool_groups"]
    assert info["skill_audit"]["activated_skills"]==[FIN_SKILL]
    assert not info["discovery_events"][0]["added"] and calls and not result.evidences


@pytest.mark.asyncio
async def test_reference_allowlist_requires_successful_activation_and_rejects_symlinks(tmp_path):
    folder=tmp_path/FIN_SKILL
    folder.mkdir()
    directory=folder/"references"
    directory.mkdir()
    (directory/"data-guide.md").write_text("safe",encoding="utf8")
    audit=FinancialSkillAudit([folder])
    assert (await audit.read_reference(FIN_SKILL,"data-guide.md")).state==ToolResultState.ERROR
    audit.activated.add(FIN_SKILL)
    assert (await audit.read_reference(FIN_SKILL,"../../outside")).state==ToolResultState.ERROR
    assert (await audit.read_reference(QUOTE_SKILL,"data-guide.md")).state==ToolResultState.ERROR
    assert (await audit.read_reference(FIN_SKILL,"data-guide.md")).content[0].text=="safe"
    other=tmp_path/"secret.txt"
    other.write_text("private",encoding="utf8")
    link=directory/"interface-index.md"
    try:
        link.symlink_to(other)
    except OSError:
        pytest.skip("Symlink creation restricted")
    assert (await audit.read_reference(FIN_SKILL,"interface-index.md",query=FINANCE)).state==ToolResultState.ERROR

@pytest.mark.asyncio
async def test_existing_matching_tool_can_serve_next_need_without_second_discovery(bridge):
    result,_=await run_script([
        ("Skill",{"skill":FIN_SKILL}),
        ("discover_financial_tools",{"query":FINANCE}),
        (FINANCE,{"symbol":"SH600519"}),
        (FINANCE,{"symbol":"SH600000"}),
        None,
    ])
    info=result.meta["dynamic_tool_groups"]
    assert len(info["discovery_events"])==1
    assert info["discovery_events"][0]["added"]==[FINANCE]
    assert [a["params"]["symbol"] for n,a in bridge if n=="get_data"]==["SH600519","SH600000"]


def test_safe_search_terms_never_persist_raw_subject_or_secret():
    from agent_service.agents.otel_tracing import safe_discovery_terms
    terms=safe_discovery_terms("测试私密配置信息 private_api_key=abc123 财报 "+FINANCE, {FINANCE:None})
    assert FINANCE in terms and "财报" in terms
    assert "private" not in json.dumps(terms) and "私密" not in str(terms)

@pytest.mark.asyncio
async def test_runtime_extension_cap_defers_remaining_explicit_needs(bridge,monkeypatch):
    monkeypatch.setenv("INVESTMENT_DATA_TOOL_EXTENSION_LIMIT","2")
    ctx=ctx_for()
    tk=await ToolLoader().toolkit(ctx)
    d=tk.financial_discovery
    targets=[QUOTE,FINANCE,CASH,HOLDER,VALUATION]
    await d._discover("。".join(targets))
    assert len(d.active)==2 and d.pending_requirements==targets[2:]
    assert d.events[-1]["deferred_requirement_count"]==3
    await d._discover("continue_pending_requirements")
    assert len(d.active)==4 and d.pending_requirements==targets[4:]
    await d._discover("continue_pending_requirements")
    assert set(d.active)==set(targets) and not d.pending_requirements

@pytest.mark.asyncio
async def test_reference_is_precise_paged_and_run_bound():
    root = Path(__file__).resolve().parents[1] / "services/agent-service/agent_service/tools/skill"
    audit = FinancialSkillAudit([root / FIN_SKILL, root / QUOTE_SKILL])
    audit.activated.add(FIN_SKILL)
    assert (await audit.read_reference(FIN_SKILL, "interface-index.md")).state==ToolResultState.ERROR
    one = await audit.read_reference(FIN_SKILL, "interface-index.md", "利润表 净利润", limit=2)
    two = await audit.read_reference(FIN_SKILL, "interface-index.md", "利润表 净利润", limit=2,offset=2)
    assert one.state!=ToolResultState.ERROR and one.metadata["candidate_names"]
    assert len(one.metadata["candidate_names"])<=2
    assert not set(one.metadata["candidate_names"]) & set(two.metadata["candidate_names"])
    assert len(one.content[0].text.encode("utf8")) < 4096
    cross = await audit.read_reference(FIN_SKILL, "interface-index.md", "stock_bid_ask_em",scope="all")
    assert cross.metadata["candidate_names"][0]=="stock_bid_ask_em"
    assert (await audit.read_reference(QUOTE_SKILL, "interface-index.md", "盘口")).state==ToolResultState.ERROR
    assert (await audit.read_reference(FIN_SKILL, "interface-index.md", "净利润",limit=200)).state==ToolResultState.ERROR
    another=FinancialSkillAudit([root/FIN_SKILL])
    assert not another.reference_cache and not another.activated

@pytest.mark.asyncio
async def test_repeat_reference_reuses_only_retained_result(bridge):
    result, _=await run_script([
        ("Skill",{"skill":FIN_SKILL}),
        (REFERENCE_TOOL,{"skill":FIN_SKILL,"reference":"interface-index.md","query":FINANCE}),
        (REFERENCE_TOOL,{"skill":FIN_SKILL,"reference":"interface-index.md","query":FINANCE}),
        ("discover_financial_tools",{"query":FINANCE}),
        (FINANCE,{"symbol":"SH600519"}),
        None,
    ])
    audit=result.meta["dynamic_tool_groups"]["skill_audit"]
    assert audit["duplicate_reads_reused"]==1
    reqs=result.meta["dynamic_tool_groups"]["model_requests"]
    assert any(r["stage_payloads"]["skill_metadata"]["payload_bytes"]>0 for r in reqs)
    assert all(r["stage_payloads"]["reference"]["tokens"] is None for r in reqs)
    assert any(r["stage_payloads"]["financial_tool_result"]["payload_bytes"]>0 for r in reqs)
    assert any(r["stage_payloads"]["skill_body"]["payload_bytes"]>0 for r in reqs)
    assert any(r["stage_payloads"]["discovery_input"]["payload_bytes"]>0 and r["stage_payloads"]["discovery_output"]["payload_bytes"]>0 for r in reqs)

@pytest.mark.asyncio
async def test_direct_semantic_discovery_no_index_required(bridge):
    result, model = await run_script([
        ("Skill",{"skill":FIN_SKILL}),
        ("discover_financial_tools",{"query":"东方财富沪深A股利润表 净利润"}),
        ("stock_lrb_em",{"date":"20240331"}),None,
    ])
    meta=result.meta["dynamic_tool_groups"]
    assert "stock_lrb_em" in meta["discovery_events"][0]["added"]
    assert meta["skill_audit"]["reference_read_count"]==0
    assert "stock_lrb_em" in model.wire_names[2]

def test_local_rank_prefers_specific_fields_without_hard_group_boundary():
    from agent_service.tools.akshare.reference_search import rank_candidates
    rows=rank_candidates("东方财富沪深A股利润表净利润", groups=("stock_quote",))
    assert rows[0][1]=="stock_lrb_em" and rows[0][2]=="stock_finance"
    rows=rank_candidates("stock_bid_ask_em",groups=("stock_finance",))
    assert rows[0][1]=="stock_bid_ask_em"

@pytest.mark.asyncio
async def test_repeat_skill_body_still_uses_native_viewer(bridge):
    result,_=await run_script([
        ("Skill",{"skill":QUOTE_SKILL}),
        ("Skill",{"skill":QUOTE_SKILL}),
        None,
    ],question="查询行情")
    audit=result.meta["dynamic_tool_groups"]["skill_audit"]
    assert audit["body_read_count"]==2 and audit["duplicate_reads_reused"]==1
    assert audit["activated_skills"]==[QUOTE_SKILL]

def test_precision_respects_explicit_market_and_keeps_unknown():
    from agent_service.tools.akshare.reference_search import compatible_name, rank_candidates
    assert not compatible_name("沪深A股资产负债表","stock_zcfz_bj_em")
    assert not compatible_name("A股历史行情","stock_us_hist_sina")
    assert compatible_name("资产负债表","stock_zcfz_bj_em")
    assert compatible_name("沪深港通当日收盘价","stock_hsgt_stock_statistics_em")
    ordered=rank_candidates("深港通参考汇率买入价")
    assert ordered[0][1]=="stock_sgt_reference_exchange_rate_szse"

@pytest.mark.asyncio
async def test_same_model_round_native_skill_then_reference_is_serialized(bridge):
    from agentscope.model import ChatResponse
    from agentscope.message import ToolCallBlock, TextBlock
    from tests.test_dynamic_akshare_runtime import call
    ctx=ctx_for()
    toolkit=await ToolLoader().toolkit(ctx)
    audit=toolkit.financial_skill_audit
    assert not (await toolkit.get_tool(REFERENCE_TOOL)).is_concurrency_safe
    class SameRound(Script):
        async def __call__(self,messages,**kwargs):
            if not getattr(self,"sent",False):
                self.sent=True
                return ChatResponse(content=[call("Skill",{"skill":FIN_SKILL}),
                    call(REFERENCE_TOOL,{"skill":FIN_SKILL,"reference":"interface-index.md","query":FINANCE})],is_last=True)
            return ChatResponse(content=[TextBlock(text="完成")],is_last=True)
    agent=Agent(name="probe",system_prompt="probe",model=SameRound([]),toolkit=toolkit,middlewares=[audit])
    async for _ in agent.reply_stream(UserMsg("user","财务查询")):
        pass
    assert audit.activated=={FIN_SKILL}
    assert [(e["stage"],e["status"]) for e in audit.events]==[("body_read","success"),("reference_read","success")]

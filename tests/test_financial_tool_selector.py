import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from jsonschema import ValidationError

from agent_service.agents.budget import Budget
from agent_service.core.config import get_settings
from agent_service.tools.akshare import selector
from agent_service.tools.loader import ToolLoader
from tests.test_dynamic_akshare_runtime import bridge, active_wire, invoke, QUOTE, FINANCE
from tests.test_investment_data_mcp import ctx_for
from tests.test_otel_tracing import captured, new_run, Script, SECRET
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agentscope.agent import Agent


def scored(chosen=(), score=95):
    return {"scores": [[row["name"], *([score]*4 if row["name"] in chosen else [0]*4)]
                       for row in selector.metadata()],
            "selections": [{"name": n, "reason": "test"} for n in chosen[:10]],
            "uncovered_requirements": [], "reasoning_summary": "test"}


def ctx(question=QUOTE):
    return SimpleNamespace(run=SimpleNamespace(question=question), settings=replace(
        get_settings(), investment_tool_selector_enabled=True, investment_tool_selector_model="test/chat-model", llm_api_key="test",
        llm_base_url="https://example.invalid/v1", investment_tool_selector_timeout=1),
        budget=Budget(10), selector_history=("prior company",))


class FakeClient:
    def __init__(self, outputs, calls, **kwargs):
        self.outputs = iter(outputs)
        self.calls = calls
        self.calls.append(kwargs)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def __aenter__(self): return self
    async def __aexit__(self, *args): return None

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        value = next(self.outputs)
        if isinstance(value, BaseException):
            raise value
        if value == "sleep":
            await asyncio.sleep(3)
        if isinstance(value, dict):
            names={row["name"] for row in json.loads(kwargs["messages"][1]["content"])["tools"]}
            value={**value, "scores":[row for row in value["scores"] if row[0] in names],
                   "selections":[row for row in value["selections"] if row["name"] in names]}
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50, total_tokens=150),
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(
                content=json.dumps(value) if not isinstance(value, str) else value))])


def fake(monkeypatch, outputs):
    calls = []
    monkeypatch.setattr(selector, "AsyncOpenAI", lambda **kw: FakeClient(outputs, calls, **kw))
    return calls


def test_complete_metadata_and_contract():
    rows = selector.metadata()
    assert len(rows) == len({r["name"] for r in rows}) == 392
    assert all(set(r) == {"name", "description", "category", "parameters_summary",
                          "return_fields", "field_contract_mode"} for r in rows)
    assert all(isinstance(f, str) for r in rows for f in r["return_fields"])
    assert QUOTE in {r["name"] for r in rows}
    rows[0]["name"] = "mutated"
    assert selector.metadata()[0]["name"] != "mutated"


@pytest.mark.parametrize("mode", ["unknown", "duplicate", "incomplete", "invalid_rating"])
def test_strict_schema_rejects_non_catalog_or_incomplete(mode):
    value = scored((QUOTE,))
    if mode == "unknown":
        value["scores"][0][0] = "fake"
    elif mode == "duplicate":
        value["scores"][0] = value["scores"][1]
    elif mode == "incomplete":
        value["scores"].pop()
    else:
        value["scores"][0][1] = 101
    with pytest.raises((ValueError, ValidationError)):
        selector.parse_scores(json.dumps(value), selector.metadata())


def test_score_filter_contract_and_distinct_categories():
    names = [QUOTE, FINANCE, "stock_cash_flow_sheet_by_report_em"]
    scores = selector.parse_scores(json.dumps(scored(tuple(names))), selector.metadata())
    sel, ranked, excluded = selector.rank(scores, selector.metadata(), set(names[:2]), 10, 60, "")
    assert set(sel) == set(names[:2]) and len(sel) < 10
    assert excluded[names[2]] == "contract_rejected"
    assert len(ranked) == len(excluded) + len(sel) == 392
    assert ranked[0][1] == 95


def test_dedup_not_merely_category_and_top_k():
    a = {"name": "stock_fake_a", "description": "profit report issuer", "category": "financial",
         "return_fields": ["net"], "parameters_summary": [["symbol","str","ticker"]]}
    b = dict(a, name="stock_fake_b")
    c = dict(a, name="stock_fake_c", return_fields=["cash"])
    d = dict(a, name="stock_fake_d", category="quote")
    rows = [a,b,c,d]
    scores = [[r["name"], 90,90,90,90] for r in rows]
    names, _, excluded = selector.rank(scores, rows, {r["name"] for r in rows}, 3, 60, "")
    assert set(names) == {a["name"],c["name"],d["name"]}
    assert excluded[b["name"]] == "equivalent_fields_function_parameters"


@pytest.mark.asyncio
async def test_client_reuse_and_history_and_real_usage(monkeypatch):
    calls = fake(monkeypatch, [scored((QUOTE, FINANCE))])
    names, info = await selector.select(ctx(), {QUOTE, FINANCE}, 5, [QUOTE, FINANCE])
    assert set(names) == {QUOTE, FINANCE}
    assert calls[0]["base_url"] == "https://example.invalid/v1"
    assert calls[0]["api_key"] == "test"
    assert calls[1]["model"] == "test/chat-model"
    payload = json.loads(calls[1]["messages"][1]["content"])
    assert len(payload["tools"]) == 2 and payload["previous_user_questions"] == ["prior company"]
    assert info["total_tokens"] == 150 and info["attempts"] == 1
    assert "prior company" not in json.dumps(info) and "test" not in info["selected"]


@pytest.mark.asyncio
async def test_single_repair_and_usage(monkeypatch):
    calls = fake(monkeypatch, ["broken", scored((QUOTE,))])
    names, info = await selector.select(ctx(), {QUOTE}, 5, [QUOTE])
    assert names == [QUOTE] and info["attempts"] == 2 and info["total_tokens"] == 300
    assert len(calls) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("outputs,reason", [(["broken", "bad"], "invalid_output"),
                                            (["sleep"], "timeout"),
                                            ([RuntimeError("SECRET")], "request_or_catalog_error")])
async def test_degrades_without_sensitive_errors(monkeypatch, outputs, reason):
    fake(monkeypatch, outputs)
    names, info = await selector.select(ctx(), {QUOTE}, 5, [QUOTE])
    assert not names and info["fallback_used"] and info["fallback_reason"] == reason
    assert "SECRET" not in json.dumps(info)
    if reason in {"request_or_catalog_error", "timeout"}:
        assert info["total_tokens"] is None


@pytest.mark.asyncio
async def test_toolkit_registers_selection_and_runtime_expansion(bridge, monkeypatch):
    calls = fake(monkeypatch, [scored((QUOTE,))])
    c = ctx_for()
    c.run.question = QUOTE
    c.settings = replace(get_settings(), investment_tool_selector_enabled=True, investment_tool_selector_model="test/chat-model")
    tk = await ToolLoader().toolkit(c)
    agent = Agent(name="test", system_prompt="test", model=Script([]), toolkit=tk)
    assert not tk.financial_discovery.active and not tk.financial_discovery.events
    assert not {QUOTE, FINANCE}.intersection(await active_wire(agent)) and not calls
    await invoke(agent, "discover_financial_tools", {"query": QUOTE})
    await invoke(agent, "discover_financial_tools", {"query": FINANCE})
    assert {QUOTE, FINANCE} <= await active_wire(agent)
    assert not calls  # neither initialization nor runtime uses the selector
    await invoke(agent, "discover_financial_tools", {"query": FINANCE})
    assert len(tk.financial_discovery.active) == len(set(tk.financial_discovery.active)) == 2


@pytest.mark.asyncio
async def test_toolkit_fallback_to_keyword_when_request_fails(bridge, monkeypatch):
    calls = fake(monkeypatch, [RuntimeError("private")])
    c = ctx_for()
    c.run.question = QUOTE
    c.settings = replace(get_settings(), investment_tool_selector_enabled=True, investment_tool_selector_model="test/chat-model")
    tk = await ToolLoader().toolkit(c)
    assert not tk.financial_discovery.active
    await tk.financial_discovery._discover(QUOTE)
    assert QUOTE in tk.financial_discovery.active and not calls
    # The historical explicit selector still returns a technical failure.
    names, info = await selector.select(ctx(), {QUOTE}, 5, [QUOTE])
    assert not names and info["fallback_used"] and info["total_tokens"] is None


@pytest.mark.asyncio
async def test_same_trace_root_and_selector_privacy(bridge, captured, monkeypatch):
    calls = fake(monkeypatch, [scored((QUOTE,))])
    runner = AgentScopeRunner()
    runner.settings = replace(runner.settings, investment_tool_selector_enabled=True, investment_tool_selector_model="test/chat-model",
                              memory_service_url="", user_profile_enabled=False)
    runner._model = lambda: Script([
        ("Skill", {"skill":"akshare-stock-quote"}),
        ("discover_financial_tools", {"query":QUOTE}),
        (QUOTE, {}), None])
    run = new_run()
    run.question = QUOTE
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])
    async for _ in runner.stream(run, chat=chat):
        pass
    spans = captured.get_finished_spans()
    root = next(s for s in spans if s.name.startswith("invest_run"))
    reply = next(s for s in spans if s.name.startswith("invoke_agent"))
    discovery = next(s for s in spans if s.name.startswith("tool_discovery"))
    assert discovery.context.trace_id == reply.context.trace_id == root.context.trace_id
    assert reply.parent.span_id == root.context.span_id
    call = next(s for s in spans if s.name == "execute_tool discover_financial_tools")
    assert discovery.parent.span_id == call.context.span_id
    assert { "skill_metadata", "akshare_search", "official_contract_validation",
             "independent_tool_generation", "dynamic_tool_registration"} <= {s.name.split()[0] for s in spans}
    assert discovery.start_time >= reply.start_time
    assert not any("jev_selector" in s.name or "jev_catalog_recall" in s.name for s in spans)
    assert not calls
    skill = next(s for s in spans if s.name == "execute_tool Skill")
    assert skill.attributes["invest.skill.name"] == "akshare-stock-quote"
    assert skill.attributes["invest.skill.stage"] == "body_read"
    assert skill.attributes["invest.skill.status"] == "success"
    assert skill.end_time <= call.start_time
    assert all(SECRET not in s.to_json() for s in spans)


def test_abc_matrix_has_required_scenarios_and_scope_specific_comparisons():
    from collections import Counter
    from agent_eval.dynamic_tools.selector_eval import matrix
    rows = matrix()
    assert Counter(r["scenario"] for r in rows) == {
        "single": 10, "company": 10, "comparison": 5, "complex": 5}
    assert len({r["id"] for r in rows}) == 30
    for row in rows:
        assert row["want"]
        if row["scenario"] == "comparison":
            assert len({w["params"]["symbol"] for w in row["want"]}) == 2
            assert len({w["value"] for w in row["want"]}) == 2


@pytest.mark.asyncio
async def test_budget_exhausted_skips_remote_call(monkeypatch):
    calls = fake(monkeypatch, [scored((QUOTE,))])
    c = ctx()
    c.budget = Budget(0)
    names, info = await selector.select(c, {QUOTE}, 5, [QUOTE])
    assert not names and not calls and info["fallback_reason"] == "budget_exhausted"


def decision_context():
    c = ctx()
    c.settings = replace(c.settings, investment_tool_selector_model="typesafe/jev-latest",
                         investment_tool_selector_timeout=5)
    return c


def response_for(payload, malformed=False):
    answers = {}
    for i, row in enumerate(payload["state"]["tools"]):
        for dim, _ in selector._DECISION_DIMENSIONS:
            answers[f"q{i}_{dim}"] = {"type": "score", "score": 3.8 if row["name"] == QUOTE else 0.0,
                                     "confidence": .9}
    if malformed:
        answers.pop(next(iter(answers)))
    return {"model": payload["model"], "answers": answers, "usage": {"input_tokens": 1000, "output_tokens": 200}}


def fake_decisions(monkeypatch, malformed=False, status=200):
    import httpx
    calls = []
    class Client:
        def __init__(self, **kwargs):
            calls.append(kwargs)
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
        async def post(self, url, json):
            calls.append((url, json))
            return httpx.Response(status, json=response_for(json, malformed),
                                  request=httpx.Request("POST", url))
    monkeypatch.setattr(selector.httpx, "AsyncClient", Client)
    return calls


@pytest.mark.asyncio
async def test_decisions_only_recalled_candidates_four_dimensions_and_exact_usage(monkeypatch):
    calls = fake_decisions(monkeypatch)
    selected, info = await selector.select(decision_context(), {QUOTE}, 5, [QUOTE])
    assert selected == [QUOTE]
    assert info["protocol"] == "decisions" and info["scored_tool_count"] == 1
    assert info["question_count"] == 4 and info["batch_count"] == 1
    assert info["attempts"] == 1 and info["total_tokens"] == 1200
    requests = [x for x in calls if isinstance(x, tuple)]
    assert len(requests) == 1
    assert {url for url, _ in requests} == {"https://example.invalid/v1/decisions"}
    assert all(body["model"] == "typesafe/jev-latest" for _, body in requests)
    assert calls[0]["headers"] == {"Authorization": "Bearer test"}
    assert all(body["state"]["previous_user_questions"] == ["prior company"] for _, body in requests)
    assert len({row["name"] for _, body in requests for row in body["state"]["tools"]}) == 1
    assert info["rankings"][0] == (QUOTE, 95.0, 95, 95, 95, 95)


@pytest.mark.asyncio
@pytest.mark.parametrize("malformed,status,reason", [(True,200,"invalid_output"),
                                                      (False,400,"request_or_catalog_error")])
async def test_decisions_partial_or_http_error_never_registers(monkeypatch, malformed, status, reason):
    fake_decisions(monkeypatch, malformed, status)
    selected, info = await selector.select(decision_context(), {QUOTE}, 5, [QUOTE])
    assert not selected and info["fallback_used"] and info["fallback_reason"] == reason
    if status == 400:
        assert info["http_status"] == 400 and info["total_tokens"] is None


def test_decisions_rejects_model_mismatch_and_out_of_range():
    rows = selector.metadata()[:2]
    payload = selector._decision_payload("typesafe/jev-latest", "question", [], rows)
    response = response_for(payload)
    response["model"] = "other"
    with pytest.raises(ValueError):
        selector._decision_scores(response, payload, rows)
    response = response_for(payload)
    response["answers"]["q0_r"]["score"] = 4.1
    with pytest.raises(ValueError):
        selector._decision_scores(response, payload, rows)


@pytest.mark.asyncio
async def test_recall_cap_and_unverified_exclusion(monkeypatch):
    calls = fake_decisions(monkeypatch)
    verified = [QUOTE] + [row["name"] for row in selector.metadata() if row["name"] != QUOTE][:25]
    names, info = await selector.select(decision_context(), set(verified), 5, ["unverified", *verified, QUOTE])
    assert names == [QUOTE]
    assert info["input_tool_count"] == 20 and info["question_count"] == 80
    request = calls[1][1]
    assert [r["name"] for r in request["state"]["tools"]] == verified[:20]
    assert all(set(r) == {"name","description","category","parameters_summary","return_fields"} for r in request["state"]["tools"])


@pytest.mark.asyncio
async def test_no_candidates_never_calls_jev(monkeypatch):
    calls = fake_decisions(monkeypatch)
    selected, info = await selector.select(decision_context(), {QUOTE}, 5, [])
    assert not calls and not selected and not info["fallback_used"]
    assert info["selection_outcome"]=="no_candidates"

@pytest.mark.asyncio
async def test_candidate_fallback_max_five_even_with_unbounded_settings(bridge, monkeypatch):
    c=ctx_for()
    c.run.question=QUOTE
    c.settings=replace(get_settings(), investment_tool_selector_enabled=True,
                       investment_tool_selector_model="test/chat-model",
                       investment_tool_selector_candidates=99, investment_tool_selector_top_k=99)
    calls=fake(monkeypatch, [RuntimeError("private")])
    tk=await ToolLoader().toolkit(c)
    d=tk.financial_discovery
    assert not d.active and not calls
    await d._discover(QUOTE)
    assert len(d.active)<=d.extension_limit and list(d.active)==[QUOTE]
    assert not calls


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["low", "timeout", "invalid"])
async def test_jev_empty_outcome_and_actual_registration(bridge, monkeypatch, mode):
    calls=[]
    async def decisions(*args, **kwargs):
        calls.append(True)
        rows=args[3]
        if mode=="timeout":
            raise TimeoutError()
        if mode=="invalid":
            raise ValueError("bad")
        return [[r["name"],69,69,69,69] for r in rows]
    monkeypatch.setattr(selector, "_select_decisions", decisions)
    c=ctx_for()
    c.run.question=QUOTE
    c.settings=replace(get_settings(), investment_tool_selector_enabled=True,
                       investment_tool_selector_model="typesafe/jev-latest")
    tk=await ToolLoader().toolkit(c)
    d=tk.financial_discovery
    assert not d.active and not calls
    await d._discover(QUOTE)
    assert QUOTE in d.active and not calls
    # Retained offline selector contract: low-score vs technical failures.
    names, info = await selector.select(decision_context(), {QUOTE}, 5, [QUOTE])
    assert not names
    if mode=="low":
        assert info["selection_success"] and not info["fallback_used"]
        assert info["selection_outcome"]=="no_qualified_tools"
        assert info["exclusions"][QUOTE]=="below_minimum"
    else:
        assert info["selection_outcome"]=="technical_failure"
        assert info["fallback_reason"]==("timeout" if mode=="timeout" else "invalid_output")
        assert info["fallback_used"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cap",[1,2,3])
@pytest.mark.parametrize("technical",[False,True])
async def test_selector_respects_initial_limit_actual_registration(bridge,monkeypatch,cap,technical):
    monkeypatch.setenv("INVESTMENT_DATA_TOOL_EXTENSION_LIMIT",str(cap))
    targets=(QUOTE,FINANCE,"stock_cash_flow_sheet_by_report_em")
    calls=fake(monkeypatch,[RuntimeError("technical") if technical else scored(targets)])
    c=ctx_for()
    c.run.question="。".join(targets)
    c.settings=replace(get_settings(),investment_tool_selector_enabled=True,
                       investment_tool_selector_model="test/chat-model",investment_tool_selector_top_k=5)
    tk=await ToolLoader().toolkit(c)
    assert not tk.financial_discovery.active and not calls
    await tk.financial_discovery._discover("。".join(targets))
    assert len(tk.financial_discovery.active)==cap
    assert set(tk.financial_discovery.active) <= set(targets)
    assert not calls


@pytest.mark.asyncio
async def test_pending_requirements_continuation(bridge,monkeypatch):
    targets=[QUOTE,FINANCE,"stock_cash_flow_sheet_by_report_em","stock_zh_a_gdhs",
             "stock_zcfz_em","stock_lrb_em","stock_sy_jz_em","stock_yysj_em","stock_jgdy_tj_em","stock_zygc_em"]
    monkeypatch.setenv("INVESTMENT_DATA_TOOL_EXTENSION_LIMIT","8")
    calls=fake(monkeypatch,[scored(tuple(targets))])
    c=ctx_for()
    c.run.question="。".join(targets)
    c.settings=replace(get_settings(),investment_tool_selector_enabled=True,investment_tool_selector_model="test/chat-model")
    tk=await ToolLoader().toolkit(c)
    d=tk.financial_discovery
    assert not d.events and not calls
    await d._discover(c.run.question)
    assert d.events[0]["requirements_truncated"] and d.events[0]["processed_requirement_count"]==8
    assert d.pending_requirements==targets[8:]
    assert c.financial_pending_requirements==2
    chunk=await d._discover("continue_pending_requirements")
    assert not d.pending_requirements and c.financial_pending_requirements==0
    assert set(targets[8:])<=set(d.active)
    assert d.events[-1]["processed_requirement_count"]==2
    assert not d.events[-1]["requirements_truncated"]

@pytest.mark.asyncio
async def test_runtime_registers_correct_second_candidate_when_first_active_wrong(bridge,monkeypatch):
    import pandas as pd
    wrong="stock_sy_yq_em"; right="stock_sy_jz_em"
    fake(monkeypatch,[scored((wrong,))])
    c=ctx_for()
    c.run.question=wrong
    c.settings=replace(get_settings(),investment_tool_selector_enabled=True,investment_tool_selector_model="test/chat-model")
    tk=await ToolLoader().toolkit(c)
    discovery=tk.financial_discovery
    assert not discovery.active
    await discovery._discover(wrong)
    assert wrong in discovery.active and right not in discovery.active
    discovery.lookup=lambda *a,**k:pd.DataFrame({"接口名":[wrong,right],"匹配分":[100,90]})
    agent=Agent(name="probe",system_prompt="probe",model=Script([]),toolkit=tk)
    await invoke(agent,"discover_financial_tools",{"query":"个股商誉减值明细 商誉减值"})
    assert {wrong,right} <= await active_wire(agent)
    assert right in discovery.events[-1]["added"]


_STATEMENT_NAMES = [f"stock_{role}_sheet_by_{period}_em"
                    for role in ("profit", "balance", "cash_flow") for period in ("report", "yearly")]


def _statement_rows():
    return [row for row in selector.metadata() if row["name"] in _STATEMENT_NAMES]


@pytest.mark.parametrize("cap", [1, 2, 3, 5])
def test_broad_report_pool_selects_distinct_statement_roles(cap):
    rows = _statement_rows()
    names = [row["name"] for row in rows]
    scores = [[name, 82, 80, 80, 80] for name in names]
    chosen, _, rejected = selector.rank(scores, rows, set(names), cap, 70,
                                        "综合某公司财报和研报分析未来预期", need_groups=[names])
    roles = [selector._statement_role(row) for row in rows if row["name"] in chosen]
    assert len(chosen) == min(cap, 3) == len(set(roles))
    if cap == 5:
        assert all(rejected[n] == "redundant_requirement" for n in names if n not in chosen)


def test_broad_report_pool_preserves_threshold_and_other_explicit_needs():
    rows = _statement_rows() + [row for row in selector.metadata() if row["name"] == QUOTE]
    names = [row["name"] for row in rows if row["name"] != QUOTE]
    # Cash flow has a below-threshold aggregate; balance has high aggregate but relevance <70.
    scores = [[row["name"], *([65, 100, 100, 100] if "balance" in row["name"] else
                              [69, 69, 69, 69] if "cash_flow" in row["name"] else [85]*4)] for row in rows]
    chosen, _, rejected = selector.rank(scores, rows, {r["name"] for r in rows}, 5, 70,
                                        "综合分析财报，另查股价", need_groups=[names, [QUOTE]])
    assert QUOTE in chosen and len(chosen) == 2
    assert any("profit" in n for n in chosen)
    assert all(rejected[n] == "below_minimum" for n in names if "cash_flow" in n or "balance" in n)


@pytest.mark.parametrize("question", ["查询某公司2024年财报营业收入", "分析财报中的营业收入", "分析财报利润表"])
def test_narrow_report_fact_does_not_expand_statement_pool(question):
    rows = _statement_rows()
    names = [row["name"] for row in rows]
    scores = [[name, 95, 95, 95, 95] if "profit" in name else [name, 75, 75, 75, 75] for name in names]
    chosen, _, _ = selector.rank(scores, rows, set(names), 5, 70,
                                question, need_groups=[names])
    assert len(chosen) == 1 and "profit" in chosen[0]


def test_decisions_prompt_grades_evidence_component_and_unknown_fields():
    row = _statement_rows()[0]
    payload = selector._decision_payload("typesafe/jev-latest", "分析财报", [], [row])
    instructions = {key: value["instructions"] for key, value in payload["questions"].items()}
    assert "evidence requirement:" in instructions["q0_r"]
    assert "NOT relevance mismatch" in instructions["q0_r"]
    assert "Other statement roles cannot substitute" in instructions["q0_n"]
    assert "indicated statement dimension" in instructions["q0_c"]
    assert "Empty return_fields means unspecified metadata" in instructions["q0_s"]
    assert all(value["criteria"] == ["None", "Weak", "Partial", "Strong", "Exact"] for value in payload["questions"].values())
    assert payload["state"]["requested_evidence_dimensions"] == ["income/profit statement", "balance sheet", "cash flow statement"]
    narrow = selector._decision_payload("typesafe/jev-latest", "分析财报中的营业收入", [], [row])
    assert "requested_evidence_dimensions" not in narrow["state"]
    assert "ANY requested component" in narrow["questions"]["q0_r"]["instructions"]
    assert "Do not penalize overlapping alternatives here" in narrow["questions"]["q0_n"]["instructions"]
    assert "ONE relevant evidence dimension" in narrow["questions"]["q0_c"]["instructions"]
    unrelated = next(r for r in selector.metadata() if r["name"] == QUOTE)
    other = selector._decision_payload("typesafe/jev-latest", "分析财报", [], [unrelated, row])
    assert "evidence requirement:" not in other["questions"]["q0_r"]["instructions"]
    assert "evidence requirement:" in other["questions"]["q1_r"]["instructions"]


@pytest.mark.asyncio
async def test_broad_report_real_official_recall_and_native_registration(bridge, monkeypatch):
    from agent_service.tools.akshare.official import official_registry
    from agent_service.tools.akshare.coverage import recall_by_need
    import akshare as ak
    question = "综合绿的财报和相关机构研报分析下未来预期"
    allowed, _ = official_registry()
    names, groups, _, _ = recall_by_need(question, allowed, ak.search, 20)
    assert len(groups) == 1 and set(names) == set(_STATEMENT_NAMES)
    calls = fake(monkeypatch, [scored(tuple(names), score=80)])
    c = ctx_for()
    c.run.question = question
    c.settings = replace(get_settings(), investment_tool_selector_enabled=True, investment_tool_selector_model="test/chat-model")
    tk = await ToolLoader().toolkit(c)
    agent = Agent(name="probe", system_prompt="probe", model=Script([]), toolkit=tk)
    assert not tk.financial_discovery.active and not calls
    # Skill directs the model to explicit data needs, not a broad question.
    targets = [f"stock_{role}_sheet_by_report_em" for role in ("profit","balance","cash_flow")]
    await invoke(agent, "discover_financial_tools", {"query":"。".join(targets)})
    assert set(targets) == set(tk.financial_discovery.active)
    assert set(targets) <= await active_wire(agent)
    assert not calls

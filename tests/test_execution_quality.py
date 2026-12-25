import asyncio
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from agentscope.message import TextBlock, ToolCallBlock
from agentscope.model import ChatResponse

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.budget import Budget
from agent_service.agents.context import build_agent_system_prompt
from agent_service.agents.profiles import get_profile
from agent_service.agents.run_context import build_run_context
from agent_service.agents.turn_delivery import TurnDeliveryMiddleware


@pytest.mark.parametrize("formula,correct", [
    ("3,250 百万美元 - 1,200 百万美元 = 2,500 百万美元", "2050百万美元"),
    ("1.1% - (-1.7%) = 1.8个百分点", "2.8个百分点"),
    ("3.81 亿美元 = 3810 百万美元", "381百万美元"),
])
def test_explicit_arithmetic_contradiction_is_visible(formula, correct):
    result = guard_answer("复算：" + formula + "。", [])
    assert correct in result.answer and not result.verify.passed
    assert result.answer_quality == "unverified" and result.repaired


@pytest.mark.parametrize("text", [
    "1.1% - (-1.7%) = 2.8个百分点。",
    "2 + 3 × 4 = 14元。", "2 + 3 + 4 = 9元。", "10亿元 - 200万元 = 9.98亿元。",
    "示意代码：~~~\n1元+2元=5元\n~~~", "3亿美元=21亿元。", "1.23亿元约等于120百万元。",
])
def test_no_spurious_arithmetic_repairs(text):
    assert guard_answer(text, []).answer == text


@pytest.mark.parametrize("mode", ["chat", "research"])
def test_execution_contract_separates_supplied_and_external_inputs(mode):
    ctx = SimpleNamespace(profile=get_profile(mode), allowed_tools=["memory_search", "lookup"])
    prompt = build_agent_system_prompt(ctx)
    assert "禁止联网" in prompt and ("只靠题设" if mode == "chat" else "仅凭题设") in prompt
    assert "任一子问" in prompt and "先调用" in prompt
    assert ("工具调用前" if mode == "chat" else "工具前") in prompt and "完整回答" in prompt
    assert "原文没给的同比、环比、差值和换算不做" not in prompt
    assert "算式" in prompt and "单位" in prompt and "报告期" in prompt
    assert "web_search" not in prompt and "Tavily" not in prompt


def test_tool_draft_is_not_a_delivered_answer(monkeypatch):
    """Drive the real ReAct loop with deterministic model and HTTP boundaries."""
    prompts = []
    tool_names = []

    class Model:
        model = "probe"
        stream = False
        context_size = 100_000
        formatter = SimpleNamespace(supported_input_media_types=set())

        async def count_tokens(self, messages, tools=None):
            return 100

        async def __call__(self, messages, **kwargs):
            prompts.append([msg.model_copy(deep=True) for msg in messages])
            tool_names.append({tool['function']['name'] for tool in kwargs['tools']})
            if len(prompts) == 1:
                blocks = [
                    TextBlock(text="未交付的草稿，算得 8。"),
                    ToolCallBlock(id="q1", name="web_search", input='{"query":"公开资料"}'),
                ]
            else:
                blocks = [TextBlock(text="题设结果为 8。核验见资料[E1-1]。")]
            return ChatResponse(content=blocks, is_last=True)

    async def search(self, method, url, **kwargs):
        return httpx.Response(200, request=httpx.Request(method, url), json={
            "results": [{"title": "资料", "url": "https://example.org", "content": "公开数据"}]})

    async def persist(*args, **kwargs):
        return True

    monkeypatch.setenv("WEB_SEARCH_ENABLED", "true")
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.setenv("MEMORY_SERVICE_URL", "")
    monkeypatch.setattr(httpx.AsyncClient, "request", search)
    runner = AgentScopeRunner()
    runner.settings = replace(runner.settings, user_profile_enabled=False, memory_service_url="")
    monkeypatch.setattr(runner, "_model", Model)
    monkeypatch.setattr(runner, "_persist", persist)
    run = SimpleNamespace(question="请算 4+4，再查公开资料。", conversation_id="c",
                          message_id="m", request_id="r", run_type="chat")
    ctx = build_run_context(run, runner.settings)
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])

    async def collect():
        return [event async for event in runner.stream(run, ctx=ctx, chat=chat)]

    events = asyncio.run(collect())
    assert len(prompts) == 2
    first_system = next(msg.get_text_content() for msg in prompts[0] if msg.role == "system")
    assert first_system.startswith(build_agent_system_prompt(ctx))
    assert "【本轮剩余时间】" in first_system
    assert "【取数与证据】" not in first_system
    assert "web_search" not in first_system and "web_search" in tool_names[0]
    assert events[-1][1]["answer"] == "题设结果为 8。核验见资料[E1-1]。"
    assert not any("未交付的草稿" in m.get_text_content() for m in prompts[1])
    assert any(m.get_text_content() == run.question for m in prompts[1])
    assert sum(m.get_text_content() == run.question for m in prompts[0]) == 1
    assert prompts[1][-2].role == "user" and prompts[1][-2].get_text_content() == run.question
    results = [b for m in prompts[1] for b in m.get_content_blocks("tool_result")]
    assert len(results) == 1 and results[0].id == "q1" and "公开数据" in str(results[0].output)
    hints = [msgs[-1].get_content_blocks("hint")[-1].hint for msgs in prompts]
    assert "web_search" in hints[0] and "memory_search" not in hints[0]
    assert "完整" in hints[1] and "公开数据" not in hints[1]


@pytest.mark.parametrize("claim", ["经检索，企业披露了订单。", "我已联网查阅公告，未找到订单。", "经搜索，未发现订单。"])
def test_no_lookup_does_not_support_search_claims(claim):
    result = guard_answer("题设利润为 8 元。\n" + claim, [])
    assert result.answer.startswith("题设利润为 8 元。")
    assert "未执行公开检索" in result.answer and "未发现" not in result.answer
    assert claim not in result.answer
    assert not result.verify.passed and result.repaired
    assert result.answer_quality == "insufficient_evidence"
    assert result.quality_issues[0]["code"] == "unsupported_search_claim"


def test_search_claims_respect_evidence_and_protected_text():
    for text in ["未经检索，不能断言。", "需要检索年报。", "示例用语为“经检索，未发现”。",
                 "请保留原话。\n`经检索，没有发现`", "我没有检索，以下仅为假设。"]:
        assert guard_answer(text, []).answer == text
    text = "经检索，披露了原数[E1-1]。"
    assert guard_answer(text, [{"id": "E1-1"}]).answer == text
    failed = guard_answer(text, [], errors=["HTTP_500"])
    assert "检索服务调用失败" in failed.answer and "经检索" not in failed.answer
    empty = guard_answer("经检索，未发现公告。", [], empty_results=1)
    assert not empty.repaired


@pytest.mark.parametrize("statement", [
    "没有检索到相关信息。", "未搜索到相应文档。", "通过查询未发现公告。", "未能检索到结果。",
])
def test_unavailable_lookup_cannot_support_negative_findings(statement):
    assert guard_answer(statement, [], errors=["TOOL_TIMEOUT"]).answer == "检索服务调用失败，本次无法核实。"


def test_guard_keeps_calculations_and_does_not_rewrite_private_recall():
    raw = "经检索，未找到披露；根据题设，两项合计为 12 元。"
    assert "根据题设，两项合计为 12 元" in guard_answer(raw, []).answer
    for text in ["我已检索历史消息，你提过不投资高杠杆企业。", "假设未经检索，不能下结论。"]:
        assert guard_answer(text, []).answer == text


def test_correction_stops_before_the_next_clause_and_preserves_private_recall():
    raw = "经检索，未找到公告，题设两项合计 12 元。"
    result = guard_answer(raw, [])
    assert "未执行公开检索" in result.answer and "未找到" not in result.answer
    assert "题设两项合计 12 元" in result.answer
    private = "没有检索到历史消息，无法复述你的原话。"
    assert guard_answer(private, []).answer == private


def test_raw_web_currency_values_are_not_verified_by_a_citation():
    raw = "| 收入 | **$1,204.56** [E1-1] |\n| 成本 | **€800** [E1-1] |"
    result = guard_answer(raw, [{"id": "E1-1", "raw_text": "公告"}])
    assert result.answer == raw
    assert result.answer_quality == "unverified"
    assert result.verify.number_count == 2
    prose = "公式 $2 + 3 = 5$，代码示例 `$100` [E1-1]。"
    assert guard_answer(prose, [{"id": "E1-1"}]).verify.number_count == 0


def test_trailing_source_list_is_not_a_truncated_answer():
    evidence = [{"id": "E1-1"}, {"id": "E1-2"}]
    raw = "公司已经披露了结果。\n- 口径：[E1-1]\n- 适用范围：[E1-1][E1-2]"
    assert guard_answer(raw, evidence).answer == raw
    for incomplete in ["[E1-1]", "结论：[E1-1]", "公司已披露。\n来源：[E1-9]",
                       "数据[E1-1]，", "数据[E1-1]。\n待补："]:
        with pytest.raises(RuntimeError, match="INCOMPLETE_ANSWER"):
            guard_answer(incomplete, evidence)


def test_private_failure_is_not_a_failed_public_search():
    result = guard_answer("经检索，未找到公告。", [], errors=["HTTP_500"], public_search_failed=False)
    assert "未执行公开检索" in result.answer and "检索服务调用失败" not in result.answer
    assert {"code": "tool_failure", "reasons": ["HTTP_500"]} in result.quality_issues


def test_delivery_uses_only_registered_permitted_functions_and_respects_finalization():
    ops = {key: {"name": key, "service": service} for key, service in
           [("reports", "tavily"), ("private_recall", "memory"), ("missing", "tavily")]}
    records = [SimpleNamespace(channel="memory", evidence={"id": "private"})]
    budget = Budget(timeout_seconds=180, max_tools=2)
    ctx = SimpleNamespace(operations=ops, allowed_tools=list(ops), allowed_permissions=("read",),
                          collector=SimpleNamespace(records=records), budget=budget)
    tools = [{"function": {"name": x}} for x in ("reports", "private_recall", "Skill")]
    delivery = TurnDeliveryMiddleware(ctx)
    hint = delivery._hint(tools, None)
    assert "reports" in hint and "missing" not in hint and "private" not in hint
    assert "按科目" in hint
    budget.tools_used = 1
    assert "按科目" not in delivery._hint(tools, None)
    budget.tools_used = 0
    assert "reports" not in delivery._hint(tools, SimpleNamespace(mode="none"))
    assert "reports" not in delivery._hint([], None)
    ctx.allowed_permissions = ()
    assert "reports" not in delivery._hint(tools, None)
    ctx.allowed_permissions = ("read",)
    budget.tools_used = 2
    assert "reports" not in delivery._hint(tools, None)
    budget.tools_used = 1
    budget.started -= 145
    assert "reports" not in delivery._hint(tools, None)


@pytest.mark.parametrize("evidence", [{"id": "E1-1"}, {"empty_result": True}])
def test_receiving_a_snippet_is_not_the_same_as_covering_the_request(evidence):
    budget = Budget(timeout_seconds=180, max_tools=2)
    records = [SimpleNamespace(channel="web", args_hash="q", evidence=evidence)]
    ctx = SimpleNamespace(operations={"lookup": {"name": "lookup", "service": "tavily"}},
                          allowed_tools=["lookup"], allowed_permissions=("read",),
                          collector=SimpleNamespace(records=records), budget=budget)
    delivery = TurnDeliveryMiddleware(ctx)
    tools = [{"function": {"name": "lookup"}}]
    budget.take_tool()
    hint = delivery._hint(tools, None)
    assert "补查" in hint and "lookup" in hint
    assert "原数" in hint and "完整" in hint
    assert "补查" not in delivery._hint(tools, SimpleNamespace(mode="none"))
    budget.take_tool()
    assert "补查" not in delivery._hint(tools, None)


def test_source_check_counts_distinct_successful_queries_not_pages_or_retries():
    budget = Budget(timeout_seconds=180, max_tools=8)
    records = [SimpleNamespace(channel="web", args_hash=key, evidence=ev) for key, ev in [
        ("a", {"id": "E1-1"}), ("a", {"id": "E1-2"}), ("b", None), ("c", {"empty_result": True}),
    ]]
    ctx = SimpleNamespace(operations={"search": {"name": "search", "service": "tavily"}},
                          allowed_tools=["search"], allowed_permissions=("read",),
                          collector=SimpleNamespace(records=records), budget=budget)
    delivery = TurnDeliveryMiddleware(ctx)
    tools = [{"function": {"name": "search"}}]
    hint = delivery._hint(tools, None)
    assert "单次查询" in hint and "表头" in hint
    records.append(SimpleNamespace(channel="web", args_hash="d", evidence={"id": "E1-4"}))
    assert "单次查询" not in delivery._hint(tools, None)
    records.pop()
    assert "单次查询" not in delivery._hint(tools, SimpleNamespace(mode="none"))


@pytest.mark.parametrize("mode", ["chat", "research"])
def test_prompt_covers_primary_sources_and_comparable_intervals(mode):
    prompt = build_agent_system_prompt(SimpleNamespace(profile=get_profile(mode)))
    assert "财年" in prompt and "累计" in prompt
    assert "舍入" in prompt and "算式" in prompt
    assert "百分比" in prompt and "反算" in prompt
    assert "原表单位" in prompt and "同口径" in prompt
    if mode == "chat":
        assert "优先原始披露" in prompt and "发布日期" in prompt
        assert "上一季累计值" in prompt and "旧值为零或负数" in prompt
    else:
        assert "起点" in prompt and "逐季展开" in prompt and "重叠" in prompt

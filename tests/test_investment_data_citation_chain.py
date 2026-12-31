"""Citation path from governed financial tools through the real AgentScope loop."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from agentscope.message import TextBlock
from agentscope.model import ChatResponse

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from tests.test_dynamic_akshare_runtime import Script, call
from tests.test_investment_data_mcp import envelope, platform  # noqa: F401
from tests.test_otel_tracing import new_run

DIRECT = "stock_profit_sheet_by_report_em"
GENERIC = "mcp__investment_data__get_data"
URL = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?code=SH600519&type=web"


@pytest.mark.asyncio
@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("trusted", [True, False])
async def test_investment_evidence_reaches_answer_with_same_reference(direct, trusted, platform, monkeypatch):
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", "true")
    monkeypatch.setenv("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED", "true" if direct else "false")
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    _, payloads = platform
    payloads["get_data"] = envelope(
        {"type": "table", "columns": ["报告期", "营业总收入"], "rows": [
            {"报告期": "2025-12-31", "营业总收入": 4200000000}]},
        interface=DIRECT, source={"source_url": URL, "source_link_kind": "query_subject" if trusted else None,
                                  "currency": "CNY", "unit": "元", "reporting_scope": "consolidated"},
    )

    class Model(Script):
        def __init__(self):
            super().__init__([])
            self.saw_observation = False

        async def __call__(self, messages, tools=None, **kwargs):
            names = {s["function"]["name"] for s in tools or []}
            step = len(self.wire_names)
            self.wire_names.append(names)
            if direct and step == 0:
                assert DIRECT not in names and "Skill" in names
                return ChatResponse(content=[call("Skill", {"skill": "akshare-stock-financial"})], is_last=True)
            if direct and step == 1:
                assert DIRECT not in names and "discover_financial_tools" in names
                return ChatResponse(content=[call("discover_financial_tools", {"query": DIRECT})], is_last=True)
            if step == (2 if direct else 0):
                args = {"symbol": "SH600519"}
                name = DIRECT if direct else GENERIC
                assert name in names
                return ChatResponse(content=[call(name, args if direct else {"name": DIRECT, "params": args})],
                                    is_last=True)
            # Skill and discovery return guidance only, not Evidence.
            outputs = [str(b.output) for m in messages for b in m.get_content_blocks("tool_result")]
            assert len(outputs) == (3 if direct else 1)
            observed = [value for value in outputs if "[E1-1]" in value and "引用提示" in value]
            assert len(observed) == 1
            self.saw_observation = True
            assert "4200000000" in observed[0]
            # A known ID must survive; a fabricated ID must not.
            return ChatResponse(content=[TextBlock(text="贵州茅台2025-12-31营业收入为42亿元 [E1-1][E9-9]。")],
                                is_last=True)

    model = Model()
    runner = AgentScopeRunner()
    runner.settings = replace(runner.settings, memory_service_url="", user_profile_enabled=False, raw_passthrough=True)
    monkeypatch.setattr(runner, "_model", lambda: model)
    run = new_run()
    run.question = "查询贵州茅台2025年利润表的营业收入"
    delivered = []

    async def persist(result):
        delivered.append(result)
        return True

    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])
    events = [event async for event in runner.stream(run, chat=chat, deliver_result=persist)]
    assert events
    assert model.saw_observation
    answer, = delivered
    assert answer.status == "done"
    assert "[E1-1]" in answer.answer and "[E9-9]" not in answer.answer
    e, = answer.evidences
    assert e["citation_id"] == "E1-1"
    assert e["source_url"] == (URL if trusted else None) and e["source_interface"] == DIRECT
    assert e["source_link_kind"] == ("query_subject" if trusted else None)
    assert e["source_currency"] == "CNY" and e["source_unit"] == "元"
    assert json.loads(e["source_raw_json"])["data"]["rows"][0]["报告期"] == "2025-12-31"
    v = answer.meta["verify"]
    assert v["cited_fact_ids"] == ["E1-1"] and "E9-9" in v["removed_citation_ids"]
    assert v["claim_checks"]
    # The current checker cannot verify this unstructured arbitrary table.
    assert all(check["status"] == "unverified" for check in v["claim_checks"])

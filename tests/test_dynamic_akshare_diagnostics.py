import json
from types import SimpleNamespace

from agentscope.event import ToolCallStartEvent, ToolResultEndEvent
from agentscope.message import ToolResultState

from agent_service.tools.akshare.diagnostics import SelectionDiagnostics


def test_reset_and_fallback_diagnostics_leave_out_argument_values_and_result_text():
    direct = "stock_hk_indicator_eniu"
    fallback = "mcp__investment_data__get_data"
    diagnostic = SelectionDiagnostics([
        SimpleNamespace(name="stock_valuation", tools=[SimpleNamespace(name=direct)]),
        SimpleNamespace(name="investment_data_fallback", tools=[SimpleNamespace(name=fallback)]),
    ])
    diagnostic.observe(ToolCallStartEvent(reply_id="reply", tool_call_id="reset", tool_call_name="reset_tools"),
                       ["stock_valuation"])
    diagnostic.observe(ToolResultEndEvent(reply_id="reply", tool_call_id="reset", state=ToolResultState.SUCCESS),
                       ["stock_valuation", "investment_data_fallback"])

    def record(tool, seq, primary=True):
        return SimpleNamespace(tool=tool, seq=seq, is_primary=primary, split_group="result-2" if seq > 1 else "",
                               evidence={"id": f"E1-{seq}", "raw_text": "private-result"},
                               args={"symbol": "private-argument"}, args_hash="digest",
                               latency_ms=7, status="ok", cached=False, error_code=None)

    result = diagnostic.summary([record(direct, 1), record(fallback, 2), record(fallback, 3, False)],
                                ["E1-1", "E1-1"])
    [activation] = result["activation_events"]
    first, second = result["tool_calls"]
    assert activation["added"] == ["investment_data_fallback"]
    assert activation["removed"] == []
    assert first["evidence_ids"] == ["E1-1"] and not first["is_compatibility_fallback"]
    assert second["evidence_ids"] == ["E1-2", "E1-3"] and second["is_compatibility_fallback"]
    assert result["valid_distinct_citation_count"] == 1
    assert "private-" not in json.dumps(result)

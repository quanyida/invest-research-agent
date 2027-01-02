from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.evidence_collector import ToolOutcome


def _outcome(value: str) -> ToolOutcome:
    return ToolOutcome(
        status="ok",
        evidence={
            "as_of_label": "test",
            "raw_text": f"SMTC 测试指标为 {value}%",
            "facts": [
                {
                    "fact_id": "local-1",
                    "entity": "SMTC",
                    "period": "2026-09-30",
                    "metric": "测试指标",
                    "value": value,
                    "unit": "%",
                }
            ],
        },
        error_code=None,
        latency_ms=1,
        cached=False,
        query_text="test",
        upstream_calls=[],
    )


def test_evidence_ids_are_unique_across_tools_in_one_turn():
    collector = EvidenceCollector(turn=1)
    collector.add_outcome("ifind.global_profile", {"query": "a"}, _outcome("1"))
    collector.add_outcome("ifind.global_financials", {"query": "b"}, _outcome("2"))

    evidence = collector.public_evidences()
    assert [e["id"] for e in evidence] == ["E1-1", "E1-2"]
    assert all("facts" not in e for e in evidence)

def test_old_fact_only_or_failed_payload_never_allocates_evidence():
    collector=EvidenceCollector(1)
    collector.add_outcome("legacy",{},ToolOutcome("ok",{"facts":[{"value":99}]},None,1,False,"",[]))
    collector.add_outcome("bad",{},ToolOutcome("failed",{"raw_text":"999"},"FAILED",1,False,"",[]))
    assert collector.public_evidences()==[]
    assert all(not (r.evidence or {}).get("id") for r in collector.records)

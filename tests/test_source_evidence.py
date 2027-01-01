import json
import time

import pytest
from uuid import uuid4

from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.calculation_receipt import EvidenceInputs, CalculationError, create_receipt, verify_receipt
from agent_service.agents.evidence_collector import EvidenceCollector, ToolOutcome, public_evidence_payload
from agent_service.domain.events import EventBridge
from agent_service.infrastructure.events.persist import _evidence_row
from agent_service.tools.mcp.middleware import MCPGovernance
from api_service.api.routes.conversations import _evidence_payload

URL = "https://example.org/annual.pdf"
SCOPE = ("tenant", "user", "conversation")


def collector(scope=SCOPE):
    return EvidenceCollector(1, uuid4(), source_scope=scope)


def file_evidence(c, *, tool="grep", page=10, content="Same exact text", version=1, sha="a"*64, elapsed=17):
    return c.add_outcome(tool, {"file_id": "file", "offset": elapsed}, ToolOutcome(
        "ok", {"source_url": f"{URL}#page={page}", "source_title": f"annual.pdf · page {page}",
               "source_document_url": URL, "source_document_title": "annual.pdf",
               "file_sha256": sha, "file_version": version,
               "file_location": {"section": page, "page": page}, "raw_text": content},
        None, elapsed, False, "", ["file_workspace"],
    ), channel="web")


def test_same_source_same_location_and_content_reuses_id_preserving_audit_and_sse():
    c = collector()
    orig = file_evidence(c)
    repeated = file_evidence(c, elapsed=18)
    other_tool = file_evidence(c, tool="read_file", elapsed=19)
    assert orig.evidence["source_id"] == repeated.evidence["source_id"] == other_tool.evidence["source_id"]
    assert orig.evidence["id"] == repeated.evidence["id"] == other_tool.evidence["id"] == "E1-1"
    assert orig.evidence["source_type"] == "file"
    assert [a["step"] for a in c.audits()] == [1, 2, 3]
    assert [a["latency_ms"] for a in c.audits()] == [17, 18, 19]
    assert [a["args"]["offset"] for a in c.audits()] == [17, 18, 19]
    assert [a["tool"] for a in c.audits()] == ["grep", "grep", "read_file"]
    assert all(a["status"] == "ok" for a in c.audits())
    assert len(c.public_evidences()) == 1 and c.public_evidences([other_tool])[0]["id"] == "E1-1"
    assert "[E1-1]" in other_tool.observation
    bridge = EventBridge(c, None)
    assert [kind for kind, _ in bridge.record_events(orig)] == ["tool_start", "evidence", "tool_end"]
    assert [kind for kind, _ in bridge.record_events(other_tool)] == ["tool_start", "tool_end"]
    assert guard_answer("租赁负债原文如下[E1-1]。", c.public_evidences()).claims[0].verification_status == "linked"
    assert file_evidence(c, page=35).evidence["id"] == "E1-4"


def test_different_contents_locations_files_versions_and_scopes_stay_separate():
    c = collector()
    first = file_evidence(c).evidence
    full = file_evidence(c, tool="read_file", content="Same exact text plus more").evidence
    similar_prefix = file_evidence(c, content=" " + first["raw_text"]).evidence
    other_page = file_evidence(c, page=35).evidence
    other_version = file_evidence(c, version=2).evidence
    same_name = file_evidence(c, sha="b"*64).evidence
    assert len(c.public_evidences()) == 6
    assert first["source_id"] == full["source_id"] == similar_prefix["source_id"] == other_page["source_id"]
    assert len({first["source_id"], other_version["source_id"], same_name["source_id"]}) == 3
    for scope in [("other", "user", "conversation"), ("tenant", "other", "conversation"),
                  ("tenant", "user", "other")]:
        assert file_evidence(collector(scope)).evidence["source_id"] != first["source_id"]
    other_run = collector()
    assert file_evidence(other_run).evidence["source_id"] == first["source_id"]
    assert len(other_run.public_evidences()) == 1 and other_run.public_evidences()[0]["run_id"] != first["run_id"]


def test_web_url_and_query_are_conservative_and_old_history_keeps_legacy_shape():
    c = collector()
    def web(url, content="page text"):
        return c.add_outcome("web_search", {}, ToolOutcome(
            "ok", {"source_url": url, "source_title": "Example", "raw_text": content},
            None, 1, False, "", [],
        ), channel="web").evidence
    a = web("https://EXAMPLE.org:443/news?id=7")
    b = web("https://example.org/news?id=7")
    assert a["id"] == b["id"] and a["source_type"] == "web"
    assert web("https://example.org/news?id=8")["source_id"] != a["source_id"]
    assert web("https://example.org/news?id=7#next")["source_id"] != a["source_id"]
    assert "source_identity_version" not in web("file:///tmp/report.txt")
    old = _evidence_payload({"id": "old", "seq": 9, "payload": {"source_id": "legacy-worker"},
                             "source_url": URL, "raw_excerpt": "old text", "channel": "web"}, turn=2)
    assert old["citation_id"] == "E2-9" and old["source_id"] == "legacy-worker"
    assert "source_identity_version" not in old
    evidence = file_evidence(c).evidence
    fresh = _evidence_payload(_evidence_row(uuid4(), uuid4(), uuid4(), evidence), turn=1)
    public = public_evidence_payload(evidence)
    for key in ("source_id", "source_type", "source_document_url", "file_location", "file_sha256", "file_version"):
        assert public[key] == fresh[key] == evidence[key]
    assert fresh["citation_id"] == evidence["id"]


def test_mcp_query_and_snapshot_identity_and_receipt_replay():
    c = collector()
    middleware = MCPGovernance(type("Ctx", (), {"collector": c})())
    policy = {"server": "aktools", "tool": "get_data", "result_policy": "aktools"}
    rows = [{"date": "2026-12-23", "close": "10"}, {"date": "2026-12-24", "close": "12"}]
    tool = "mcp__aktools__get_data"
    def fetch(name="index_zh_daily_sina", symbol="sh000001", value=None, limit=500, **window):
        body = rows if value is None else [rows[0], rows[1] | {"close": value}]
        middleware._result(tool, policy, {"name": name, "params": {"symbol": symbol}, **window},
                           json.dumps({"name": name, "rows": body}), limit, time.monotonic())
        return c.records[-1].evidence
    a, same = fetch(), fetch()
    other_query = fetch(symbol="sz399001")
    other_interface = fetch(name="other_interface")
    changed = fetch(value="15")
    page = fetch(offset=1)
    assert a["id"] == same["id"] and a["source_type"] == "api"
    assert a["source_interface"] == "index_zh_daily_sina"
    assert a["source_query_sha256"] == changed["source_query_sha256"]
    assert a["source_snapshot_sha256"] != changed["source_snapshot_sha256"]
    assert a["source_id"] == changed["source_id"] and a["id"] != changed["id"]
    assert len({a["source_id"], other_interface["source_id"], other_query["source_id"]}) == 3
    assert a["source_id"] == page["source_id"] and a["id"] != page["id"]
    assert a["source_query_sha256"] != page["source_query_sha256"]
    assert len(c.audits()) == 6 and len(c.public_evidences()) == 5
    assert a["source_id"] != file_evidence(c).evidence["source_id"]
    from agent_eval.self_verification.fixture import source_evidence, fixture_audits, ref
    refs = [{"evidence_id": a["id"], "field_path":"data.rows.close", "row_index":r} for r in (1,0)]
    with pytest.raises(CalculationError, match="evidence_input"):
        create_receipt(EvidenceInputs(c.run_id, c.public_evidences(), c.audits()), "subtract", refs)
    rows = [source_evidence(c.run_id, 1, entity="指数", period="2026-12-24", metric="收盘点位", value="12", unit="点"),
            source_evidence(c.run_id, 2, entity="指数", period="2026-12-23", metric="收盘点位", value="10", unit="点")]
    conflict = source_evidence(c.run_id, 3, entity="指数", period="2026-12-24", metric="收盘点位", value="15", unit="点")
    with pytest.raises(CalculationError, match="conflicting_evidence_input"):
        create_receipt(EvidenceInputs(c.run_id, rows+[conflict], fixture_audits(rows+[conflict])), "subtract", [ref(e) for e in rows])
    index = EvidenceInputs(c.run_id, rows, fixture_audits(rows))
    receipt = create_receipt(index, "subtract", [ref(e) for e in rows])
    assert receipt["output"] == "2" and verify_receipt(receipt, index)


def test_mcp_distinct_responses_with_identical_retained_prefix_do_not_deduplicate():
    c = collector()
    middleware = MCPGovernance(type("Ctx", (), {"collector": c})())
    policy = {"server": "aktools", "tool": "get_data", "result_policy": "aktools"}
    for value in (1, 2):
        data = {"name": "demo", "rows": [{"text": "a" * 500, "number": value}]}
        middleware._result("mcp__aktools__get_data", policy, {"name": "demo"},
                           json.dumps(data), 120, time.monotonic())
    a, b = c.public_evidences()
    assert a["raw_text"] == b["raw_text"]
    assert a["source_id"] == b["source_id"] and a["id"] != b["id"]

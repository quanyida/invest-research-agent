from uuid import uuid4

from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.infrastructure.events.persist import _evidence_row
from agent_service.agents.evidence_collector import ToolOutcome


def _outcome() -> ToolOutcome:
    return ToolOutcome("ok", {"facts": [], "raw_text": "{}"}, None, 1, False, "q", [])


def test_outcome_channel_comes_from_explicit_tool_metadata():
    collector = EvidenceCollector(turn=1)
    record = collector.add_outcome(
        "mcp:web:search",
        {"query": "宁德时代"},
        _outcome(),
        channel="web",
        source_type="mcp",
        tool_id="mcp:web:search",
        source_kind="search",
        source_kind_label="网页搜索结果",
    )

    assert record.channel == "web"
    assert record.source_type == "mcp"
    assert record.tool_id == "mcp:web:search"
    assert record.evidence["channel"] == "web"
    assert collector.public_evidences()[0]["channel"] == "web"


def test_missing_channel_degrades_to_unknown():
    collector = EvidenceCollector(turn=1)
    record = collector.add_outcome("mcp:unknown:tool", {"query": "x"}, _outcome())

    assert record.channel == "unknown"
    assert record.source_kind == "unknown"
    assert collector.public_evidences()[0]["channel"] == "unknown"


def test_error_record_keeps_explicit_channel():
    collector = EvidenceCollector(turn=1)
    record = collector.add_error(
        "mcp:ifind:stock_quote",
        {"symbols": ["600519.SH"]},
        "TIMEOUT",
        "超时",
        10,
        channel="ifind",
        source_type="mcp",
        tool_id="mcp:ifind:stock_quote",
        source_kind="structured",
        source_kind_label="结构化数据",
    )

    assert record.channel == "ifind"
    assert record.source_kind == "structured"
    assert record.source_kind_label == "结构化数据"


def test_evidence_row_persists_channel_and_source_fields():
    row = _evidence_row(
        uuid4(),
        uuid4(),
        uuid4(),
        {
            "seq": 1,
            "tool": "mcp:web:search",
            "channel": "web",
            "raw_text": "raw",
            "source_title": "标题",
            "source_url": "https://example.com",
            "source_publisher": "example.com",
            "source_published_at": "2025-11-19T10:00:00+00:00",
        },
    )

    assert row.channel == "web"
    assert row.source_title == "标题"
    assert row.source_url == "https://example.com"
    assert row.source_publisher == "example.com"
    assert row.source_published_at is not None


def test_evidence_row_falls_back_to_unknown_channel():
    row = _evidence_row(uuid4(), uuid4(), uuid4(), {"seq": 1, "channel": "bogus"})

    assert row.channel == "unknown"


def test_source_kind_comes_from_tool_registration_metadata():
    collector = EvidenceCollector(turn=1)
    record = collector.add_outcome(
        "mcp:ifind:notice_search",
        {"query": "分红"},
        _outcome(),
        channel="ifind",
        source_type="mcp",
        tool_id="mcp:ifind:notice_search",
        source_kind="announcement",
        source_kind_label="公告",
    )

    assert record.evidence["source_kind"] == "announcement"
    assert record.evidence["source_kind_label"] == "公告"
    assert collector.public_evidences()[0]["source_kind_label"] == "公告"
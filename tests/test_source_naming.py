"""Nacos MCP server 必须映射到真实来源，不能统一显示成“MCP 工具”。"""

from types import SimpleNamespace

from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.mcp.manager import definition_from_mcp_tool
from agent_service.tools.outcome import ToolOutcome
from packages.source_meta.channels import channel_for_server, label_for_server
from packages.source_meta.source_registry import apply_source_naming


def _outcome(evidence=None, raw_text=None) -> ToolOutcome:
    return ToolOutcome(
        status="ok",
        evidence=evidence,
        error_code=None,
        latency_ms=1,
        cached=False,
        query_text="",
        upstream_calls=[],
        raw_text=raw_text,
    )


def _fake_tool(name: str) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        description="fake",
        input_schema={"type": "object", "properties": {}},
        is_read_only=True,
    )


def test_ifind_server_maps_to_ifind_channel():
    channel = channel_for_server("ifind-stock")
    assert channel.key == "ifind"
    assert channel.kind == "structured"
    assert label_for_server("ifind-stock") == "iFinD 股票"


def test_web_search_server_maps_to_web_channel():
    assert channel_for_server("web-search").key == "web"
    assert label_for_server("web-search") == "网页搜索"


def test_unknown_server_stays_generic():
    assert channel_for_server("something-new").key == "mcp"
    assert label_for_server("something-new") == ""


def test_definition_carries_server_source_name():
    definition = definition_from_mcp_tool(_fake_tool("stock_financials"), server="ifind-stock")
    assert definition.provider == "ifind"
    assert definition.channel == "ifind"
    assert definition.source_kind == "structured"
    assert definition.source_name == "iFinD 股票"
    assert definition.source_info()["source_name"] == "iFinD 股票"


def test_unknown_server_definition_keeps_generic_label():
    definition = definition_from_mcp_tool(_fake_tool("mystery"), server="vendor-x")
    assert definition.provider == "mcp"
    assert definition.source_name == ""


def test_evidence_keeps_server_source_name_not_generic():
    collector = EvidenceCollector(turn=1)
    outcome = _outcome(raw_text='{"data": "x 22.7%"}')
    collector.add_outcome(
        "stock_financials",
        {"code": "300750.SZ"},
        outcome,
        channel="ifind",
        source_kind="structured",
        source_kind_label="结构化数据",
        source_name="iFinD 股票",
    )
    evidence = collector.public_evidences()[0]
    assert evidence["source_name"] == "iFinD 股票"
    assert apply_source_naming(evidence)["source_name"] == "iFinD 股票"


def test_legacy_mcp_evidence_is_corrected_by_server():
    legacy = {
        "id": "E1-7",
        "channel": "mcp",
        "server": "ifind-news",
        "source_tool": "mcp__ifind-news__search_news",
    }
    payload = apply_source_naming(legacy)
    assert payload["channel"] == "ifind"
    assert payload["channel_label"] == "iFinD"
    assert payload["source_name"] == "iFinD 资讯"


def test_web_evidence_keeps_site_name_from_url():
    collector = EvidenceCollector(turn=2)
    outcome = _outcome(
        evidence={
            "raw_text": '{"results": []}',
            "source_url": "https://finance.sina.com.cn/a/1.html",
        },
    )
    collector.add_outcome(
        "web_search",
        {"query": "空芯光纤"},
        outcome,
        channel="web",
        source_kind="search",
        source_kind_label="网页搜索结果",
        source_name="网页搜索",
    )
    evidence = collector.public_evidences()[0]
    assert evidence["source_name"] == "新浪财经"


import json

from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.evidence_collector import ToolOutcome

from packages.source_meta.source_registry import apply_source_naming


def _web_outcome(results, *, count=None, extra=None) -> ToolOutcome:
    payload = {"provider": "google_news", "query": "华为 芯片 型号", "results": results}
    payload["count"] = len(results) if count is None else count
    if extra:
        payload.update(extra)
    raw = json.dumps(payload, ensure_ascii=False)
    return ToolOutcome(
        "ok", {"facts": [], "raw_text": raw, "raw_excerpt": raw[:2000]}, None, 12, False, "华为 芯片 型号", []
    )


def _rows() -> list[dict]:
    return [
        {
            "title": "华为麒麟芯片型号梳理",
            "url": "https://www.xueqiu.com/12345",
            "snippet": "麒麟 9000s 等型号",
            "published_at": "2026-12-01T08:00:00",
            "source": "雪球",
        },
        {
            "title": "华为昇腾系列一览",
            "url": "https://news.google.com/rss/articles/abc",
            "snippet": "昇腾 910B",
            "published_at": "2026-12-02",
            "source": "",
        },
        {
            "title": "华为芯片产品线",
            "url": "https://www.ithome.com/0/1.htm",
            "snippet": "麒麟、昇腾、鲲鹏",
            "published_at": "",
            "source": "IT之家",
        },
    ]


def _collect(outcome: ToolOutcome) -> EvidenceCollector:
    collector = EvidenceCollector(turn=16)
    collector.add_outcome(
        "mcp__web-search__web_search",
        {"query": "华为 芯片 型号"},
        outcome,
        channel="web",
        source_type="mcp",
        tool_id="mcp__web-search__web_search",
        source_kind="search",
        source_kind_label="网页搜索结果",
    )
    return collector


def test_web_results_become_clickable_source_items():
    collector = _collect(_web_outcome(_rows()))
    evidences = collector.public_evidences()

    assert len(evidences) == 3
    assert [e["citation_id"] for e in evidences] == ["E16-1", "E16-2", "E16-3"]
    first = evidences[0]
    assert first["source_items"][0]["title"] == "华为麒麟芯片型号梳理"
    assert first["source_items"][0]["url"] == "https://www.xueqiu.com/12345"
    assert first["source_title"] == "华为麒麟芯片型号梳理"
    assert first["source_url"] == "https://www.xueqiu.com/12345"
    # 台账里不应再出现整包 JSON 噪音
    assert first["raw_excerpt"].startswith("{")
    assert "provider" not in json.dumps(first["source_items"], ensure_ascii=False)


def test_web_pills_are_distinguished_by_site():
    collector = _collect(_web_outcome(_rows()))
    names = [apply_source_naming(e)["source_name"] for e in collector.public_evidences()]
    keys = [apply_source_naming(e)["source_key"] for e in collector.public_evidences()]

    assert names == ["雪球", "Google 新闻", "IT之家"]
    assert keys == ["web:xueqiu.com", "web:news.google.com", "web:ithome.com"]
    assert len(set(names)) == len(names)


def test_google_news_link_uses_real_publisher_as_site():
    payload = apply_source_naming(
        {
            "channel": "web",
            "source_url": "https://news.google.com/rss/articles/abc?oc=5",
            "source_publisher": "同花顺",
        }
    )
    assert payload["source_name"] == "同花顺"
    assert payload["source_key"] == "web:同花顺"


def test_web_site_name_wins_over_mcp_server_label():
    payload = apply_source_naming(
        {
            "channel": "web",
            "server": "web-search",
            "source_name": "网页搜索",
            "source_url": "https://www.xueqiu.com/1",
        }
    )
    assert payload["source_name"] == "雪球"


def test_empty_web_result_is_not_citable():
    collector = _collect(_web_outcome([], count=0))

    assert collector.public_evidences() == []
    record = collector.records[0]
    assert record.evidence["empty_result"] is True
    observation = record.observation
    assert 'status="empty"' in observation
    assert "call=" not in observation
    assert "E16-" not in observation


def test_ifind_news_nested_string_payload_splits_into_rows():
    rows = [
        {"资讯标题": "华为下一代AI芯片HBM方案", "资讯内容": "自研宽接口", "日期": "2026-11-30", "URL": "https://a.example/1"},
        {"资讯标题": "任正非感谢特朗普", "资讯内容": "系统竞争", "日期": "2026-12-07", "URL": "https://b.example/2"},
        {"备注": "仅输出与查询内容强相关的资讯片段"},
    ]
    envelope = {
        "code": 1,
        "msg": "success",
        "data": {"data": json.dumps(rows, ensure_ascii=False)},
    }
    raw = json.dumps(envelope, ensure_ascii=False)
    outcome = ToolOutcome("ok", {"facts": [], "raw_text": raw}, None, 20, False, "华为 芯片", [])
    collector = EvidenceCollector(turn=3)
    collector.add_outcome(
        "mcp__ifind-news__search_news",
        {"query": "华为 芯片"},
        outcome,
        channel="ifind",
        source_kind="structured",
        source_kind_label="结构化数据",
        source_name="iFinD 资讯",
    )

    evidences = collector.public_evidences()
    assert len(evidences) == 2
    assert [e["source_title"] for e in evidences] == ["华为下一代AI芯片HBM方案", "任正非感谢特朗普"]
    assert evidences[0]["source_url"] == "https://a.example/1"
    assert evidences[0]["source_publisher"] == "a.example"
    assert evidences[0]["source_name"] == "iFinD 资讯"


def test_ifind_single_row_is_enriched_not_left_raw():
    rows = [{"资讯标题": "唯一一条", "URL": "https://c.example/3", "来源": "证券时报"}]
    raw = json.dumps({"code": 1, "data": json.dumps(rows, ensure_ascii=False)}, ensure_ascii=False)
    outcome = ToolOutcome("ok", {"facts": [], "raw_text": raw}, None, 5, False, "q", [])
    collector = EvidenceCollector(turn=4)
    collector.add_outcome(
        "mcp__ifind-news__search_news",
        {"query": "q"},
        outcome,
        channel="ifind",
        source_kind="structured",
        source_kind_label="结构化数据",
        source_name="iFinD 资讯",
    )

    evidences = collector.public_evidences()
    assert len(evidences) == 1
    assert evidences[0]["source_title"] == "唯一一条"
    assert evidences[0]["source_url"] == "https://c.example/3"
    assert evidences[0]["source_items"][0]["site"] == "证券时报"


def test_payload_business_failure_is_an_error_not_evidence():
    raw = json.dumps(
        {"status_code": -1, "data": None, "status_msg": "网页读取失败，请稍后重试"},
        ensure_ascii=False,
    )
    outcome = ToolOutcome("ok", {"facts": [], "raw_text": raw}, None, 30, False, "读取", [])
    collector = EvidenceCollector(turn=16)
    record = collector.add_outcome(
        "mcp__web-search__web_search",
        {"query": "读取 https://example.com"},
        outcome,
        channel="web",
        source_kind="search",
    )

    assert record.status == "bad_request"
    assert record.error_code == "TOOL_PAYLOAD_ERROR"
    assert "网页读取失败" in record.observation
    assert collector.public_evidences() == []
    assert collector.errors == ["TOOL_PAYLOAD_ERROR"]

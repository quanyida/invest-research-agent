import json

from agentscope.message import Msg, TextBlock, ToolCallBlock, ToolResultBlock
from agentscope.state import AgentState

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.answer_guard import guard_answer, verify_payload
from agent_service.agents.context import history_text
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.domain.events import EventBridge
from agent_service.agents.verify import strip_citations, verify_raw_answer
from agent_service.agents.evidence_collector import ToolOutcome


RAW_ANSWER = (
    "结论：甲公司收入保持增长 [E2-1]。\n"
    "依据：公开报道显示需求稳定 [E2-2]。\n"
    "关键数据：本期收入增长 [E2-1]。\n"
    "待确认：口径与后续变化仍需核验。"
)


def _outcome(evidence: dict) -> ToolOutcome:
    return ToolOutcome(
        status="ok",
        evidence=evidence,
        error_code=None,
        latency_ms=1,
        cached=False,
        query_text="test",
        upstream_calls=[],
        raw_text=str(evidence.get("raw_text") or ""),
    )


def test_raw_verification_accepts_only_current_evidence_ids():
    text, result = verify_raw_answer(RAW_ANSWER, [{"id": "E2-1"}, {"id": "E2-2"}])

    assert text == RAW_ANSWER
    assert result.passed
    assert result.mode == "raw"
    assert result.removed_citations == 0
    assert result.cited_fact_ids == ["E2-1", "E2-2"]


def test_raw_verification_removes_unknown_id_and_keeps_sentence():
    answer = (
        "结论：甲公司收入保持增长 [E2-1]。\n"
        "依据：这条判断来自不存在的证据 [E2-9]。\n"
        "关键数据：本期收入增长 [E2-1]。\n"
        "待确认：口径仍需核验。"
    )
    text, result = verify_raw_answer(answer, [{"id": "E2-1"}])

    assert "[E2-9]" not in text
    assert "这条判断来自不存在的证据" in text
    assert result.removed_citations == 1
    assert result.removed_citation_ids == ["E2-9"]
    assert not result.passed
    assert result.issues == ["已移除 1 条无法核实的引用"]


def test_raw_verification_strips_metadata_inside_brackets():
    answer = (
        "结论：甲公司收入保持增长 [E2-1，新浪财经，2025-12-03，https://example.com/a]。\n"
        "依据：公开报道显示需求稳定 [E2-2]。\n"
        "关键数据：本期收入增长。\n"
        "待确认：口径仍需核验。"
    )
    text, result = verify_raw_answer(answer, [{"id": "E2-1"}, {"id": "E2-2"}])

    assert "[E2-1]" in text
    assert "新浪财经" not in text
    assert "https://example.com/a" not in text
    assert result.normalized_citations == 1
    assert result.removed_citations == 0
    assert result.passed


def test_guard_raw_marks_unverified_when_citations_are_removed():
    answer = (
        "结论：甲公司收入保持增长 [E2-1]。\n"
        "依据：这条判断没有证据 [E2-9]。\n"
        "关键数据：本期收入增长 [E2-1]。\n"
        "待确认：口径仍需核验。"
    )
    result = guard_answer(
        answer,
        [{"id": "E2-1", "facts": []}],
        verify_numbers=False,
    )

    assert "[E2-9]" not in result.answer
    assert result.answer_quality == "unverified"
    assert not result.verify.passed
    assert verify_payload(result.verify)["removed_citations"] == 1


def test_guard_raw_keeps_clean_answer_passed():
    result = guard_answer(
        RAW_ANSWER,
        [{"id": "E2-1", "facts": []}, {"id": "E2-2", "facts": []}],
        verify_numbers=False,
    )

    assert result.answer == RAW_ANSWER
    assert result.verify.passed
    assert result.answer_quality == "normal"


def test_strip_citations_and_history_text_remove_stale_ids():
    text = "结论：上面提到 [E13-2，新浪财经，https://example.com]。"

    assert strip_citations(text) == "结论：上面提到 。"
    assert "[E13-2]" not in history_text(
        [{"role": "assistant", "content": text}]
    )
    assert "上面提到" in history_text([{"role": "assistant", "content": text}])


def test_history_messages_remove_stale_citations():
    messages = AgentScopeRunner._history_messages(
        [
            {"role": "user", "content": "上面的营销服务具体包括哪些"},
            {"role": "assistant", "content": "结论：包括 A、B [E13-2]。"},
        ]
    )

    assert len(messages) == 2
    assert "[E13-2]" not in messages[1].get_text_content()
    assert "包括 A、B" in messages[1].get_text_content()


def test_web_search_results_are_split_into_independent_evidence():
    items = [
        {
            "title": "来源一",
            "url": "https://one.example/a",
            "site": "one.example",
            "published_at": "2025-12-01",
            "snippet": "第一条",
        },
        {
            "title": "来源二",
            "url": "https://two.example/b",
            "site": "two.example",
            "published_at": "2025-12-02",
            "snippet": "第二条",
        },
        {
            "title": "来源三",
            "url": "https://three.example/c",
            "site": "three.example",
            "published_at": "2025-12-03",
            "snippet": "第三条",
        },
    ]
    evidence = {
        "raw_text": json.dumps(
            {"query": "测试", "results": items}, ensure_ascii=False
        ),
        "source_items": items,
        "facts": [],
    }

    collector = EvidenceCollector(turn=1)
    primary = collector.add_outcome(
        "mcp:web:search",
        {"query": "测试"},
        _outcome(evidence),
        channel="web",
        source_type="mcp",
        tool_id="mcp:web:search",
        source_kind="search",
        source_kind_label="网页搜索结果",
    )

    assert len(collector.records) == 3
    assert [record.evidence["id"] for record in collector.records] == [
        "E1-1",
        "E1-2",
        "E1-3",
    ]
    assert all(record.channel == "web" for record in collector.records)
    assert all(record.evidence["channel"] == "web" for record in collector.records)
    assert [record.evidence["source_title"] for record in collector.records] == [
        "来源一",
        "来源二",
        "来源三",
    ]
    assert len({record.split_group for record in collector.records}) == 1
    assert [record.is_primary for record in collector.records] == [True, False, False]
    assert primary.observation.count('call="E1-') == 3
    assert len(collector.audits()) == 1


def test_ifind_news_results_are_split_and_keep_channel():
    items = [
        {
            "资讯标题": "资讯一",
            "资讯内容": "内容一",
            "日期": "2025-12-01",
            "URL": "https://news.example/1",
        },
        {
            "资讯标题": "资讯二",
            "资讯内容": "内容二",
            "日期": "2025-12-02",
            "URL": "https://news.example/2",
        },
    ]
    envelope = {"code": 0, "data": json.dumps(items, ensure_ascii=False)}
    evidence = {
        "raw_text": json.dumps(envelope, ensure_ascii=False),
        "facts": [],
    }

    collector = EvidenceCollector(turn=2)
    collector.add_outcome(
        "mcp:ifind:news_search",
        {"query": "测试"},
        _outcome(evidence),
        channel="ifind",
        source_type="mcp",
        tool_id="mcp:ifind:news_search",
        source_kind="news",
        source_kind_label="资讯",
    )

    assert len(collector.records) == 2
    assert [record.evidence["id"] for record in collector.records] == [
        "E2-1",
        "E2-2",
    ]
    assert all(record.channel == "ifind" for record in collector.records)
    assert all(record.evidence["channel"] == "ifind" for record in collector.records)
    assert [record.evidence["source_title"] for record in collector.records] == [
        "资讯一",
        "资讯二",
    ]
    assert len(collector.audits()) == 1


def test_event_bridge_emits_one_tool_end_for_split_group():
    items = [
        {
            "title": "来源一",
            "url": "https://one.example/a",
            "site": "one.example",
            "published_at": "2025-12-01",
            "snippet": "第一条",
        },
        {
            "title": "来源二",
            "url": "https://two.example/b",
            "site": "two.example",
            "published_at": "2025-12-02",
            "snippet": "第二条",
        },
    ]
    evidence = {
        "raw_text": json.dumps(
            {"query": "测试", "results": items}, ensure_ascii=False
        ),
        "source_items": items,
        "facts": [],
    }
    collector = EvidenceCollector(turn=1)
    primary = collector.add_outcome(
        "mcp:web:search",
        {"query": "测试"},
        _outcome(evidence),
        channel="web",
        source_type="mcp",
        tool_id="mcp:web:search",
        source_kind="search",
        source_kind_label="网页搜索结果",
    )
    bridge = EventBridge(collector)

    events = bridge.record_events(primary)
    names = [name for name, _ in events]

    assert names == ["tool_start", "evidence", "evidence", "tool_end"]
    assert all(
        payload["evidence"]["channel"] == "web"
        for name, payload in events
        if name == "evidence"
    )

def test_raw_numbers_are_not_verified_by_citation_existence():
    answer = "净利润折合约1.2亿元，估值10倍至12倍[E1-1]。"
    result = guard_answer(answer, [{"id": "E1-1", "raw_text": "公告"}])
    assert result.answer == answer
    assert result.answer_quality == "unverified"
    assert result.verify.number_count == 3
    assert result.quality_issues == [{"code": "unverified_number", "count": 3}]


def test_partial_tool_failure_keeps_valid_source():
    result = guard_answer("公告已发布[E1-1]。", [{"id": "E1-1"}], errors=["HTTP_429"])
    assert result.answer_quality == "partial"
    assert result.verify.cited_fact_ids == ["E1-1"]
    assert result.quality_issues == [{"code": "tool_failure", "reasons": ["HTTP_429"]}]


def test_bad_citation_payload_not_logged_or_bound_to_valid_prefix():
    result = guard_answer("已发布[E1-1secret]。", [{"id": "E1-1"}])
    assert result.answer == "已发布。"
    assert result.verify.removed_citations == 1
    assert not result.verify.cited_fact_ids
    assert "secret" not in str(verify_payload(result.verify))

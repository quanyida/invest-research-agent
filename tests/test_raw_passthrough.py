from types import SimpleNamespace

import pytest
from agent_service.agents.answer_format import answer_is_complete
from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.context import build_agent_system_prompt
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.evidence_collector import ToolOutcome


RAW = '{"code":0,"data":{"answer":"|证券代码|证券简称|\\n|603268.SH|松发股份|"}}'


def _outcome() -> ToolOutcome:
    return ToolOutcome(
        status="ok",
        evidence={
            "as_of_label": "iFinD 原始返回",
            "raw_text": RAW,
            "facts": [],
        },
        error_code=None,
        latency_ms=1,
        cached=False,
        query_text="松发股份",
        upstream_calls=[],
        raw_text=RAW,
    )


def test_raw_observation_passes_content_text_verbatim():
    collector = EvidenceCollector(turn=1)
    record = collector.add_outcome("ifind.stock_financials", {"query": "松发股份"}, _outcome())

    assert RAW in record.observation
    assert 'call="E1-1"' in record.observation
    assert collector.public_evidences()[0]["raw_text"] == RAW


def test_raw_mode_skips_fact_verification():
    result = guard_answer(
        "结论：松发股份的原始数据已返回 [E1-1]。\n关键数字：见原始数据。\n正文：未做二次解析。\n边界：口径与缺失：原始返回。分歧：未取到多机构观点。",
        [{"id": "E1-1", "raw_text": RAW, "facts": []}],
        verify_numbers=False,
    )

    assert result.verify.passed
    assert result.verify.mode == "raw"


def test_raw_prompt_tells_agent_to_read_original_payload():
    ctx = SimpleNamespace(
        settings=SimpleNamespace(max_tool_calls=4, raw_passthrough=True),
        turn=1,
        allowed_tools=["ifind.stock_financials"],
    )
    prompt = build_agent_system_prompt(ctx)

    assert "<tool_observation> 是工具原文" in prompt
    assert "程序没有抽取字段" in prompt
    assert "不设工具调用次数上限" not in prompt
    assert "第" not in prompt or "轮" not in prompt


def test_raw_timeout_no_digest():
    with pytest.raises(RuntimeError, match="INCOMPLETE_ANSWER") as exc:
        guard_answer("", [{"id": "E1-1", "channel": "ifind", "raw_text": RAW}])
    assert "松发股份" not in str(exc.value)


def test_answer_completeness_accepts_free_structure():
    plain = (
        "结论：" + "甲" * 20 + "\n依据：" + "乙" * 20
        + "\n关键数据：" + "丙" * 20 + "\n待确认：" + "丁" * 20
    )
    marked = (
        "## 结论\n" + "甲" * 20 + "\n## 依据\n" + "乙" * 20
        + "\n## 关键数据\n" + "丙" * 20 + "\n## 待确认\n" + "丁" * 20
    )
    assert answer_is_complete(plain)
    assert answer_is_complete(marked)
    assert answer_is_complete("结论：只有开头")
    assert not answer_is_complete("结论：")


def test_draft_is_not_replaced_by_unrelated_raw_material():
    draft = "结论：安克创新 2026 年前三季度收入暂不能确认。"
    result = guard_answer(draft, [{"id": "E1-1", "raw_text": RAW}])
    assert result.answer == draft
    assert result.answer_quality == "unverified"


def test_no_tool_history_reuse_for_direct_answer():
    result = guard_answer("深度分析下安克创新[E1-1]", [])
    assert result.answer == "深度分析下安克创新"
    assert result.verify.removed_citation_ids == ["E1-1"]


def test_followup_keeps_scope_and_only_current_evidence():
    result = guard_answer("公司上财年毛利，单位百万美元[E1-1][E2-3]。",
                          [{"id": "E2-3", "raw_text": "中报毛利"}])
    assert result.answer == "公司上财年毛利，单位百万美元[E2-3]。"
    assert result.verify.cited_fact_ids == ["E2-3"]


def test_invalid_citation_is_not_a_timeout():
    result = guard_answer("未取到[E1-9]。", [{"id": "E1-1"}])
    assert result.answer == "未取到。"
    assert result.quality_issues[0]["code"] == "invalid_citation"

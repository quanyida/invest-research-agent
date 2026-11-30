# -*- coding: utf-8 -*-
"""Phase 4b：规则式结构化记忆抽取。"""
from __future__ import annotations

import uuid

from agent_service.memory import item_extraction, memory_items

RUN = uuid.UUID("44444444-4444-4444-4444-444444444444")
MESSAGE = uuid.UUID("55555555-5555-5555-5555-555555555555")


def _kinds(drafts):
    return [draft.kind for draft in drafts]


def test_extracts_conclusion_from_atx_heading_and_strips_citation():
    drafts = item_extraction.extract_memory_items(
        "毛利率怎么样",
        "## 核心结论\n毛利率同比提升 2.1 个百分点 [E3-1]。\n",
        run_id=RUN,
        message_id=MESSAGE,
    )

    assert _kinds(drafts) == [memory_items.KIND_CONCLUSION]
    assert drafts[0].content == "毛利率同比提升 2.1 个百分点 。"
    assert "[E3-1]" not in drafts[0].content


def test_maps_supported_heading_kinds():
    answer = (
        "## 关键假设\n需求维持增长\n\n"
        "## 研究口径\n按单季口径\n\n"
        "## 核心结论\n毛利率改善\n\n"
        "## 投资建议\n维持增持\n\n"
        "## 未决问题\n需跟踪下一季\n"
    )
    drafts = item_extraction.extract_memory_items(
        "分析一下", answer, run_id=RUN, message_id=MESSAGE
    )

    assert _kinds(drafts) == [
        memory_items.KIND_HYPOTHESIS,
        memory_items.KIND_SCOPE,
        memory_items.KIND_CONCLUSION,
        memory_items.KIND_DECISION,
        memory_items.KIND_OPEN_QUESTION,
    ]


def test_bold_heading_supported():
    drafts = item_extraction.extract_memory_items(
        "q", "**关键假设**\n需求平稳\n", run_id=RUN, message_id=MESSAGE
    )
    assert _kinds(drafts) == [memory_items.KIND_HYPOTHESIS]
    assert drafts[0].content == "需求平稳"


def test_cjk_numbered_heading_supported():
    drafts = item_extraction.extract_memory_items(
        "q", "一、核心结论\n利润改善\n", run_id=RUN, message_id=MESSAGE
    )
    assert _kinds(drafts) == [memory_items.KIND_CONCLUSION]
    assert drafts[0].content == "利润改善"


def test_inline_label_used_when_no_headings():
    drafts = item_extraction.extract_memory_items(
        "q", "结论：毛利率改善。", run_id=RUN, message_id=MESSAGE
    )
    assert _kinds(drafts) == [memory_items.KIND_CONCLUSION]
    assert drafts[0].content == "毛利率改善。"


def test_scope_from_question_with_marker():
    drafts = item_extraction.extract_memory_items(
        "请按单季口径分析英伟达，时间范围 2024Q1-2024Q4",
        "## 结论\n需求强劲\n",
        run_id=RUN,
        message_id=MESSAGE,
    )
    kinds = _kinds(drafts)
    assert kinds[0] == memory_items.KIND_SCOPE
    assert "口径" in drafts[0].content
    assert memory_items.KIND_CONCLUSION in kinds


def test_no_scope_without_marker():
    drafts = item_extraction.extract_memory_items(
        "分析英伟达财报", "## 结论\n需求强劲\n", run_id=RUN, message_id=MESSAGE
    )
    assert _kinds(drafts) == [memory_items.KIND_CONCLUSION]


def test_no_source_anchor_returns_empty():
    drafts = item_extraction.extract_memory_items(
        "q", "## 结论\n需求强劲\n", run_id=None, message_id=None
    )
    assert drafts == []


def test_untaken_answer_returns_no_items():
    drafts = item_extraction.extract_memory_items(
        "分析英伟达", "未取到", run_id=RUN, message_id=MESSAGE
    )
    assert drafts == []


def test_content_is_truncated():
    body = "结论内容" * 200
    drafts = item_extraction.extract_memory_items(
        "q", f"## 结论\n{body}\n", run_id=RUN, message_id=MESSAGE
    )
    assert len(drafts[0].content) <= item_extraction.MAX_ITEM_CHARS + 1


def test_batch_is_capped():
    answer = "\n".join(
        f"## 结论{i}\n不同结论内容{i}\n" for i in range(9)
    )
    drafts = item_extraction.extract_memory_items(
        "q", answer, run_id=RUN, message_id=MESSAGE
    )
    assert len(drafts) == item_extraction.MAX_ITEMS_PER_TURN


def test_batch_dedupes_same_content():
    answer = "## 结论\n毛利率改善\n\n## 总结\n毛利率改善\n"
    drafts = item_extraction.extract_memory_items(
        "q", answer, run_id=RUN, message_id=MESSAGE
    )
    assert len(drafts) == 1


def test_bullet_takes_first_item():
    drafts = item_extraction.extract_memory_items(
        "q",
        "## 结论\n- 第一条 [E1-1]\n- 第二条\n",
        run_id=RUN,
        message_id=MESSAGE,
    )
    assert drafts[0].content == "第一条"


def test_draft_carries_source_anchors():
    drafts = item_extraction.extract_memory_items(
        "q", "## 结论\n毛利率改善\n", run_id=RUN, message_id=MESSAGE, turn=3
    )
    draft = drafts[0]
    assert draft.source_run_id == RUN
    assert draft.source_message_id == MESSAGE
    assert draft.source_turn == 3
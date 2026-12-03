# -*- coding: utf-8 -*-
"""Memory Context Builder：相关选择、预算裁剪与降级行为。"""
from __future__ import annotations

from agent_service.memory.context_builder import (
    MemoryBudget,
    _render_items,
    build_memory_context,
    estimate_tokens,
    select_segments,
    select_topics,
)

def _topic(index: int, summary: str, *, start_segment=None, end_segment=None):
    start = start_segment if start_segment is not None else (index - 1) * 5 + 1
    end = end_segment if end_segment is not None else index * 5
    return {
        "topic_index": index,
        "start_segment": start,
        "end_segment": end,
        "start_turn": (start - 1) * 10 + 1,
        "end_turn": end * 10,
        "summary": summary,
    }

def _segment(index: int, summary: str):
    return {
        "segment_index": index,
        "start_turn": (index - 1) * 10 + 1,
        "end_turn": index * 10,
        "summary": summary,
    }

def _item(kind: str, content: str, *, dedupe_key=None):
    return {
        "kind": kind,
        "content": content,
        "status": "ACTIVE",
        "dedupe_key": dedupe_key,
    }

def test_estimate_tokens_counts_cjk_and_ascii():
    assert estimate_tokens("") == 0
    assert estimate_tokens("中文") == 2
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcd中文") == 3

def test_select_topics_prefers_relevant_topic():
    topics = [_topic(1, "光伏产能扩张"), _topic(2, "毛利率持续改善")]

    selected, dropped = select_topics(topics, "毛利率怎么样", max_topics=2)

    assert [item["topic_index"] for item in selected] == [2]
    assert selected[0]["relevance"] > 0
    assert [item["topic_index"] for item in dropped] == [1]

def test_select_topics_falls_back_to_latest_without_match():
    topics = [_topic(1, "光伏产能"), _topic(3, "半导体库存"), _topic(2, "消费复苏")]

    selected, dropped = select_topics(topics, "zzzz", max_topics=2)

    assert [item["topic_index"] for item in selected] == [3]
    assert selected[0]["relevance"] == 0.0
    assert len(dropped) == 2

def test_select_topics_respects_max_topics():
    topics = [
        _topic(1, "毛利率改善"),
        _topic(2, "毛利率下滑"),
        _topic(3, "毛利率稳定"),
    ]

    selected, dropped = select_topics(topics, "毛利率", max_topics=2)

    assert len(selected) == 2
    assert len(dropped) == 1

def test_select_segments_respects_max_segments():
    segments = [
        _segment(1, "毛利率改善"),
        _segment(2, "毛利率下滑"),
        _segment(3, "毛利率稳定"),
    ]

    selected, dropped = select_segments(segments, "毛利率", max_segments=2)

    assert len(selected) == 2
    assert len(dropped) == 1

def test_segment_loader_only_receives_selected_topics():
    loader_calls: list[list[int]] = []

    def loader(selected):
        loader_calls.append([int(item["topic_index"]) for item in selected])
        return [_segment(1, "毛利率改善")]

    built = build_memory_context(
        question="毛利率",
        overview="",
        topics=[_topic(1, "毛利率改善"), _topic(2, "光伏产能")],
        budget=MemoryBudget(max_topics=1, max_segments=2),
        segment_loader=loader,
    )

    assert loader_calls == [[1]]
    assert built.stats["injected_segments"][0]["segment_index"] == 1

def test_history_recall_failure_is_recorded_not_raised():
    def broken(_payload):
        raise RuntimeError("api unavailable")

    built = build_memory_context(
        question="毛利率",
        overview="",
        items=[_item("fact", "毛利率改善")],
        budget=MemoryBudget(items_tokens=0),
        history_recall=broken,
    )

    assert built.stats["needs_history_recall"] is True
    assert built.stats["history_recall_status"] == "error:RuntimeError"
    assert built.block == ""

def test_history_recall_success_is_budgeted():
    def recall(_payload):
        return "历史原文" * 50

    built = build_memory_context(
        question="毛利率",
        overview="",
        items=[_item("fact", "毛利率改善")],
        budget=MemoryBudget(max_total_tokens=200, items_tokens=0),
        history_recall=recall,
    )

    assert built.stats["history_recall_status"] == "ok"
    assert built.stats["history_recall_tokens"] > 0
    assert built.stats["estimated_tokens"] <= 260

def test_render_items_does_not_drop_long_clipped_content():
    items = [_item("fact", "甲" * 500)]

    block, stats = _render_items(
        items,
        max_items=5,
        token_budget=2000,
        include_summary_derived=True,
    )

    assert stats["injected_count"] == 1
    assert stats["dropped"] == []
    assert "甲" in block

def test_render_items_reports_duplicate_key_as_dropped():
    items = [
        _item("fact", "毛利率改善"),
        _item("fact", "毛利率改善"),
    ]

    _block, stats = _render_items(
        items,
        max_items=5,
        token_budget=2000,
        include_summary_derived=True,
    )

    assert stats["injected_count"] == 1
    assert len(stats["dropped"]) == 1

def test_zero_topic_budget_drops_topics():
    built = build_memory_context(
        question="毛利率",
        overview="",
        topics=[_topic(1, "毛利率改善")],
        budget=MemoryBudget(topics_tokens=0),
    )

    assert built.stats["injected_topics"] == []
    assert built.block == ""

def test_total_budget_clips_overview():
    # 新格式要预留 <business_memory_context> 外壳（约 140 token），
    # 因此这里给 300 token 总预算，确保 overview 仍会进入并被裁剪。
    budget = MemoryBudget(max_total_tokens=300, overview_tokens=300)

    built = build_memory_context(
        question="q",
        overview="甲" * 1000,
        budget=budget,
    )

    assert built.stats["overview_clipped"] is True
    assert built.stats["truncated_by_budget"] is True
    assert built.stats["estimated_tokens"] <= 330
    assert "…" in built.block

def test_recent_text_reserves_budget():
    built = build_memory_context(
        question="q",
        overview="",
        recent_text="【第1轮】问题\n答案\n" * 100,
        budget=MemoryBudget(max_total_tokens=400, recent_tokens=20),
    )

    assert built.stats["recent_clipped"] is True
    assert built.stats["recent_tokens"] == 20

def test_relevant_topic_beats_newest_topic_in_context():
    topics = [
        _topic(1, "毛利率下滑"),
        _topic(2, "光伏产能扩张"),
        _topic(3, "半导体库存周期"),
    ]

    built = build_memory_context(
        question="毛利率",
        overview="",
        topics=topics,
        budget=MemoryBudget(max_topics=1),
    )

    assert built.stats["injected_topics"][0]["topic_index"] == 1
    assert "光伏" not in built.block
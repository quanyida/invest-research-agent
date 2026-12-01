# -*- coding: utf-8 -*-
"""500 轮规模的分层摘要上下文：注入数量与查询范围必须有界。"""
from __future__ import annotations

from agent_service.memory.context_builder import MemoryBudget, build_memory_context
from agent_service.memory.topic_summaries import topic_index_for_segment

SECTORS = ["光伏", "半导体", "消费", "医药", "汽车", "银行", "地产", "军工", "有色", "化工"]

def _segments() -> list[dict[str, object]]:
    rows = []
    for index in range(1, 51):
        sector = SECTORS[(index - 1) % len(SECTORS)]
        keyword = "毛利率" if 11 <= index <= 15 else sector
        rows.append(
            {
                "segment_index": index,
                "start_turn": (index - 1) * 10 + 1,
                "end_turn": index * 10,
                "summary": f"阶段{index} {keyword} 变化",
                "summary_version": 1,
            }
        )
    return rows

def _topics() -> list[dict[str, object]]:
    rows = []
    for index in range(1, 11):
        start = (index - 1) * 5 + 1
        end = index * 5
        sector = SECTORS[(index - 1) % len(SECTORS)]
        body = "主题3 毛利率 分析" if index == 3 else f"第{index}阶段 {sector} 产能 扩张"
        rows.append(
            {
                "topic_index": index,
                "start_segment": start,
                "end_segment": end,
                "start_turn": (start - 1) * 10 + 1,
                "end_turn": end * 10,
                "summary": body,
                "summary_version": 1,
                "needs_rebuild": False,
                "status": "ACTIVE",
            }
        )
    return rows

def _items() -> list[dict[str, object]]:
    return [
        {
            "kind": "fact",
            "content": f"事实{i}：毛利率改善",
            "status": "ACTIVE",
            "dedupe_key": f"fact-{i}",
        }
        for i in range(1, 6)
    ]

def test_fifty_segments_map_to_ten_topics_without_overlap():
    seen: set[int] = set()
    for index in range(1, 51):
        topic = topic_index_for_segment(index, 5)
        assert 1 <= topic <= 10
        seen.add(topic)
    assert seen == set(range(1, 11))

def test_500_turn_context_injects_bounded_relevant_memory():
    segments = _segments()
    topics = _topics()
    loaded: list[list[int]] = []

    def loader(selected):
        indexes: list[int] = []
        for topic in selected:
            indexes.extend(range(int(topic["start_segment"]), int(topic["end_segment"]) + 1))
        loaded.append(indexes)
        return [row for row in segments if row["segment_index"] in indexes]

    budget = MemoryBudget(
        max_total_tokens=900,
        overview_tokens=150,
        items_tokens=150,
        topics_tokens=250,
        segments_tokens=200,
        recent_tokens=100,
        max_topics=2,
        max_segments=2,
        max_items=10,
    )

    built = build_memory_context(
        question="主题3 毛利率",
        overview="会话研究对象：新能源产业链。当前结论：毛利率改善。",
        items=_items(),
        topics=topics,
        recent_text="【第99轮】问\n答\n【第100轮】问\n答",
        budget=budget,
        segment_loader=loader,
    )

    assert built.stats["injected_topics"][0]["topic_index"] == 3
    assert len(built.stats["injected_topics"]) <= 2
    assert len(built.stats["injected_segments"]) <= 2
    assert built.stats["estimated_tokens"] <= 950
    # Only the selected topic's five L1 rows may be loaded, never all 50.
    assert loaded == [[11, 12, 13, 14, 15]]
    assert "主题3 毛利率" in built.block
    assert "第7阶段" not in built.block

def test_500_turn_context_falls_back_to_latest_topic_when_unrelated():
    segments = _segments()
    topics = _topics()
    loaded: list[list[int]] = []

    def loader(selected):
        indexes: list[int] = []
        for topic in selected:
            indexes.extend(range(int(topic["start_segment"]), int(topic["end_segment"]) + 1))
        loaded.append(indexes)
        return [row for row in segments if row["segment_index"] in indexes]

    built = build_memory_context(
        question="zzzz",
        overview="",
        topics=topics,
        budget=MemoryBudget(max_topics=2, max_segments=2),
        segment_loader=loader,
    )

    assert built.stats["injected_topics"][0]["topic_index"] == 10
    assert loaded == [[46, 47, 48, 49, 50]]
    assert len(built.stats["injected_segments"]) <= 2
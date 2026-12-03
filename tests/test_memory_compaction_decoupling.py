# -*- coding: utf-8 -*-
"""Compaction 与业务长期记忆解耦。

改造前：``AgentState.summary`` 非空 → ``_build_memory_context`` 直接返回空块，
system 不再注入任何业务记忆，压缩之后 worker 写的新条目全部看不到。

改造后：summary 只承担短期上下文压缩；业务记忆每轮按最新数据库状态组装，
快照已覆盖的轮次（``covered_through``）过滤掉以免重复，之后的新内容照常注入。
"""
from __future__ import annotations

from types import SimpleNamespace

from agent_service.agents.agentscope_runtime import _compaction_snapshot
from agent_service.memory.context_builder import MemoryBudget, build_memory_context
from agent_service.memory.history_context import summary_covered_turn


def _topic(index: int, summary: str, start_turn: int, end_turn: int):
    return {
        "topic_index": index,
        "start_segment": (start_turn - 1) // 10 + 1,
        "end_segment": (end_turn - 1) // 10 + 1,
        "start_turn": start_turn,
        "end_turn": end_turn,
        "summary": summary,
    }


def _segment(index: int, summary: str, start_turn: int, end_turn: int):
    return {
        "segment_index": index,
        "start_turn": start_turn,
        "end_turn": end_turn,
        "summary": summary,
    }


def _item(kind: str, content: str, *, turn: int | None = None):
    return {
        "kind": kind,
        "content": content,
        "status": "ACTIVE",
        "dedupe_key": content,
        "source_turn": turn,
    }


def _build(**kwargs):
    defaults = dict(
        question="中际旭创 800G 毛利率",
        overview="",
        items=(),
        topics=(),
        segments=(),
        budget=MemoryBudget(),
    )
    defaults.update(kwargs)
    return build_memory_context(**defaults)


def test_snapshot_header_carries_covered_turn():
    ctx = SimpleNamespace(
        memory_overview_block="会话总览正文：前 100 轮围绕光模块出货与毛利率。",
        memory_overview_covered_turn=100,
    )

    snapshot = _compaction_snapshot(ctx)

    assert snapshot.startswith("【早期对话摘要（第1-100轮）】")
    assert summary_covered_turn(snapshot) == 100
    assert "光模块出货与毛利率" in snapshot


def test_snapshot_without_overview_stays_empty():
    ctx = SimpleNamespace(memory_overview_block="", memory_overview_covered_turn=0)
    assert _compaction_snapshot(ctx) == ""


# --- 场景 A：summary 非空时业务记忆仍然注入 -------------------------------


def test_summary_present_still_injects_latest_memory():
    built = _build(
        covered_through=100,
        overview_covered_turn=100,
        overview="前 100 轮的会话总览",
        items=[_item("conclusion", "中际旭创 800G 毛利率环比提升 2.3pct", turn=101)],
        topics=[_topic(1, "光模块出货节奏", 1, 50)],
        segments=[_segment(1, "早期阶段摘要", 1, 10)],
    )

    assert built.block
    assert "800G 毛利率环比提升" in built.block
    assert built.stats["injected_items"] == 1
    assert built.stats["status"] == "ok"


# --- 场景 B：压缩后新增的轮次，后续请求能用到 -----------------------------


def test_turns_after_compaction_reach_next_request():
    built = _build(
        covered_through=100,
        overview_covered_turn=110,
        overview="总览已更新到第 110 轮：新增北美客户拉货。",
        items=[
            _item("conclusion", "第 105 轮确认北美客户追加订单", turn=105),
            _item("open_question", "第 108 轮遗留：汇率对毛利率的影响待核", turn=108),
        ],
        segments=[
            _segment(11, "第101-110轮：中际旭创 800G 出货与毛利率复盘", 101, 110)
        ],
    )

    assert "北美客户追加订单" in built.block
    assert "汇率对毛利率" in built.block
    assert "<segment_summaries>" in built.block
    assert "中际旭创 800G 出货与毛利率复盘" in built.block
    assert built.stats["injected_segments"][0]["end_turn"] == 110


# --- 场景 C：快照已覆盖的历史不重复注入 -----------------------------------


def test_history_already_in_snapshot_is_not_duplicated():
    built = _build(
        covered_through=100,
        overview_covered_turn=100,
        overview="前 100 轮总览（与快照同一份）",
        items=[],
        topics=[_topic(1, "旧主题：产能扩张", 1, 100)],
        segments=[_segment(1, "旧阶段摘要", 1, 10)],
    )

    assert "前 100 轮总览" not in built.block
    assert "旧主题：产能扩张" not in built.block
    assert "旧阶段摘要" not in built.block
    assert built.stats["overview_skipped"] == "covered_by_summary"
    assert built.stats["covered_topics_skipped"] == 1
    assert built.stats["covered_segments_skipped"] == 1


def test_overview_newer_than_snapshot_is_injected():
    built = _build(
        covered_through=100,
        overview_covered_turn=110,
        overview="快照之后的新进展：北美客户拉货",
    )

    assert "快照之后的新进展" in built.block
    assert built.stats["overview_skipped"] == ""


def test_structured_items_are_always_injected_even_when_old():
    """条目是精炼结论，不在压缩快照里；按 ACTIVE 注入，不按轮次过滤。"""
    built = _build(
        covered_through=100,
        items=[_item("scope", "统一按 800G 口径统计", turn=3)],
    )

    assert "统一按 800G 口径统计" in built.block
    assert built.stats["injected_items"] == 1

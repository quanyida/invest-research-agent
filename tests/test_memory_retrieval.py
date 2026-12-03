# -*- coding: utf-8 -*-
"""统一记忆检索引擎（retrieval.py）与渲染入口的纯函数测试。

不依赖真实 PostgreSQL：SQL 绑定层用 FakeDB 返回预置行，只验证
"候选召回 → 评分 → 过滤 → 去重 → 排序 → 渲染"的行为契约。
"""
from __future__ import annotations

import re

from agent_service.memory import context_builder, retrieval
from agent_service.memory.retrieval import (
    RetrievalWeights,
    RetrievedMemory,
    SOURCE_HISTORY,
    SOURCE_ITEM,
    SOURCE_OVERVIEW,
    SOURCE_SEGMENT,
    SOURCE_TOPIC,
    build_query,
    resolve_source_types,
    retrieve_memories,
)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class FakeDB:
    """按 SQL 特征返回预置行；顺手记录执行过的语句供断言。"""

    def __init__(self, handler):
        self.handler = handler
        self.queries: list[tuple[str, dict]] = []

    def execute(self, statement, params):
        sql = str(statement)
        self.queries.append((sql, params))
        return _Result(list(self.handler(sql, params) or []))


def _item_row(id_, content, *, importance=0.5, confidence=0.8, turn=1, kind="conclusion"):
    return {
        "id": id_,
        "kind": kind,
        "content": content,
        "confidence": confidence,
        "importance": importance,
        "source_message_id": f"m-{id_}",
        "source_run_id": None,
        "source_turn": turn,
        "source_ref": None,
        "updated_at": None,
    }


def _segment_row(index, summary, *, start=1, end=1):
    return {
        "segment_index": index,
        "start_turn": start,
        "end_turn": end,
        "summary": summary,
        "summary_version": 1,
    }


def _topic_row(index, summary, *, start_seg=1, end_seg=1, start=1, end=1):
    return {
        "topic_index": index,
        "start_segment": start_seg,
        "end_segment": end_seg,
        "start_turn": start,
        "end_turn": end,
        "summary": summary,
        "summary_version": 1,
    }


# --- 查询解析 -------------------------------------------------------------


def test_build_query_keeps_chinese_phrase_and_fragments():
    spec = build_query("中际旭创毛利率是多少")

    assert "中际旭创毛利率是多少" in spec.tokens or "毛利率" in spec.tokens
    assert any(token in spec.tokens for token in ("毛利", "利率"))
    assert spec.cleaned


def test_build_query_strips_chinese_stopwords():
    spec = build_query("帮我看看这个票的目标价")

    assert "帮我" not in spec.tokens
    assert "这个" not in spec.tokens
    assert any("目标价" in token for token in spec.tokens)


def test_build_query_extracts_entities():
    spec = build_query("NVDA 2025年毛利率40.74%，给17倍估值合理吗")

    assert "NVDA" in spec.entities
    assert "2025" in spec.entities
    assert any("40.74" in entity for entity in spec.entities)
    assert any("17" in entity for entity in spec.entities)


def test_build_query_empty_is_safe():
    spec = build_query("")

    assert spec.tokens == ()
    assert spec.entities == ()
    assert spec.has_signal is False


def test_resolve_source_types_aliases():
    assert set(resolve_source_types("both")) == {SOURCE_SEGMENT, SOURCE_TOPIC}
    assert SOURCE_HISTORY in resolve_source_types("history")
    assert SOURCE_HISTORY not in resolve_source_types(None, mode="auto")


# --- 场景：相关性与 importance 的取舍 -------------------------------------


def _db_with_items(rows):
    def handler(sql, params):
        if "conversation_memory_items" in sql:
            return rows
        return []

    return FakeDB(handler)


def test_relevant_beats_high_importance_irrelevant():
    rows = [
        _item_row("noise", "用户喜欢短线交易", importance=1.0, turn=1),
        _item_row("hit", "中际旭创毛利率有两个口径，不可混用", importance=0.2, turn=2),
    ]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="中际旭创的毛利率",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=3,
    )

    assert result.memories
    assert result.memories[0].memory_id == "item:hit"
    # 有相关候选时，relevance=0 的高 importance 条目不得挤占
    assert all(
        memory.metadata.get("relevance", 0) > 0 for memory in result.memories
    )


def test_entity_miss_does_not_inject_unrelated_items():
    rows = [
        _item_row("a", "中际旭创研发费用率约3.78%"),
        _item_row("b", "中际旭创估值处于板块中军"),
    ]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="NVDA 的目标价和止损位",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=3,
    )

    assert result.retrieval_stats["entity_miss"] is True
    assert result.memories == []


def test_entity_miss_keeps_critical_global_items():
    rows = [
        _item_row("rule", "用户要求所有标的必须先给止损位", importance=0.95),
        _item_row("misc", "中际旭创研发费用率约3.78%", importance=0.4),
    ]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="NVDA 的目标价和止损位",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=3,
    )

    assert [memory.memory_id for memory in result.memories] == ["item:rule"]
    assert result.memories[0].metadata["global_background"] is True


# --- 场景：多类型合并、去重、L2→L1 ---------------------------------------


def test_merge_dedupes_same_content_across_sources():
    def handler(sql, params):
        if "conversation_memory_items" in sql:
            return [_item_row("x", "毛利率口径不可混用")]
        if "conversation_summary_segments" in sql:
            return [_segment_row(1, "毛利率口径不可混用")]
        return []

    result = retrieve_memories(
        FakeDB(handler),
        conversation_id="c",
        query="毛利率口径",
        tenant_id="t",
        user_id="u",
        source_types=["structured_items", "segments"],
        top_k=5,
        latest_turn=3,
    )

    assert len(result.memories) == 1


def test_topic_hit_expands_relevant_segments_only():
    def handler(sql, params):
        if "conversation_topic_summaries" in sql:
            return [_topic_row(1, "讨论中际旭创毛利率与研发费用", start_seg=1, end_seg=3)]
        if "segment_index = any" in sql:
            return [
                _segment_row(1, "毛利率两个口径：40.74% 与 42.79%", start=1, end=2),
                _segment_row(2, "顺带聊了港股打新费率", start=3, end=3),
            ]
        return []

    result = retrieve_memories(
        FakeDB(handler),
        conversation_id="c",
        query="毛利率口径",
        tenant_id="t",
        user_id="u",
        source_types="topics",
        top_k=5,
        latest_turn=3,
    )

    expanded = [
        memory
        for memory in result.memories
        if memory.metadata.get("expanded_from") == SOURCE_TOPIC
    ]
    assert expanded
    assert all("毛利率" in memory.content for memory in expanded)
    assert not any("港股打新" in memory.content for memory in result.memories)


def test_all_sources_empty_returns_empty_result_without_raising():
    result = retrieve_memories(
        FakeDB(lambda sql, params: []),
        conversation_id="c",
        query="任何问题",
        tenant_id="t",
        user_id="u",
        top_k=3,
        latest_turn=3,
    )

    assert result.memories == []
    assert result.retrieval_stats["empty_result"] is True
    assert result.retrieval_stats["errors"] == []


def test_db_failure_degrades_to_overview():
    class BoomDB:
        def execute(self, statement, params):
            raise RuntimeError("db down")

    result = retrieve_memories(
        BoomDB(),
        conversation_id="c",
        query="毛利率",
        tenant_id="t",
        user_id="u",
        source_types="all",
        top_k=3,
        overview="会话总览：讨论中际旭创毛利率",
        latest_turn=3,
    )

    assert [memory.source_type for memory in result.memories] == [
        SOURCE_OVERVIEW
    ]
    assert "RuntimeError" in result.retrieval_stats["errors"]


def test_queries_always_scope_tenant_and_active_status():
    db = _db_with_items([])
    retrieve_memories(
        db,
        conversation_id="c",
        query="毛利率",
        tenant_id="tenant-1",
        user_id="user-1",
        source_types=["structured_items", "segments", "topics"],
        top_k=3,
        latest_turn=3,
    )

    sqls = [sql for sql, _ in db.queries]
    assert sqls
    for sql in sqls:
        assert "tenant_id = :tid" in sql
        assert "user_id = :uid" in sql
        assert "status = 'ACTIVE'" in sql
    assert all(params["tid"] == "tenant-1" for _, params in db.queries)
    assert all(params["uid"] == "user-1" for _, params in db.queries)


def test_empty_query_falls_back_to_recent_without_error():
    rows = [_item_row("r", "最近一条结论", turn=3)]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=3,
        latest_turn=3,
    )

    assert [memory.memory_id for memory in result.memories] == ["item:r"]


# --- 评分 -----------------------------------------------------------------


def test_score_is_deterministic_and_weight_normalized():
    spec = build_query("毛利率口径")
    memory = RetrievedMemory(
        memory_id="item:1",
        source_type=SOURCE_ITEM,
        content="毛利率有两个口径，不可混用",
        importance=0.6,
        confidence=0.9,
        source_refs=["message:1"],
        metadata={"end_turn": 3},
    )
    first = retrieval.score_memory(
        memory, spec, latest_turn=3, weights=RetrievalWeights().normalized()
    )
    second = retrieval.score_memory(
        memory, spec, latest_turn=3, weights=RetrievalWeights().normalized()
    )

    assert first == second
    assert 0.0 < first <= 1.0


def test_recency_prefers_recent_when_relevance_equal():
    spec = build_query("毛利率")
    weights = RetrievalWeights().normalized()
    old = RetrievedMemory(
        memory_id="item:old",
        source_type=SOURCE_ITEM,
        content="毛利率",
        metadata={"end_turn": 1},
    )
    new = RetrievedMemory(
        memory_id="item:new",
        source_type=SOURCE_ITEM,
        content="毛利率",
        metadata={"end_turn": 10},
    )
    old_score = retrieval.score_memory(
        old, spec, latest_turn=10, weights=weights
    )
    new_score = retrieval.score_memory(
        new, spec, latest_turn=10, weights=weights
    )

    assert new_score > old_score


# --- 渲染入口 -------------------------------------------------------------


def test_build_context_from_retrieval_renders_sections():
    result = retrieval.RetrievalResult(
        memories=[
            RetrievedMemory(
                memory_id="overview",
                source_type=SOURCE_OVERVIEW,
                content="总览正文",
                metadata={"end_turn": 3},
            ),
            RetrievedMemory(
                memory_id="item:1",
                source_type=SOURCE_ITEM,
                content="毛利率两个口径不可混用",
                importance=0.8,
                confidence=0.9,
                metadata={"kind": "conclusion", "source_turn": 2, "relevance": 0.9},
                relevance_score=0.9,
            ),
            RetrievedMemory(
                memory_id="segment:1",
                source_type=SOURCE_SEGMENT,
                content="阶段正文",
                metadata={"segment_index": 1, "start_turn": 1, "end_turn": 2},
                relevance_score=0.7,
            ),
        ],
        total_candidates=3,
        selected_count=3,
        retrieval_stats={"query": "毛利率"},
    )

    built = context_builder.build_context_from_retrieval(
        result=result,
        question="毛利率是多少",
        budget=context_builder.MemoryBudget(),
    )

    assert "总览正文" in built.block
    assert "毛利率两个口径不可混用" in built.block
    assert "阶段正文" in built.block
    assert built.stats["retrieval"]["query"] == "毛利率"


def test_build_context_pre_ranked_keeps_retrieval_order():
    result = retrieval.RetrievalResult(
        memories=[
            RetrievedMemory(
                memory_id="topic:2",
                source_type=SOURCE_TOPIC,
                content="检索排第一的主题",
                metadata={"topic_index": 2, "start_turn": 1, "end_turn": 9},
                relevance_score=0.9,
            ),
            RetrievedMemory(
                memory_id="topic:1",
                source_type=SOURCE_TOPIC,
                content="本地关键词更爱的主题",
                metadata={"topic_index": 1, "start_turn": 1, "end_turn": 9},
                relevance_score=0.4,
            ),
        ],
        selected_count=2,
        retrieval_stats={},
    )

    built = context_builder.build_context_from_retrieval(
        result=result,
        question="毛利率",
        budget=context_builder.MemoryBudget(max_topics=1),
    )

    assert "检索排第一的主题" in built.block
    assert "本地关键词更爱的主题" not in built.block


def test_both_entry_points_select_same_top_memory():
    rows = [
        _item_row("hit", "中际旭创毛利率两个口径", importance=0.3),
        _item_row("noise", "用户喜欢短线", importance=0.9),
    ]
    db = _db_with_items(rows)
    result = retrieve_memories(
        db,
        conversation_id="c",
        query="毛利率",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=3,
        latest_turn=3,
    )
    built = context_builder.build_context_from_retrieval(
        result=result, question="毛利率", budget=context_builder.MemoryBudget()
    )

    top = result.memories[0]
    assert top.content in built.block
    assert "用户喜欢短线" not in built.block


# --- 12.1 场景 A-E：人工标注记忆 -------------------------------------------


def test_scenario_a_reason_for_bullish_view():
    rows = [
        _item_row("view", "看好中际旭创的理由：800G 出货超预期，毛利率环比改善", turn=2),
        _item_row("noise", "中际旭创注册地在苏州", turn=3),
    ]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="之前为什么看好中际旭创？",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=5,
    )

    assert result.memories[0].memory_id == "item:view"
    # 只含公司名的条目可以进候选，但必须排在"看好理由"之后
    assert result.memories[0].relevance_score >= result.memories[-1].relevance_score


def test_scenario_b_gross_margin_logic_not_company_noise():
    rows = [
        _item_row("logic", "毛利率改善逻辑：产品结构升级 + 800G 占比提升", turn=2),
        _item_row("noise", "中际旭创是光模块厂商", turn=3),
    ]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="之前讨论的毛利率改善逻辑是什么？",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=5,
    )

    assert result.memories
    assert result.memories[0].memory_id == "item:logic"
    assert all("光模块厂商" not in memory.content for memory in result.memories)


def test_scenario_c_year_metric_value_ranks_first():
    rows = [
        _item_row("y2025", "2025年前三季度营业收入 382.4 亿元，同比增长 30%", turn=4),
        _item_row("y2024", "2024年全年营业收入 238.6 亿元", turn=1),
    ]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="之前讨论的 2024 年营收是多少？",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=5,
    )

    assert result.memories[0].memory_id == "item:y2024"


def test_scenario_d_user_preference_on_valuation():
    rows = [
        _item_row("pref", "用户要求估值一律用 PE 历史分位判断，不看绝对市值", kind="scope", turn=1),
        _item_row("fact", "中际旭创 2025 年研发费用 16.15 亿元", turn=3),
    ]
    result = retrieve_memories(
        _db_with_items(rows),
        conversation_id="c",
        query="我之前对估值方法有什么要求？",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=5,
    )

    assert result.memories
    assert result.memories[0].memory_id == "item:pref"


def test_scenario_e_early_window_when_hits_are_truncated():
    """命中有 80 条打满上限时，补最早窗口，否则"很久之前"永远召回不到。"""
    recent = [
        _item_row(f"recent-{index}", f"近期记忆 {index}：毛利率口径讨论", turn=100 + index)
        for index in range(80)
    ]
    early = [_item_row("ancient", "最早一轮：毛利率口径的原始约定", turn=1)]

    def handler(sql, params):
        if "conversation_memory_items" not in sql:
            return []
        if "order by source_turn asc" in sql:
            return early
        return recent

    result = retrieve_memories(
        FakeDB(handler),
        conversation_id="c",
        query="很久之前讨论的毛利率口径是什么",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=180,
    )

    assert "item:ancient" in [memory.memory_id for memory in result.memories]


def test_early_window_not_queried_when_hits_below_limit():
    rows = [_item_row("only", "毛利率口径", turn=2)]
    seen: list[str] = []

    def handler(sql, params):
        seen.append(sql)
        return rows if "conversation_memory_items" in sql else []

    retrieve_memories(
        FakeDB(handler),
        conversation_id="c",
        query="毛利率口径",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=5,
    )

    assert not any("order by source_turn asc" in sql for sql in seen)


def test_source_expansion_adds_related_sibling_items():
    def handler(sql, params):
        if "source_message_id = any" in sql:
            return [
                _item_row("sib-hit", "同一消息：毛利率两个口径不可混用", turn=2),
                _item_row("sib-noise", "同一消息：公司注册地苏州", turn=2),
            ]
        if "conversation_memory_items" in sql:
            return [_item_row("root", "毛利率口径存在争议", turn=2)]
        return []

    rows = handler("select from conversation_memory_items", {})
    result = retrieve_memories(
        FakeDB(handler),
        conversation_id="c",
        query="毛利率口径",
        tenant_id="t",
        user_id="u",
        source_types="structured_items",
        top_k=5,
        latest_turn=5,
    )

    ids = [memory.memory_id for memory in result.memories]
    assert "item:root" in ids
    assert "item:sib-hit" in ids
    assert "item:sib-noise" not in ids
    expanded = [
        memory
        for memory in result.memories
        if memory.metadata.get("expanded_from") == "source_message"
    ]
    assert expanded and expanded[0].source_refs

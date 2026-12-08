# -*- coding: utf-8 -*-
"""记忆服务 v2（抽取 / 冲突 / 混合检索）的单元测试。

memory-service 不在 tests 的搜索路径上，这里显式加进去。
全部是纯函数测试：不连库、不调模型。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MEM_DIR = ROOT / "services" / "memory-service"
if str(MEM_DIR) not in sys.path:
    sys.path.insert(0, str(MEM_DIR))

from memsvc import ranking, text  # noqa: E402
from memsvc.manager import (  # noqa: E402
    Candidate,
    decide,
    entity_key,
    normalize_candidate,
)
from memsvc.store import _merge  # noqa: E402

from agent_service.agents import memory_extractor as extractor  # noqa: E402


# ---------------- 关键词侧 ----------------


def test_keyword_terms_keeps_codes_and_tickers():
    terms = text.keyword_terms("688981 中芯国际的先进封装怎么看 NVDA")
    assert "688981" in terms
    assert "NVDA" in terms
    assert "先进" in terms and "封装" in terms
    assert len(terms) <= text.MAX_TERMS


def test_keyword_terms_drops_stop_bigrams_and_dupes():
    terms = text.keyword_terms("我的英伟达英伟达")
    assert "我的" not in terms
    assert terms.count("英伟") == 1


def test_like_patterns_escapes_wildcards():
    assert text.like_patterns(["50%_"]) == ["%50\\%\\_%"]


# ---------------- 融合与排序 ----------------


def test_rrf_prefers_items_found_by_both_routes():
    fused = ranking.rrf_fuse(["a", "b"], ["b", "c"])
    assert fused["b"] > fused["a"] > fused["c"]
    assert set(ranking.normalize(fused)) == {"a", "b", "c"}
    assert max(ranking.normalize(fused).values()) == pytest.approx(1.0)


def test_recency_weight_is_flat_for_profile_and_decays_for_viewpoint():
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    old = now - timedelta(days=180)
    assert ranking.recency_weight(old, kind="profile", now=now) == 1.0
    assert ranking.recency_weight(old, kind="viewpoint", now=now) == pytest.approx(0.5)
    assert ranking.recency_weight(None, kind="viewpoint", now=now) == 1.0
    assert ranking.decay_half_life_days("profile") is None


def test_final_score_rewards_importance_and_freshness():
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    fresh = ranking.final_score(
        rrf_norm=0.5, importance=0.9, created_at=now, kind="viewpoint", now=now
    )
    stale = ranking.final_score(
        rrf_norm=0.5,
        importance=0.9,
        created_at=now - timedelta(days=540),
        kind="viewpoint",
        now=now,
    )
    assert fresh > stale


# ---------------- 冲突判定 ----------------


def _viewpoint(ticker="NVDA", dimension="valuation", sentiment="bearish", importance=0.8):
    return Candidate(
        kind="viewpoint",
        content="测试观点",
        importance=importance,
        metadata={"ticker": ticker, "dimension": dimension, "sentiment": sentiment},
    )


def test_agent_generated_viewpoint_is_dropped():
    cand = Candidate(
        kind="viewpoint",
        content="模型自己的结论",
        metadata={"ticker": "NVDA", "dimension": "valuation"},
        source="agent_generated",
    )
    assert decide(cand, []).action == "drop"


def test_different_dimensions_coexist():
    cand = _viewpoint(dimension="fundamental", sentiment="bullish")
    existing = [{"id": "old", "metadata": {"ticker": "NVDA", "dimension": "valuation",
                                           "sentiment": "bearish"}}]
    assert decide(cand, existing).action == "insert"


def test_same_dimension_opposite_polarity_supersedes():
    cand = _viewpoint(sentiment="bullish")
    existing = [{"id": "old", "metadata": {"ticker": "NVDA", "dimension": "valuation",
                                           "sentiment": "bearish"}}]
    decision = decide(cand, existing)
    assert decision.action == "supersede"
    assert decision.supersede_ids == ("old",)


def test_same_dimension_same_polarity_appends():
    cand = _viewpoint(sentiment="bullish")
    existing = [{"id": "old", "metadata": {"ticker": "NVDA", "dimension": "valuation",
                                           "sentiment": "bullish"}}]
    assert decide(cand, existing).action == "insert"


def test_entityless_viewpoint_does_not_touch_other_tickers():
    cand = _viewpoint(ticker=None, sentiment="bullish")
    existing = [{"id": "old", "metadata": {"ticker": "NVDA", "dimension": "valuation",
                                           "sentiment": "bearish"}}]
    assert decide(cand, existing).action == "insert"


def test_low_importance_episode_is_dropped():
    cand = Candidate(kind="episode", content="闲聊", importance=0.1)
    assert decide(cand, []).action == "drop"


def test_near_duplicate_dedupes():
    cand = _viewpoint()
    decision = decide(cand, [], near_duplicate_id="dup", near_duplicate_score=0.97)
    assert decision.action == "dedupe"
    assert decision.dedupe_id == "dup"


def test_normalize_candidate_rejects_unknown_kind():
    assert normalize_candidate({"kind": "thought", "content": "x"}) is None
    ok = normalize_candidate({"kind": "viewpoint", "content": "看好", "source": "nope"})
    assert ok is not None and ok.source == "user_explicit"
    assert entity_key({"theme": "ai算力"}) == "AI算力"


# ---------------- 抽取器 ----------------


@pytest.mark.parametrize(
    "question",
    [
        "什么是ROE？",
        "刚才你说的第二点是什么意思？",
        "NVDA 现在多少倍PE",
        "嗯",
    ],
)
def test_rule_filter_skips_non_memory(question):
    assert extractor.worth_extracting(question) is False


@pytest.mark.parametrize(
    "question",
    [
        "我主要关注科技股，不太碰周期",
        "以后分析股票时优先考虑现金流",
        "我比较看好英伟达未来两年，但觉得现在估值太高",
        "帮我记住我只做A股",
    ],
)
def test_rule_filter_accepts_memory_signals(question):
    assert extractor.worth_extracting(question) is True


def test_parse_extraction_handles_fence_and_clamps():
    raw = """```json
    [{"kind": "viewpoint", "content": "用户看好英伟达未来两年",
      "importance": 1.8, "metadata": {"ticker": "nvda", "dimension": "valuation"}},
     {"kind": "thought", "content": "非法类型"}]
    ```"""
    items = extractor.parse_extraction(raw)
    assert len(items) == 1
    assert items[0]["importance"] == 1.0
    assert items[0]["source"] == "user_explicit"
    assert items[0]["metadata"]["dimension"] == "valuation"


def test_parse_extraction_rejects_garbage_and_assistant_voice():
    assert extractor.parse_extraction("抱歉，我不能") == []
    assert extractor.parse_extraction('```{"kind":"profile"}```') == []
    raw = '[{"kind":"profile","content":"助手认为用户偏好科技股"}]'
    assert extractor.parse_extraction(raw) == []


def test_parse_extraction_defaults_viewpoint_dimension():
    raw = '[{"kind":"viewpoint","content":"用户看好半导体设备"}]'
    item = extractor.parse_extraction(raw)[0]
    assert item["metadata"]["dimension"] == "fundamental"


def test_parse_extraction_caps_items():
    raw = '[{"kind":"fact","content":"用户持有%s"}]' % "，用户持有".join("ABCDE")
    assert len(extractor.parse_extraction(raw, max_items=1)) == 1


def test_query_hints_extracts_ticker_and_kind():
    hints = extractor.query_hints("688981 这只票你怎么看")
    assert hints["ticker"] == "688981"
    assert hints["kinds"] == ["viewpoint"]
    assert extractor.query_hints("帮我看看今天的行情") == {}


def test_extract_memories_skips_llm_when_rule_filter_rejects():
    calls: list[Any] = []

    def fake_complete(*args, **kwargs):
        calls.append(args)
        return "[]"

    import asyncio

    result = asyncio.run(
        extractor.extract_memories(object(), "什么是PE？", "市盈率。", complete=fake_complete)
    )
    assert result == []
    assert calls == []


def test_extract_memories_parses_llm_output():
    class Result:
        content = '[{"kind":"viewpoint","content":"用户看好英伟达两年","metadata":{"ticker":"NVDA","dimension":"horizon","sentiment":"bullish"}}]'

    import asyncio

    result = asyncio.run(
        extractor.extract_memories(
            object(),
            "我比较看好英伟达未来两年",
            "英伟达 blah",
            complete=lambda *a, **k: Result(),
        )
    )
    assert len(result) == 1
    assert result[0]["kind"] == "viewpoint"
    assert result[0]["metadata"]["ticker"] == "NVDA"


def test_extract_memories_swallows_llm_error():
    import asyncio

    def boom(*args, **kwargs):
        raise RuntimeError("network down")

    assert asyncio.run(
        extractor.extract_memories(object(), "我偏好低估值", "好", complete=boom)
    ) == []


# ---------------- 混合检索融合 ----------------


def _row(rid: str, **kwargs):
    base = {
        "id": rid,
        "content": f"内容{rid}",
        "kind": "viewpoint",
        "importance": 0.7,
        "created_at": datetime.now(timezone.utc),
        "distance": None,
    }
    base.update(kwargs)
    return base


def test_merge_keeps_keyword_hit_below_semantic_gate():
    vector_rows = [_row("v1", distance=0.1)]
    keyword_rows = [_row("k1", distance=None)]
    merged = _merge(vector_rows, keyword_rows, top_k=5, min_score=0.9)
    ids = {item["id"] for item in merged}
    assert "k1" in ids          # 关键词精确命中，语义分低也保留
    assert "v1" in ids


def test_merge_filters_pure_vector_rows_below_gate():
    vector_rows = [_row("v1", distance=0.9)]  # cosine 0.1 < 0.45
    assert _merge(vector_rows, [], top_k=5, min_score=0.45) == []


def test_merge_keeps_vector_order_and_only_backfills_keyword():
    """关键词命中不参与排序竞争：向量序优先，只在不足 top_k 时补位。

    LongMemEval-S 实测：关键词路与向量路等权 RRF 会把 recall@1 从 0.4807
    打到 0.1624，所以这里锁死「补位而非融合」的语义。
    """
    rows = [_row(f"x{i}", distance=0.2 + i * 0.05) for i in range(6)]
    keyword_rows = [_row("x3")]
    merged = _merge(rows, keyword_rows, top_k=3, min_score=None)
    assert [item["id"] for item in merged] == ["x0", "x1", "x2"]
    assert merged[0]["matched_keyword"] is False
    assert all(item["score"] >= merged[-1]["score"] for item in merged)


def test_merge_backfills_keyword_when_vector_not_enough():
    rows = [_row("v1", distance=0.1)]
    keyword_rows = [_row("k1"), _row("k2")]
    merged = _merge(rows, keyword_rows, top_k=3, min_score=None)
    assert [item["id"] for item in merged] == ["v1", "k1", "k2"]
    assert merged[1]["matched_keyword"] is True


def test_merge_backfill_can_be_disabled():
    rows = [_row("v1", distance=0.1)]
    merged = _merge(rows, [_row("k1")], top_k=3, min_score=None, keyword_backfill=False)
    assert [item["id"] for item in merged] == ["v1"]

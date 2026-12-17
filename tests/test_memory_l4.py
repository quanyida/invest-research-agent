"""REQ-MEM-002. Offline checks for L4 memory retrieval."""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/memory-service"))
from memsvc.v3.l4 import complete_query, keywords, pack_context, policy, token_cost
from memsvc.v3.repository import MemoryV3Repository


@pytest.mark.parametrize("question", ["重点分析估值", "它呢？", "如果未来 AI 算力需求下降呢？"])
def test_followup_is_request_local(question):
    history = ["AAPL", "谢谢。分析英伟达 NVDA，期限三年。再见", "重点分析估值"]
    query, task = complete_query(question, history)
    assert query.endswith(question)
    assert "NVDA" in task and "三年" in task
    assert "AAPL" not in task and "谢谢" not in task
    assert complete_query(question, []) == (question, "")
    assert "NVDA" not in complete_query(question, ["分析 MSFT"])[0]


@pytest.mark.parametrize("question", ["那 AAPL 呢？", "研究新能源汽车", "换个话题", "分析微软"])
def test_complete_or_switched_question_is_preserved(question):
    assert complete_query(question, ["研究 NVDA"]) == (question, "")


def test_alias_and_multi_term_lexical_recall():
    terms = keywords("请分析英伟达，" + "市场" * 500 + "，先进封装和芯片")
    assert {"NVDA", "英伟达", "先进封装", "芯片"} <= set(terms)
    assert len(terms) <= 32


def test_profiles_dedup_and_evidence():
    rows = [dict(content=text, dimension="risk", source_request="abc")
            for text in ("今天加仓", "只投低风险资产", "高风险")]
    note = dict(memory_type="user_profile", subject="投资画像", confidence=1,
                content="只投低风险资产。", source_request="abc")
    doc = dict(title="配置", node_key="strategy:allocation", summary="只投低风险资产", version=2,
               evidence=[{"request_id": "abc"}])
    text, counts, usage = pack_context(rows, [doc], [note], 1800, "chat", "")
    assert text.count("只投低风险资产") == 1 and "高风险" not in text and "今天" not in text
    assert "source_request=abc" in text and counts["knowledge"] == 1
    assert usage["knowledge_sources"][0]["evidence"] == doc["evidence"]


def test_shared_limits_and_whole_sources(monkeypatch):
    monkeypatch.setenv("MEMSVC_L4_CHAT_TOKENS", "260")
    monkeypatch.setenv("MEMSVC_L4_RESEARCH_TOKENS", "600")
    hits = [dict(memory_type="hypothesis", subject="NVDA", confidence=.9, content=f"假设{i}" + "增长" * 8,
                 source_request=f"ref-{i}") for i in range(10)]
    sizes = []
    for mode in ("chat", "research"):
        text, counts, usage = pack_context([dict(content="稳健")], [], hits, policy(mode).chars, mode, "NVDA")
        assert token_cost(text) == sum(usage["section_tokens"].values()) <= policy(mode).tokens
        assert text.count("source_request=ref-") == counts["relevant_memories"]
        assert "稳健" in text and "[TASK_CONTEXT]" in text
        sizes.append(counts["relevant_memories"])
    assert 0 < sizes[0] < sizes[1]


def test_research_changes_priority_not_only_size():
    repo = MemoryV3Repository(MagicMock())
    repo._profiles = AsyncMock(return_value=[])
    repo._pages = AsyncMock(return_value=[])
    hits = [dict(id=i, source_request=str(i), memory_type=kind, subject="NVDA",
                 content=str(i), confidence=.9, source_kind="user_explicit")
            for i, kind in enumerate(("user_viewpoint", "research_conclusion"))]
    for mode, first in [("chat", 0), ("research", 1)]:
        repo.hybrid_search = AsyncMock(return_value=[dict(x) for x in hits])
        result = asyncio.run(repo.assemble_context(user_id="u", tenant_id="t", query="NVDA",
                                                  embedding=None, task_type=mode))
        assert result["text"].index(hits[first]["memory_type"]) < result["text"].index(hits[1-first]["memory_type"])


def test_personal_conclusion_survives_chat_budget_without_hijacking_fact_queries():
    repo = MemoryV3Repository(MagicMock())
    repo._profiles = AsyncMock(return_value=[])
    repo._pages = AsyncMock(return_value=[])
    for query, decision in [("宁德时代我跟踪下来什么结论", True), ("宁德时代毛利率", False)]:
        hits = [dict(id=i, source_request=str(i), memory_type="fact", subject="300750",
                     content=f"宁德时代毛利率第{i}季", confidence=.95, source_kind="user_explicit")
                for i in range(5)]
        hits.append(dict(id=6, source_request="6", memory_type="user_viewpoint", subject="300750",
                         dimension="buy_intent", content="我暂时不买", confidence=.8, source_kind="user_explicit"))
        repo.hybrid_search = AsyncMock(return_value=hits)
        result = asyncio.run(repo.assemble_context(user_id="u", tenant_id="t", query=query, embedding=None))
        assert ("我暂时不买" in result["text"]) == decision

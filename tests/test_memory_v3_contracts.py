"""Pure contract tests for V3 extraction and Dreaming parsers."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEM_DIR = ROOT / "services" / "memory-service"
if str(MEM_DIR) not in sys.path:
    sys.path.insert(0, str(MEM_DIR))

from memsvc.v3.extraction import _parse as parse_extraction, _split_full_text  # noqa: E402
from memsvc.v3.dreaming import _parse as parse_dreaming  # noqa: E402


def test_extraction_parser_accepts_json_array_and_code_fence():
    payload = [{"memory_type": "user_profile", "content": "用户偏好长期投资"}]
    assert parse_extraction("```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```") == payload


def test_extraction_parser_rejects_non_array():
    try:
        parse_extraction('{"items": []}')
    except ValueError:
        pass
    else:
        raise AssertionError("expected invalid extraction payload to fail")


def test_dreaming_parser_accepts_structured_output():
    payload = {"fixes": [], "nodes": [{"node_key": "stock:NVDA"}], "edges": []}
    assert parse_dreaming(json.dumps(payload)) == payload


def test_schema_has_no_session_index_and_keeps_l2_append_only():
    """建库脚本就是当前形状：L1 不落表，L2 追加式。"""
    schema = (MEM_DIR / "sql" / "schema.sql").read_text(encoding="utf-8")
    # L1 只在 API Service 的 messages 里，记忆库不保留任何会话索引副本
    assert "CREATE TABLE IF NOT EXISTS transcript_refs" not in schema
    assert "CREATE TABLE IF NOT EXISTS mem_turns" not in schema
    assert "CREATE TABLE IF NOT EXISTS memory_items_v3" in schema
    assert "UNIQUE(user_id, logical_key, version)" in schema
    assert "CREATE TABLE IF NOT EXISTS memory_events_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS knowledge_edges_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS knowledge_events_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS memory_jobs_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS dreaming_cursors_v3" in schema


def test_long_transcript_chunking_is_lossless_with_overlap():
    source = ("用户长期投资偏好。" * 900)
    chunks = _split_full_text(source, max_chars=1000, overlap=100)
    assert len(chunks) > 1
    # Every source character is represented in the ordered overlapping chunks.
    rebuilt = chunks[0]
    for chunk in chunks[1:]:
        overlap = min(100, len(rebuilt), len(chunk))
        while overlap and rebuilt[-overlap:] != chunk[:overlap]:
            overlap -= 1
        rebuilt += chunk[overlap:]
    assert rebuilt == source


def _context(profiles=(), docs=(), hits=(), budget=200, query="芯片"):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from memsvc.v3.repository import MemoryV3Repository

    store = MagicMock()
    conn = store._pool.acquire.return_value.__aenter__.return_value
    conn.cursor = MagicMock()
    cur = conn.cursor.return_value.__aenter__.return_value
    cur.fetchall = AsyncMock(return_value=[{"content": p} for p in profiles])
    repo = MemoryV3Repository(store)
    repo.hybrid_search = AsyncMock(return_value=list(hits))
    repo.search_knowledge = AsyncMock(return_value=list(docs))
    result = asyncio.run(repo.assemble_context(
        user_id="u", tenant_id="t", embedding=None, task_type="research",
        query=query, budget=budget,
    ))
    if not query.strip():
        repo.hybrid_search.assert_not_called()
        repo.search_knowledge.assert_not_called()
    assert result["chars"] == len(result["text"]) <= budget
    return result


def test_long_profile_and_summary_leave_room_for_evidence_and_page_key():
    doc = dict(title="芯片", node_key="chip", summary="背景" * 500, body="")
    hit = dict(memory_type="research_conclusion", subject="芯片", confidence=0.9,
               content="库存下降", source_request="req-1")
    result = _context(["偏好" * 500, "长期"], [doc], [hit])
    assert "库存下降 (source_request=req-1)" in result["text"]
    assert "（chip）" in result["text"]
    assert "长期" in result["text"]
    assert result["counts"] == dict(profile=1, knowledge=1, relevant_memories=1)


def test_preload_is_small_and_unique_even_without_query():
    result = _context(["长期", "长期", "稳健", "短线", "分散"], query="", budget=1800)
    assert result["text"].count("长期") == 1
    assert result["counts"]["profile"] <= 3


def test_oversized_hit_does_not_hide_shorter_evidence():
    hit = dict(memory_type="fact", subject="芯片", confidence=1, source_request="r")
    result = _context(hits=[dict(hit, content="长" * 500), dict(hit, content="短")])
    assert "短 (source_request=r)" in result["text"]
    assert result["counts"]["relevant_memories"] == 1


def test_research_priority_and_optional_page_details():
    doc = dict(title="芯片", node_key="chip", summary="库存周期", body="全文",
               neighbors=[{"title": "设备"}])
    fact = dict(memory_type="fact", subject="芯片", confidence=1, content="数据", rrf_score=1)
    conclusion = dict(fact, memory_type="research_conclusion", content="复苏", rrf_score=0.1)
    text = _context(docs=[doc], hits=[fact, conclusion], budget=1800)["text"]
    assert text.index("复苏") < text.index("数据")
    assert "（chip）：库存周期；关联：设备" in text
    assert "全文" not in text

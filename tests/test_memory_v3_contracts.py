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
from memsvc.v3.extraction import normalize_ticker  # noqa: E402
from memsvc.v3.extraction import normalize_ticker  # noqa: E402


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


def test_ticker_normalization_is_format_only_and_rejects_guesses():
    assert normalize_ticker("300750.SZ") == "300750"
    assert normalize_ticker("00700.HK") == "00700.HK"
    assert normalize_ticker("NVDA") == "NVDA"
    assert normalize_ticker("MOS") == "MOS"
    assert normalize_ticker("600519.MO") is None
    assert normalize_ticker("茅台") is None


def test_extract_prompt_distinguishes_user_kept_report_fact_from_live_quote():
    from memsvc.v3.extraction import EXTRACT_SYSTEM
    assert "用户明确要求记住的财报/事件数据可以抽" in EXTRACT_SYSTEM
    assert "不得猜代码" in EXTRACT_SYSTEM


def test_ticker_normalization_is_format_only_and_rejects_guesses():
    assert normalize_ticker("300750.SZ") == "300750"
    assert normalize_ticker("00700.HK") == "00700.HK"
    assert normalize_ticker("NVDA") == "NVDA"
    assert normalize_ticker("MOS") == "MOS"
    assert normalize_ticker("600519.MO") is None
    assert normalize_ticker("茅台") is None


def test_extract_prompt_distinguishes_user_kept_report_fact_from_live_quote():
    from memsvc.v3.extraction import EXTRACT_SYSTEM
    assert "用户明确要求记住的财报/事件数据可以抽" in EXTRACT_SYSTEM
    assert "不得猜代码" in EXTRACT_SYSTEM


def test_dreaming_parser_accepts_structured_output():
    payload = {"fixes": [], "nodes": [{"node_key": "stock:NVDA"}], "edges": []}
    assert parse_dreaming(json.dumps(payload)) == payload


def test_schema_has_searchable_l1_turn_index_and_keeps_l2_append_only():
    """L1 holds a bounded retrieval index; API DB remains the transcript source."""
    schema = (MEM_DIR / "sql" / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS transcript_turns_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS transcript_refs" not in schema
    assert "CREATE TABLE IF NOT EXISTS mem_turns" not in schema
    assert "CREATE TABLE IF NOT EXISTS memory_items_v3" in schema
    assert "UNIQUE(tenant_id, user_id, logical_key, version)" in schema
    assert "CREATE TABLE IF NOT EXISTS memory_events_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS knowledge_edges_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS knowledge_events_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS memory_jobs_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS dreaming_cursors_v3" in schema
    assert "UNIQUE(tenant_id,user_id,node_key)" in schema
    assert "tenant_id text NOT NULL" in schema[schema.index("CREATE TABLE IF NOT EXISTS knowledge_nodes_v3"):]


def test_tenant_node_migration_checks_duplicates_before_changing_unique_key():
    migration=(MEM_DIR / "sql" / "migrations" / "008_tenant_scoped_knowledge_nodes.sql").read_text(encoding="utf-8")
    assert "HAVING count(*) > 1" in migration
    assert "tenant_id IS NULL" in migration
    assert "RAISE EXCEPTION" in migration
    assert "uq_knowledge_nodes_tenant_user_key" in migration


def test_dreaming_schema_keys_are_tenant_scoped():
    schema=(MEM_DIR / "sql" / "schema.sql").read_text(encoding="utf-8")
    jobs=schema[schema.index("CREATE UNIQUE INDEX IF NOT EXISTS uq_memjobs_one_dream_per_tenant_user"):schema.index("-- Dreaming consumes")]
    cursor=schema[schema.index("CREATE TABLE IF NOT EXISTS dreaming_cursors_v3"):schema.index("INSERT INTO memory_v3_schema_version")]
    assert "ON memory_jobs_v3(tenant_id,user_id)" in jobs
    assert "PRIMARY KEY(tenant_id,user_id)" in cursor
    migration=(MEM_DIR / "sql" / "migrations" / "009_tenant_scoped_dreaming.sql").read_text(encoding="utf-8")
    assert "active Dreaming jobs without tenant_id" in migration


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


def test_l4_marks_research_conclusion_as_historical():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from datetime import datetime, timezone
    from memsvc.v3.repository import MemoryV3Repository
    store=MagicMock()
    conn=store._pool.acquire.return_value.__aenter__.return_value
    conn.cursor=MagicMock()
    cur=conn.cursor.return_value.__aenter__.return_value
    cur.fetchall=AsyncMock(return_value=[])
    repo=MemoryV3Repository(store)
    repo.hybrid_search=AsyncMock(return_value=[dict(memory_type="research_conclusion",subject="NVDA",
        confidence=0.9,content="推理需求增长",source_request="r1",rrf_score=0.2,
        created_at=datetime.now(timezone.utc))])
    repo.search_knowledge=AsyncMock(return_value=[])
    result=asyncio.run(repo.assemble_context(user_id="u",tenant_id="t",query="NVDA",
        embedding=None,task_type="research",budget=1800))
    assert "历史记忆" in result["text"]
    assert "source_request=r1" in result["text"]


def test_report_does_not_inherit_company_across_unknown_names():
    from memsvc.v3.semantics import financial_facts
    rows = list(financial_facts("中际旭创2026Q3毛利率40.74%，未登记科技毛利率36.8%，Q2毛利率35%", 2026))
    assert len(rows) == 1 and "40.74" in rows[0]["content"]
    assert len(list(financial_facts("中际旭创2026Q3毛利率40%，Q2毛利率38%", 2026))) == 2


def test_questions_and_reported_opinions_are_not_assertions():
    from memsvc.v3.extraction import _assertion_quote
    from memsvc.v3.semantics import financial_facts
    assert not list(financial_facts("中际旭创2026Q2毛利率38.1%吗", 2026))
    assert not _assertion_quote("我看过一篇研报，认为护城河被低估", "护城河被低估")
    assert _assertion_quote("研报看空，但我看好茅台", "我看好茅台")


def test_scnet_chunks_even_with_old_batch_setting():
    import asyncio
    from unittest.mock import AsyncMock
    from memsvc.embedding import OpenAICompatibleEmbedder

    async def run():
        client = OpenAICompatibleEmbedder(base_url="https://api.scnet.cn/api/llm/v1",
                                          api_key="fake", batch_size=16)
        try:
            client._embed_chunk = AsyncMock(return_value=[])
            await client.embed(["test"] * 11)
            assert [len(call.args[0]) for call in client._embed_chunk.await_args_list] == [5, 5, 1]
        finally:
            await client.aclose()

    asyncio.run(run())


def test_anchored_report_followup_requires_unique_subject():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from memsvc.v3.repository import MemoryV3Repository

    async def run():
        store = MagicMock()
        conn = store._pool.acquire.return_value.__aenter__.return_value
        conn.cursor = MagicMock()
        cur = conn.cursor.return_value.__aenter__.return_value
        repo = MemoryV3Repository(store)
        previous = [{"request_id": "r", "conversation_id": "old",
                     "index_text": "用户：二季度毛利率26.1%"}]
        for rows, result in [([("300750",)], ("300750", "r")),
                             ([("300750",), ("300308",)], (None, None))]:
            cur.fetchall = AsyncMock(side_effect=[previous, rows])
            assert await repo.previous_company("u", "t", "new", "2026-08-05",
                                               "两个季度看下来，我暂时不买") == result

    asyncio.run(run())

"""Pure contract tests for V3 extraction and Dreaming parsers."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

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
    assert not _assertion_quote("光伏现在还是产能过剩吗？还是我说过不碰", "我说过不碰")
    assert _assertion_quote("光伏现在还是产能过剩吗？我明确不碰", "我明确不碰")


@pytest.mark.asyncio
@pytest.mark.parametrize(("original", "quote", "stance"), [
    ("今年明确不买入，明年再评估", "今年明确不买入", "bearish"),
    ("我现在继续持有", "我现在继续持有", "neutral"),
    ("我不是不买入", "不买入", "neutral"),
])
async def test_buy_intent_extracts_explicit_refusal_without_relabeling_holds(
    monkeypatch, original, quote, stance
):
    from memsvc.v3 import extraction

    response = MagicMock()
    response.json.return_value = {"items": [
        {"role": "user", "content": original},
        {"role": "assistant", "content": "收到。"},
    ]}
    http = MagicMock()
    http.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
    monkeypatch.setattr(extraction.httpx, "AsyncClient", http)
    candidate = {
        "memory_type": "user_viewpoint", "subject": "", "dimension": "buy_intent",
        "content": original, "source_kind": "user_explicit", "quote": quote, "stance": "neutral",
    }
    monkeypatch.setattr(extraction, "_complete", AsyncMock(return_value=json.dumps([candidate])))
    repository = AsyncMock()
    repository.append_memory.return_value = {"action": "insert"}
    embedder = AsyncMock()
    embedder.embed.return_value = [[1.0]]

    await extraction.process_extraction_job(
        repo=repository, embedder=embedder, llm={"model": "fixture"}, api_url="http://fixture",
        api_token="fixture", user_id="user", tenant_id="tenant", request_id="request",
    )

    repository.append_memory.assert_awaited_once()
    assert repository.append_memory.await_args.kwargs["stance"] == stance


@pytest.mark.asyncio
async def test_omitted_subject_outlook_and_buy_intent_both_reach_storage(monkeypatch):
    from memsvc.v3 import extraction

    response = MagicMock()
    response.json.return_value = {"items": [
        {"role": "user", "content": "看好三年，但今年肯定不买，等明年再说"},
        {"role": "assistant", "content": "收到。"},
    ]}
    http = MagicMock()
    http.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
    monkeypatch.setattr(extraction.httpx, "AsyncClient", http)
    monkeypatch.setattr(extraction, "_complete", AsyncMock(return_value="[]"))
    repository = AsyncMock()
    repository.append_memory.return_value = {"action": "insert"}
    embedder = AsyncMock()
    embedder.embed.return_value = [[1.0], [0.0]]

    await extraction.process_extraction_job(
        repo=repository, embedder=embedder, llm={"model": "fixture"}, api_url="http://fixture",
        api_token="fixture", user_id="user", tenant_id="tenant", request_id="request",
    )

    assert [(entry.kwargs["subject"], entry.kwargs["dimension"], entry.kwargs["stance"])
            for entry in repository.append_memory.await_args_list] == [
        ("", "horizon", "bullish"), ("", "buy_intent", "bearish"),
    ]


@pytest.mark.parametrize(("original", "expected"), [
    ("长期看好英伟达，但现在这个估值我是真下不了手", [("user_viewpoint", "NVDA", "valuation")]),
    ("中际旭创基本面没问题，就是这价格我买不下手", [("user_viewpoint", "300308", "buy_intent")]),
    ("新易盛的 800G 出货量第二，但毛利率比旭创低", [("fact", "300502", "comparison")]),
    ("光伏我说过不碰，产能过剩没解决", [("user_viewpoint", "光伏", "buy_intent")]),
    ("对比下来，三家里我只买旭创，另外两家不碰", []),
    ("研报说英伟达估值太贵，不加仓", []),
    ("我不是不买入", []),
    ("英伟达我不打算再加仓", [("user_viewpoint", "NVDA", "buy_intent")]),
    ("英伟达我不是不打算再加仓", []),
    ("看好三年，但今年肯定不买，等明年再说", [
        ("user_viewpoint", "", "horizon"), ("user_viewpoint", "", "buy_intent"),
    ]),
    ("我不看好三年后的行情", []),
    ("英伟达估值不合理", [("user_viewpoint", "NVDA", "valuation")]),
    ("腾讯我减了，不买了", [("fact", "00700.HK", "trade"), ("user_viewpoint", "00700.HK", "buy_intent")]),
])
def test_explicit_position_evidence_has_the_correct_subject(original, expected):
    from memsvc.v3.extraction import _explicit_positions

    results = _explicit_positions(original)
    assert [(r["memory_type"], r["subject"], r["dimension"]) for r in results] == expected
    assert all(r["quote"] in original for r in results)


def test_valuation_and_buy_intent_do_not_copy_each_others_content():
    from memsvc.v3.extraction import _explicit_positions

    original = "我长期看好英伟达，但估值太贵今年不加仓"
    result = {r["dimension"]: r for r in _explicit_positions(original)}
    assert result["valuation"]["content"] == "用户认为估值太贵"
    assert result["buy_intent"]["content"] == "用户认为今年不加仓"
    assert all(r["quote"] == "但估值太贵今年不加仓" for r in result.values())


@pytest.mark.asyncio
async def test_short_term_pullback_is_stored_once_as_risk(monkeypatch):
    from memsvc.v3 import extraction

    original = "我打算长期拿三年，但短期肯定有回调，风险不小"
    response = MagicMock()
    response.json.return_value = {"items": [
        {"role": "user", "content": original}, {"role": "assistant", "content": "收到。"},
    ]}
    http = MagicMock()
    http.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
    monkeypatch.setattr(extraction.httpx, "AsyncClient", http)
    model_rows = [
        {"memory_type": "user_viewpoint", "dimension": "fundamental", "stance": "bearish",
         "content": "用户认为短期要回调", "quote": "短期肯定有回调", "source_kind": "user_explicit"},
        {"memory_type": "user_viewpoint", "dimension": "risk", "stance": "bearish",
         "content": "用户认为风险较大", "quote": "风险不小", "source_kind": "user_explicit"},
    ]
    monkeypatch.setattr(extraction, "_complete", AsyncMock(return_value=json.dumps(model_rows)))
    repository = AsyncMock()
    repository.append_memory.return_value = {"action": "insert"}
    embedder = AsyncMock()
    embedder.embed.return_value = [[1.0]]

    await extraction.process_extraction_job(
        repo=repository, embedder=embedder, llm={"model": "fixture"}, api_url="http://fixture",
        api_token="fixture", user_id="user", tenant_id="tenant", request_id="request",
    )
    repository.append_memory.assert_awaited_once()
    written = repository.append_memory.await_args.kwargs
    assert written["dimension"] == "risk"
    assert written["evidence"][0]["excerpt"] in original


def test_computing_current_buy_intent_can_recall_the_executed_reduction():
    from memsvc.v3.semantics import Scope

    row = {
        "subject": "00700.HK", "content": "用户已减持腾讯持仓", "memory_type": "fact",
        "source_kind": "user_explicit", "dimension": "trade",
    }
    assert Scope("我还打算买腾讯吗").matches(row)
    assert not Scope("我还打算买中际旭创吗").matches(row)


def test_explicit_investment_style_change_keeps_separate_risk_tolerance():
    from memsvc.v3.extraction import _explicit_positions

    initial = _explicit_positions("我现在的风格偏保守，喜欢高股息、分红稳定的票，你先记一下我的偏好")
    revised = _explicit_positions("我改主意了，现在更看重科技成长，高股息那套先放一边")
    assert [(x["subject"], x["dimension"]) for x in initial] == [("投资画像", "style"), ("投资画像", "risk")]
    assert [(x["subject"], x["dimension"]) for x in revised] == [("投资画像", "style")]
    assert "科技成长" in revised[0]["content"] and "高股息" not in revised[0]["content"]


def test_lower_interest_does_not_invent_bearishness_or_resolve_an_ambiguous_ticker():
    from memsvc.v3.extraction import _explicit_positions

    less = _explicit_positions("我之前看多宁德，现在不太看了，价格战没完")
    assert [(r["subject"], r["dimension"], r["stance"]) for r in less] == [
        ("300750", "fundamental", "neutral"),
    ]
    dividend = _explicit_positions("000001 我打算长期拿着，股息率还行")
    assert [(r["subject"], r["dimension"], r["stance"]) for r in dividend] == [
        ("000001", "valuation", "neutral"),
    ]


def test_session_stock_mentions_include_user_questions_without_importing_assistant_suggestions():
    from memsvc.v3.semantics import user_stock_mentions

    result = user_stock_mentions([
        {"role": "user", "content": "安克创新和宁德时代怎么样", "request_id": "first"},
        {"role": "assistant", "content": "还可以看新易盛", "request_id": "first"},
        {"role": "user", "content": "安克、立讯精密、中际旭创还有裸代码000001", "request_id": "second"},
    ])
    assert {r["title"]: r["source_request"] for r in result} == {
        "安克创新": "first", "宁德时代": "first", "立讯精密": "second", "中际旭创": "second",
    }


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


@pytest.mark.asyncio
@pytest.mark.parametrize("original,subject,dimension,content,expected", [
    ("CPO 受益的主要是光引擎和封装环节", "CPO", "fundamental", "用户看好CPO", ["光引擎和封装"]),
    ("但个股挑不好", "投资画像", "other", "偏好主题投资而非个股", []),
    ("结论：CPO 我只看不买，2027 年前不建仓", "CPO", "buy_intent", "用户暂无买入意向", ["2027 年前不建仓"]),
    ("中际旭创基本面没问题，就是这价格我买不下手", "300308", "valuation", "用户认为当前价格偏高", ["买不下手"]),
    ("宁德时代我觉得可以，储能这块增速很猛", "储能", "fundamental", "用户认为储能板块增速很快", ["增速很猛"]),
    ("宁德时代我觉得可以，储能这块增速很猛", "300750", "buy_intent", "用户有买入意向", ["增速很猛"]),
    ("宁德时代我觉得可以，储能板块增速很猛", "储能", "fundamental", "用户认为储能板块增速很快", ["储能板块"]),
])
async def test_explicit_viewpoint_scope(monkeypatch, original, subject, dimension, content, expected):
    from memsvc.v3 import extraction

    response = MagicMock()
    response.json.return_value = {"items": [
        {"role": "user", "content": original}, {"role": "assistant", "content": "收到。"},
    ]}
    http = MagicMock()
    http.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
    monkeypatch.setattr(extraction.httpx, "AsyncClient", http)
    candidate = dict(memory_type="investment_preference" if dimension == "other" else "user_viewpoint",
                     source_kind="user_explicit", subject=subject,
                     dimension=dimension, stance="bearish", quote=original, content=content)
    monkeypatch.setattr(extraction, "_complete", AsyncMock(return_value=json.dumps([candidate])))
    repo, embed = AsyncMock(), AsyncMock()
    embed.embed.return_value = [[1.0]] * 5
    repo.append_memory.return_value = {"action": "insert"}
    await extraction.process_extraction_job(
        repo=repo, embedder=embed, llm={"model": "fixture"}, api_url="http://fixture",
        api_token="fixture", user_id="user", tenant_id="tenant", request_id="request",
    )
    rows = [call.kwargs["content"] for call in repo.append_memory.await_args_list]
    if "受益的主要是" in original:
        assert repo.append_memory.await_args.kwargs["stance"] == "neutral"
    assert len(rows) == len(expected)
    assert all(word in row for word, row in zip(expected, rows))

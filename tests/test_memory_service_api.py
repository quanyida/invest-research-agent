# -*- coding: utf-8 -*-
"""记忆服务 HTTP 契约测试：V3 之后只剩"登记引用 + 排抽取"。

不连库、不调 embedding 服务——用假 store / 假 v3 替换 ``memsvc.main._state``。
生命周期钩子不跑（不进入 TestClient 的上下文管理器），所以不会真的建连。
"""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
MEM_DIR = ROOT / "services" / "memory-service"
if str(MEM_DIR) not in sys.path:
    sys.path.insert(0, str(MEM_DIR))

from memsvc import main as mem_main  # noqa: E402
from memsvc.config import load_settings  # noqa: E402


class FakeStore:
    async def ping(self) -> bool:
        return True

    async def stats(self) -> dict[str, int]:
        return {"memory_items": 1}


class FakeV3:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    async def enqueue_turn(self, jobs):
        return [await self.enqueue(**job) for job in jobs]

    async def enqueue(self, **kwargs) -> int:
        self.jobs.append(dict(kwargs))
        return 1

    async def stats(self) -> dict[str, int]:
        return {"memory_items_active": 1}

    async def enqueue_dream_candidates(self, **kwargs) -> int:
        self.dream_candidate_args = kwargs
        return 2


class FakeSettings:
    embedding_model = "fake"
    embedding_dim = 8
    dream_enabled = True
    api_service_url = "http://127.0.0.1:8000"
    api_internal_token = "t"


def _client() -> tuple[TestClient, FakeV3]:
    v3 = FakeV3()
    mem_main._state["store"] = FakeStore()
    mem_main._state["v3"] = v3
    mem_main._state["settings"] = FakeSettings()
    mem_main._state["embedder"] = None
    mem_main._state["llm"] = None
    return TestClient(mem_main.app), v3


def test_turn_only_enqueues_extraction():
    client, v3 = _client()
    request_id = "00000000-0000-0000-0000-000000000101"
    user_id = "00000000-0000-0000-0000-000000000102"
    tenant_id = "00000000-0000-0000-0000-000000000103"
    conversation_id = "00000000-0000-0000-0000-000000000104"
    resp = client.post(
        "/turns",
        json={
            "request_id": request_id,
            "user_id": user_id,
            "tenant_id": tenant_id,
            "conversation_id": conversation_id,
            "turn": 3,
            # 旧调用方仍可能发文本与 message_ids，服务端一律不采用
            "user_text": "原文",
            "assistant_text": "回答",
            "message_ids": ["00000000-0000-0000-0000-000000000001"],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["extraction_job_id"] == 1
    assert body["turn_index_job_id"] == 1
    # Worker builds the index from API's authoritative transcript.
    assert "l1_reference_written" not in body

    job = v3.jobs[0]
    assert job["job_type"] == "memory_extract"
    assert job["idempotency_key"] == f"extract-turn:{request_id}"
    assert job["tenant_id"] == tenant_id
    assert job["payload"] == {"request_id": request_id, "conversation_id": conversation_id}
    turn_job = v3.jobs[1]
    assert turn_job["job_type"] == "turn_index"
    assert turn_job["idempotency_key"] == f"index-turn:{request_id}"
    assert turn_job["payload"]["conversation_id"] == conversation_id
    assert "index_text" not in turn_job["payload"]


def test_turn_requires_tenant():
    client, _ = _client()
    resp = client.post(
        "/turns",
        json={"request_id": "00000000-0000-0000-0000-000000000201", "user_id": "00000000-0000-0000-0000-000000000202", "conversation_id": "00000000-0000-0000-0000-000000000203"},
    )
    assert resp.status_code == 422


def test_turn_rejects_non_uuid_scope_ids():
    client, _ = _client()
    response=client.post("/turns",json={"request_id":"req","user_id":"u",
        "tenant_id":"t","conversation_id":"c"})
    assert response.status_code == 422


def test_l1_transcript_search_endpoint_returns_scoped_hits(monkeypatch):
    class SearchV3(FakeV3):
        async def search_transcript_turns(self, **kwargs):
            self.search_args = kwargs
            return [{"request_id": "req-1", "turn": 2, "index_text": "NVDA 用户观点", "score": 0.03}]

    v3 = SearchV3()
    mem_main._state.update(store=FakeStore(), v3=v3, settings=FakeSettings(), embedder=None, llm=None)
    class FakeEmbedder:
        async def embed_one(self, text):
            return None
    mem_main._state["embedder"] = FakeEmbedder()
    client = TestClient(mem_main.app)
    response = client.post("/v3/transcripts/search", json={
        "user_id": "u1", "tenant_id": "t1", "query": "NVDA", "budget": 200,
    })
    assert response.status_code == 200
    assert response.json()["hits"][0]["request_id"] == "req-1"
    assert v3.search_args["user_id"] == "u1"
    assert v3.search_args["tenant_id"] == "t1"


def test_health_reports_l1_reader_and_tables():
    client, _ = _client()
    body = client.get("/health").json()
    assert body["ok"] is True
    assert body["model"] == "fake"
    assert body["dim"] == 8
    assert body["l1_reader_configured"] is True
    assert "memory_items" in body["tables"]
    assert "transcript_refs" not in body["tables"]
    assert body["memory_v3_stats"]["memory_items_active"] == 1


def test_dream_candidates_accept_quiet_window_parameters():
    import asyncio
    _, v3 = _client()
    assert asyncio.run(v3.enqueue_dream_candidates(limit=100, quiet_seconds=1800)) == 2
    assert v3.dream_candidate_args == {"limit": 100, "quiet_seconds": 1800}


def test_dream_settings_have_bounded_defaults(monkeypatch):
    monkeypatch.setenv("MEMSVC_DATABASE_URL", "postgresql://test")
    monkeypatch.setenv("MEMSVC_EMBEDDING_API_KEY", "test")
    monkeypatch.setenv("MEMSVC_DREAM_BATCH_SIZE", "99")
    settings=load_settings()
    assert settings.dream_quiet_seconds >= 60
    assert settings.dream_schedule_seconds >= 30
    assert settings.dream_batch_size == 20


def test_l4_rewrites_only_retrieval_and_honors_request_budget(monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("MEMSVC_L4_ENABLED", "1")
    monkeypatch.setenv("MEMSVC_L4_RESEARCH_CHARS", "3100")
    client, repo = _client()
    repo.assemble_context = AsyncMock(return_value={"text": "ok"})
    embedder = AsyncMock()
    embedder.embed_one.return_value = [0.2]
    mem_main._state["embedder"] = embedder
    data = dict(user_id="u", tenant_id="t", query="它呢？", task_type="research",
                recent_questions=["分析 NVDA", "重点分析估值"])
    assert client.post("/v3/context", json=data).json()["text"] == "ok"
    kwargs = repo.assemble_context.await_args.kwargs
    assert kwargs["budget"] == 3100 and "NVDA" in kwargs["task_context"]
    assert kwargs["query"].endswith(data["query"])
    embedder.embed_one.assert_awaited_once_with(kwargs["query"])
    assert client.post("/v3/context", json=dict(data, query="分析微软", budget=400)).status_code == 200
    kwargs = repo.assemble_context.await_args.kwargs
    assert kwargs["query"] == "分析微软" and kwargs["task_context"] == "" and kwargs["budget"] == 400
    assert client.post("/v3/context", json=dict(data, recent_questions=["x"] * 4)).status_code == 422


def test_http_recall_filter_fallback_pages_and_overview(monkeypatch):
    from unittest.mock import AsyncMock
    from types import SimpleNamespace

    client, repo = _client()
    scope = {"tenant_id": "tenant", "user_id": "user"}
    monkeypatch.setitem(mem_main._state, "embedder", SimpleNamespace(
        embed_one=AsyncMock(side_effect=mem_main.EmbeddingError("offline"))))
    repo.hybrid_search = AsyncMock(return_value=[{"id": "x", "content": "a"}])
    repo.search_knowledge = AsyncMock(return_value=[{"node_key": "a"}])
    repo.list_knowledge_pages = AsyncMock(return_value=[{"node_key": "b"}])
    repo.get_knowledge_page = AsyncMock(return_value={"node_key": "b", "body": "detail"})
    repo.conversation_overview = AsyncMock(return_value={"topics": []})
    filters = dict(query="q", top_k=3, topic="stock", sources=["user"], time_from="2026-01-01", time_to=None)
    response = client.post("/v3/search", json=dict(scope, **filters, kinds=["profile"]))
    assert response.json()["count"] == 1
    repo.hybrid_search.assert_awaited_once_with(**scope, **filters, kinds=["user_profile"], embedding=None)
    assert client.post("/v3/knowledge/search", json=dict(scope, query="q")).json()["count"] == 1
    repo.search_knowledge.assert_awaited_once_with(**scope, query="q", limit=12, embedding=None)
    assert client.post("/v3/knowledge/page", json=scope).json()["pages"][0]["node_key"] == "b"
    assert client.post("/v3/knowledge/page", json=dict(scope, page_key="b")).json()["pages"][0]["body"] == "detail"
    repo.get_knowledge_page.assert_awaited_once_with(**scope, node_key="b")
    monkeypatch.setattr(FakeSettings, "api_internal_token", "")
    cid = "00000000-0000-0000-0000-000000000104"
    result = client.post("/v3/session/overview", json=dict(scope, conversation_id=cid)).json()
    assert not result["stock_mention_scan_complete"] and result["knowledge_pages"]
    repo.conversation_overview.assert_awaited_once_with(**scope, conversation_id=cid)
    assert client.post("/v3/search", json={"user_id": "u"}).status_code == 422
    assert client.post("/v3/session/overview", json=dict(scope, conversation_id="../")).status_code == 422

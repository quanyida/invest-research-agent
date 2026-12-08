# -*- coding: utf-8 -*-
"""记忆服务 HTTP 契约测试：请求字段是否真的透传到 store。

不连库、不调 embedding 服务——用假 store / 假 embedder 替换 ``memsvc.main._state``。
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


class FakeEmbedder:
    async def embed_one(self, text: str) -> list[float]:
        return [0.1] * 8

    async def embed(self, texts):
        return [[0.1] * 8 for _ in texts]


class FakeStore:
    def __init__(self) -> None:
        self.add_calls: list[dict] = []
        self.search_calls: list[dict] = []
        self.actions = ["insert", "supersede", "dedupe", "drop"]

    async def add(self, **kwargs):
        self.add_calls.append(kwargs)
        action = self.actions.pop(0) if self.actions else "insert"
        return {"id": f"id-{len(self.add_calls)}", "action": action, "reason": "fake"}

    async def search(self, **kwargs):
        self.search_calls.append(kwargs)
        return [{"id": "m1", "content": "用户看好英伟达", "score": 0.9}]

    async def ping(self) -> bool:
        return True


class FakeSettings:
    embedding_model = "fake"
    embedding_dim = 8


def _client(store: FakeStore) -> TestClient:
    mem_main._state["store"] = store
    mem_main._state["embedder"] = FakeEmbedder()
    mem_main._state["settings"] = FakeSettings()
    return TestClient(mem_main.app)


def test_add_passes_new_contract_fields():
    store = FakeStore()
    client = _client(store)
    resp = client.post(
        "/memories",
        json={
            "user_id": "u1",
            "tenant_id": "t1",
            "content": "用户看好英伟达未来两年",
            "kind": "viewpoint",
            "dimension": "horizon",
            "source": "user_explicit",
            "metadata": {"ticker": "NVDA", "dimension": "horizon", "sentiment": "bullish"},
            "importance": 0.8,
            "event_time": "2026-12-08T00:00:00+08:00",
        },
    )
    assert resp.status_code == 200
    call = store.add_calls[0]
    assert call["tenant_id"] == "t1"
    assert call["dimension"] == "horizon"
    assert call["source"] == "user_explicit"
    assert call["metadata"]["ticker"] == "NVDA"
    assert call["event_time"] is not None
    assert call["conflict_policy"] == "auto"


def test_batch_reports_each_action():
    store = FakeStore()
    client = _client(store)
    resp = client.post(
        "/memories/batch",
        json={"items": [{"user_id": "u1", "content": f"记忆{i}"} for i in range(4)]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 4
    assert body["inserted"] == 1
    assert body["superseded"] == 1
    assert body["deduped"] == 1
    assert body["dropped"] == 1


def test_search_passes_filters_and_query_text():
    store = FakeStore()
    client = _client(store)
    resp = client.post(
        "/search",
        json={
            "user_id": "u1",
            "tenant_id": "t1",
            "query": "688981 怎么看",
            "top_k": 7,
            "kinds": ["viewpoint"],
            "ticker": "688981",
            "source": "user_explicit",
            "time_from": "2026-01-01T00:00:00+08:00",
            "over_fetch": 4,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 1
    call = store.search_calls[0]
    assert call["query"] == "688981 怎么看"
    assert call["ticker"] == "688981"
    assert call["tenant_id"] == "t1"
    assert call["kinds"] == ["viewpoint"]
    assert call["over_fetch"] == 4
    assert call["top_k"] == 7


def test_health_reports_model_and_ping():
    store = FakeStore()
    client = _client(store)
    body = client.get("/health").json()
    assert body == {"ok": True, "model": "fake", "dim": 8}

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


class FakeStore:
    async def ping(self) -> bool:
        return True

    async def stats(self) -> dict[str, int]:
        return {"memory_items": 1}


class FakeV3:
    def __init__(self) -> None:
        self.jobs: list[dict] = []

    async def enqueue(self, **kwargs) -> int:
        self.jobs.append(dict(kwargs))
        return 1

    async def stats(self) -> dict[str, int]:
        return {"memory_items_active": 1}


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
    resp = client.post(
        "/turns",
        json={
            "request_id": "req-1",
            "user_id": "u1",
            "tenant_id": "t1",
            "conversation_id": "c1",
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
    # 记忆库不再写任何会话索引
    assert "l1_reference_written" not in body

    job = v3.jobs[0]
    assert job["job_type"] == "memory_extract"
    assert job["idempotency_key"] == "extract-turn:req-1"
    assert job["tenant_id"] == "t1"
    assert job["payload"] == {"request_id": "req-1"}


def test_turn_requires_tenant():
    client, _ = _client()
    resp = client.post(
        "/turns",
        json={"request_id": "req-2", "user_id": "u1", "conversation_id": "c1"},
    )
    assert resp.status_code == 422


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

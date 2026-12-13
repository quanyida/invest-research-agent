"""Memory V3：Agent 只提交轮次，LLM 抽取由 Memory Service 持久队列执行。"""
from __future__ import annotations

import json

import httpx
import pytest

from agent_service.agents.memory_service import MemoryServiceMiddleware


def _middleware(posts: list[tuple[str, dict]]) -> MemoryServiceMiddleware:
    async def handler(request: httpx.Request) -> httpx.Response:
        posts.append((request.url.path, json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"request_id": "r1", "enqueued": True})

    mw = MemoryServiceMiddleware(
        base_url="http://memory.test",
        user_id_provider=lambda: "u1",
        tenant_id_provider=lambda: "t1",
        conversation_id_provider=lambda: "c1",
        request_id_provider=lambda: "r1",
        turn_provider=lambda: 7,
    )
    mw._client = httpx.AsyncClient(
        base_url="http://memory.test", transport=httpx.MockTransport(handler)
    )
    return mw


@pytest.mark.asyncio
async def test_agent_writes_l1_turn_and_delegates_durable_extraction():
    posts: list[tuple[str, dict]] = []
    mw = _middleware(posts)
    await mw.write_turn("u1", "我偏好低估值蓝筹", "助手提出一个研究结论")

    assert len(posts) == 1
    path, body = posts[0]
    assert path == "/turns"
    assert body["request_id"] == "r1"
    assert body["conversation_id"] == "c1"
    assert body["user_text"] == "我偏好低估值蓝筹"
    assert body["assistant_text"] == "助手提出一个研究结论"
    # L2 extraction is not run in a fire-and-forget Agent process task.
    await mw.aclose()


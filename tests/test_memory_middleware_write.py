# -*- coding: utf-8 -*-
"""中间件写入路径：规则过滤 + 抽取 + 冲突契约透传。

用 httpx.MockTransport 拦下真实 HTTP，不发网络请求；LLM 由假 complete 注入。
"""
from __future__ import annotations

import json

import httpx
import pytest

from agent_service.agents.memory_service import MemoryServiceMiddleware


class FakeLlm:
    def __init__(self, content: str) -> None:
        self.content = content
        self.calls: list[list[dict]] = []

    def complete(self, messages, **kwargs):
        self.calls.append(messages)

        class Result:
            content = self.content

        return Result()


def _middleware(posts: list[dict], *, llm=None, mode="extract") -> MemoryServiceMiddleware:
    async def handler(request: httpx.Request) -> httpx.Response:
        posts.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"id": "m1", "action": "insert"})

    mw = MemoryServiceMiddleware(
        base_url="http://memory.test",
        user_id_provider=lambda: "u1",
        tenant_id_provider=lambda: "t1",
        llm=llm,
        write_mode=mode,
        await_write=True,
    )
    mw._client = httpx.AsyncClient(
        base_url="http://memory.test", transport=httpx.MockTransport(handler)
    )
    return mw


@pytest.mark.asyncio
async def test_extract_mode_writes_structured_items():
    posts: list[dict] = []
    llm = FakeLlm(
        '[{"kind":"viewpoint","content":"用户看好英伟达未来两年",'
        '"importance":0.85,"metadata":{"ticker":"NVDA","dimension":"horizon",'
        '"sentiment":"bullish"}}]'
    )
    mw = _middleware(posts, llm=llm)
    await mw._dispatch_write("u1", "我比较看好英伟达未来两年", "英伟达的分析……")
    await mw.aclose()

    assert len(posts) == 1
    body = posts[0]
    assert body["kind"] == "viewpoint"
    assert body["source"] == "user_explicit"
    assert body["tenant_id"] == "t1"
    assert body["metadata"]["ticker"] == "NVDA"
    assert body["content"] == "用户看好英伟达未来两年"


@pytest.mark.asyncio
async def test_extract_mode_skips_llm_without_signals():
    posts: list[dict] = []
    llm = FakeLlm("[]")
    mw = _middleware(posts, llm=llm)
    await mw._dispatch_write("u1", "什么是市盈率？", "市盈率是……")
    await mw.aclose()

    assert posts == []
    assert llm.calls == []


@pytest.mark.asyncio
async def test_extract_failure_writes_nothing():
    posts: list[dict] = []
    mw = _middleware(posts, llm=FakeLlm("不是 JSON"))
    await mw._dispatch_write("u1", "我偏好低估值蓝筹", "好的……")
    await mw.aclose()

    assert posts == []


@pytest.mark.asyncio
async def test_raw_mode_keeps_legacy_exchange():
    posts: list[dict] = []
    mw = _middleware(posts, mode="raw")
    await mw._dispatch_write("u1", "什么是市盈率？", "市盈率是……")
    await mw.aclose()

    assert len(posts) == 1
    assert posts[0]["content"].startswith("问：什么是市盈率？")
    assert posts[0]["kind"] == "episode"


@pytest.mark.asyncio
async def test_search_passes_ticker_and_kind_filters():
    seen: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={"query": "q", "count": 1, "hits": [{"content": "用户看好中芯国际"}]},
        )

    mw = MemoryServiceMiddleware(
        base_url="http://memory.test",
        user_id_provider=lambda: "u1",
        tenant_id_provider=lambda: "t1",
    )
    mw._client = httpx.AsyncClient(
        base_url="http://memory.test", transport=httpx.MockTransport(handler)
    )
    hits = await mw._search("u1", "688981 这只票你怎么看")
    await mw.aclose()

    assert hits == ["用户看好中芯国际"]
    body = seen[0]
    assert body["ticker"] == "688981"
    assert body["kinds"] == ["viewpoint"]
    assert body["tenant_id"] == "t1"

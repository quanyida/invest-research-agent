"""统一 LLM 网关的流式策略：解析、备用模型、已输出不重试。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from agent_service.infrastructure.llm import client as llm_client


def _settings(**kwargs):
    base = dict(
        llm_base_url="http://primary.local",
        llm_api_key="k1",
        llm_model="primary-model",
        llm_fallback_base_url="",
        llm_fallback_api_key="",
        llm_fallback_model="",
        llm_temperature=0.2,
        llm_max_tokens=512,
        llm_timeout_seconds=10.0,
        model_max_attempts=2,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _sse(chunks: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(item, ensure_ascii=False)}" for item in chunks]
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode("utf-8")


def _delta(text: str) -> dict:
    return {"choices": [{"delta": {"content": text}}]}


def _patch_transport(monkeypatch: pytest.MonkeyPatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    transport = httpx.MockTransport(wrapped)
    fake = httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(llm_client, "_async_http_client", lambda: fake)
    return seen


def _collect(coro) -> list[tuple[str, object]]:
    async def go():
        return [item async for item in coro]

    return asyncio.run(go())


def _client(settings) -> llm_client.LlmClient:
    client = llm_client.LlmClient()
    client.settings = settings
    return client


def test_stream_parses_delta_thinking_and_usage(monkeypatch) -> None:
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "先想一下"}}]},
        _delta("市盈率是"),
        _delta("价格除以每股收益。"),
        {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 12, "completion_tokens": 8}},
    ]

    _patch_transport(
        monkeypatch,
        lambda request: httpx.Response(200, content=_sse(chunks)),
    )

    events = _collect(
        _client(_settings()).stream(
            [{"role": "user", "content": "市盈率TTM是什么"}],
            purpose="fast_path_answer",
        )
    )

    kinds = [kind for kind, _ in events]
    assert "thinking" in kinds
    assert "".join(p for k, p in events if k == "delta") == "市盈率是价格除以每股收益。"
    usage = dict((k, p) for k, p in events if k == "usage")["usage"]
    assert usage["prompt_tokens"] == 12


def test_stream_switches_to_fallback_model_on_rate_limit(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "primary.local" in str(request.url):
            return httpx.Response(429, json={"error": {"message": "quota exceeded"}})
        return httpx.Response(200, content=_sse([_delta("备用模型的回答")]))

    seen = _patch_transport(monkeypatch, handler)
    settings = _settings(
        llm_fallback_base_url="http://fallback.local",
        llm_fallback_api_key="k2",
        llm_fallback_model="fallback-model",
    )

    events = _collect(
        _client(settings).stream(
            [{"role": "user", "content": "hi"}], purpose="fast_path_answer"
        )
    )

    assert "".join(p for k, p in events if k == "delta") == "备用模型的回答"
    assert len(seen) == 2
    body = json.loads(seen[1].content.decode("utf-8"))
    assert body["model"] == "fallback-model"


def test_stream_does_not_replay_after_partial_output(monkeypatch) -> None:
    """已经吐过正文再失败：不能重试，否则前端会看到重复文本。"""

    state = {"calls": 0}

    class _Broken(httpx.AsyncByteStream):
        def __init__(self, first: bytes) -> None:
            self._first = first

        async def __aiter__(self):
            yield self._first
            raise httpx.ReadError("upstream dropped")

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"] += 1
        return httpx.Response(
            200, stream=_Broken(_sse([_delta("开头一段")]).replace(b"data: [DONE]", b""))
        )

    _patch_transport(monkeypatch, handler)

    async def go():
        out: list[tuple[str, object]] = []
        with pytest.raises(llm_client.LlmError):
            async for kind, payload in _client(_settings()).stream(
                [{"role": "user", "content": "hi"}], purpose="fast_path_answer"
            ):
                out.append((kind, payload))
        return out

    events = asyncio.run(go())
    assert "".join(p for k, p in events if k == "delta") == "开头一段"
    assert state["calls"] == 1


def test_stream_raises_when_all_attempts_rate_limited(monkeypatch) -> None:
    _patch_transport(
        monkeypatch,
        lambda request: httpx.Response(429, json={"error": {"message": "quota"}}),
    )

    async def go():
        async for _ in _client(_settings()).stream(
            [{"role": "user", "content": "hi"}], purpose="fast_path_answer"
        ):
            pass

    with pytest.raises(llm_client.LlmError) as err:
        asyncio.run(go())
    assert err.value.code == "RATE_LIMITED"

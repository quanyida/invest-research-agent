# -*- coding: utf-8 -*-
"""OpenAI 兼容的 embedding 客户端。

只做一件事：文本列表 -> 向量列表。
失败的批次按指数退避重试，避免限速把整批写入打断。

**降维**：Qwen3-Embedding-8B 原生 4096 维，且服务端会静默忽略
``dimensions`` 参数（传 1024 仍回 4096）。pgvector 的 vector 类型
HNSW 索引上限 2000 维，因此本地截断到目标维度后重新 L2 归一化——
Qwen3-Embedding 是 MRL 训练的，实测截断到 1024 维后同标的/跨标的
分离度只从 0.298 掉到 0.287，排序完全一致。
"""
from __future__ import annotations

import asyncio
import logging
import math

import httpx

logger = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    """embedding 调用失败且重试耗尽。"""


def _fit_dim(vec: list[float], dim: int) -> list[float]:
    """截到 dim 维并无条件重新归一化。

    无条件归一化是刻意的：截断会让模长从 1 掉到 sqrt(dim/原始维度)；
    如果哪天服务端改成直接返回 1536 或 1024 维（模长已为 1），这里也不会
    因为「等长就跳过」而漏掉归一化——写入与查询两条路径必须同一种口径。
    """
    cut = vec[:dim] if len(vec) > dim else list(vec)
    norm = math.sqrt(sum(x * x for x in cut))
    return [x / norm for x in cut] if norm > 0 else cut


class OpenAICompatibleEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str = "BAAI/bge-m3",
        dim: int = 1024,
        batch_size: int = 5,
        timeout: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self._url = f"{base_url.rstrip('/')}/embeddings"
        self._api_key = api_key
        self._model = model
        self._dim = dim
        self._batch_size = max(1, batch_size)
        if httpx.URL(base_url).host == "api.scnet.cn":
            self._batch_size = min(self._batch_size, 5)
        self._max_retries = max_retries
        self._truncation_logged = False
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )

    @property
    def dim(self) -> int:
        return self._dim

    async def aclose(self) -> None:
        await self._client.aclose()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """返回与输入等长的向量列表，顺序保持一致。"""
        if not texts:
            return []

        cleaned = [(t or "").strip() or "（空）" for t in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(cleaned), self._batch_size):
            chunk = cleaned[start:start + self._batch_size]
            vectors.extend(await self._embed_chunk(chunk))
        return vectors

    async def embed_one(self, text: str) -> list[float]:
        vecs = await self.embed([text])
        return vecs[0]

    async def _embed_chunk(self, chunk: list[str]) -> list[list[float]]:
        payload = {"model": self._model, "input": chunk, "encoding_format": "float"}
        last_err: Exception | None = None

        for attempt in range(self._max_retries + 1):
            try:
                resp = await self._client.post(self._url, json=payload)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise EmbeddingError(
                        f"embedding 限速或服务端错误 {resp.status_code}: "
                        f"{resp.text[:200]}",
                    )
                resp.raise_for_status()
                data = resp.json()["data"]
                # 接口不保证顺序，按 index 排
                data.sort(key=lambda x: x.get("index", 0))
                out = [_fit_dim(item["embedding"], self._dim) for item in data]

                for vec in out:
                    if len(vec) != self._dim:
                        raise EmbeddingError(
                            f"向量维度不符：期望 {self._dim}，实际 {len(vec)}",
                        )
                if len(out) != len(chunk):
                    raise EmbeddingError(
                        f"返回条数不符：请求 {len(chunk)}，返回 {len(out)}",
                    )
                if not self._truncation_logged and out and len(out[0]) == self._dim:
                    raw = len(data[0]["embedding"]) if data else self._dim
                    if raw != self._dim:
                        logger.info(
                            "embedding 服务端返回 %d 维，已截断到 %d 维并重新归一化",
                            raw, self._dim,
                        )
                        self._truncation_logged = True
                return out

            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt >= self._max_retries:
                    break
                backoff = 1.5 * (2 ** attempt)
                logger.warning(
                    "embedding 第 %d 次失败，%.1fs 后重试: %s",
                    attempt + 1, backoff, exc,
                )
                await asyncio.sleep(backoff)

        raise EmbeddingError(f"embedding 重试耗尽: {last_err}") from last_err


# 兼容旧名（main.py 仍在用）
SiliconFlowEmbedder = OpenAICompatibleEmbedder

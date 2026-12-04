# -*- coding: utf-8 -*-
"""bge-m3 embedding 客户端（硅基流动，OpenAI 兼容接口）。

只做一件事：文本列表 -> 向量列表。
失败的批次按指数退避重试，避免限速把整批写入打断。
"""
from __future__ import annotations

import asyncio
import logging

import httpx

logger = logging.getLogger(__name__)


class EmbeddingError(RuntimeError):
    """embedding 调用失败且重试耗尽。"""


class SiliconFlowEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str = "BAAI/bge-m3",
        dim: int = 1024,
        batch_size: int = 16,
        timeout: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self._url = f"{base_url}/embeddings"
        self._api_key = api_key
        self._model = model
        self._dim = dim
        self._batch_size = max(1, batch_size)
        self._max_retries = max_retries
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
                out = [item["embedding"] for item in data]

                for vec in out:
                    if len(vec) != self._dim:
                        raise EmbeddingError(
                            f"向量维度不符：期望 {self._dim}，实际 {len(vec)}",
                        )
                if len(out) != len(chunk):
                    raise EmbeddingError(
                        f"返回条数不符：请求 {len(chunk)}，返回 {len(out)}",
                    )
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

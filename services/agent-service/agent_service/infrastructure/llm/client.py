from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx

from agent_service.core.config import get_settings

logger = logging.getLogger(__name__)


class LlmError(RuntimeError):
    def __init__(self, code: str, message: str, retryable: bool = False, attempts: int = 0) -> None:
        super().__init__(f"{code}:{message}")
        self.code = code
        self.message = message
        self.retryable = retryable
        self.attempts = attempts


@dataclass
class LlmResult:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    finish_reason: str | None
    latency_ms: int
    attempts: int = 1

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def _decode_json_object(text: str) -> dict[str, Any]:
    body = text.strip()
    if body.startswith("data:"):
        lines = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")]
        lines = [line for line in lines if line and line != "[DONE]"]
        body = lines[-1] if lines else ""
    decoder = json.JSONDecoder()
    try:
        value, _ = decoder.raw_decode(body)
    except json.JSONDecodeError as exc:
        raise LlmError("BAD_RESPONSE", "模型返回不是完整 JSON", retryable=True) from exc
    if not isinstance(value, dict):
        raise LlmError("BAD_RESPONSE", "模型返回不是对象", retryable=True)
    return value


def _extract_content(payload: dict[str, Any]) -> tuple[str, str | None, dict[str, int]]:
    choices = payload.get("choices") or []
    if not choices:
        raise LlmError("BAD_RESPONSE", "模型没有返回 choices", retryable=True)
    choice = choices[0] or {}
    message = choice.get("message") or {}
    content = message.get("content")
    if content is None:
        content = (choice.get("delta") or {}).get("content") or ""
    if isinstance(content, list):
        content = "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
    content = str(content or "").strip()
    usage = payload.get("usage") or {}
    detail = usage.get("completion_tokens_details") or {}
    tokens = {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
        "reasoning_tokens": int(detail.get("reasoning_tokens") or 0),
    }
    return content, choice.get("finish_reason"), tokens


class LlmClient:
    def __init__(self) -> None:
        self.settings = get_settings()

    def _thinking_params(self) -> dict[str, Any]:
        """混合推理模型的开关；未配置时不发这个字段，交给厂商默认。

        Qwen3 这类模型默认开思考，一句「只回复 OK」也会先产出几百个推理 token，
        流式首字要等好几秒。业务上不需要链式推理时必须显式关掉。
        """
        flag = getattr(self.settings, "llm_enable_thinking", None)
        if flag is None:
            return {}
        return {"enable_thinking": bool(flag)}

    def _request_once(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        timeout: float,
    ) -> tuple[LlmResult, str | None]:
        if timeout <= 0:
            raise LlmError("TIMEOUT", "剩余时间不足", retryable=False)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            **self._thinking_params(),
        }
        started = time.monotonic()
        try:
            with httpx.Client(trust_env=False, timeout=timeout) as client:
                response = client.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise LlmError("TIMEOUT", "模型调用超时", retryable=True) from exc
        except httpx.NetworkError as exc:
            raise LlmError("UPSTREAM_UNAVAILABLE", f"模型网络错误：{type(exc).__name__}", retryable=True) from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        if response.status_code == 429:
            raise LlmError("RATE_LIMITED", "模型限流", retryable=True)
        if response.status_code in {401, 403}:
            raise LlmError("AUTH_FAILED", "模型鉴权失败", retryable=False)
        if response.status_code >= 500:
            raise LlmError("UPSTREAM_UNAVAILABLE", f"模型 HTTP {response.status_code}", retryable=True)
        if response.status_code >= 400:
            raise LlmError("BAD_REQUEST", f"模型 HTTP {response.status_code}", retryable=False)
        payload = _decode_json_object(response.text)
        content, finish_reason, tokens = _extract_content(payload)
        result = LlmResult(
            content=content,
            model=str(payload.get("model") or model),
            prompt_tokens=tokens["prompt_tokens"],
            completion_tokens=tokens["completion_tokens"],
            reasoning_tokens=tokens["reasoning_tokens"],
            finish_reason=finish_reason,
            latency_ms=latency_ms,
        )
        return result, content or None

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: str,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        max_attempts: int | None = None,
    ) -> LlmResult:
        del purpose
        settings = self.settings
        limit = max(1, min(int(max_attempts or settings.model_max_attempts), settings.model_max_attempts))
        overall_deadline = time.monotonic() + float(timeout or settings.llm_timeout_seconds)
        primary = (settings.llm_base_url, settings.llm_api_key, settings.llm_model)
        fallback = None
        if settings.llm_fallback_base_url and settings.llm_fallback_model:
            fallback = (
                settings.llm_fallback_base_url,
                settings.llm_fallback_api_key,
                settings.llm_fallback_model,
            )
        target = primary
        fallback_used = False
        attempts = 0
        tokens = max(max_tokens or settings.llm_max_tokens, 512)
        last_error: LlmError | None = None
        while attempts < limit:
            remaining = overall_deadline - time.monotonic()
            if remaining <= 0.5:
                raise LlmError("TIMEOUT", "模型总预算已耗尽", retryable=False, attempts=attempts)
            attempts += 1
            try:
                result, content = self._request_once(
                    base_url=target[0],
                    api_key=target[1],
                    model=target[2],
                    messages=messages,
                    temperature=settings.llm_temperature if temperature is None else temperature,
                    max_tokens=tokens,
                    timeout=min(remaining, max(1.0, settings.llm_timeout_seconds)),
                )
                result.attempts = attempts
            except LlmError as exc:
                exc.attempts = attempts
                last_error = exc
                if not exc.retryable or attempts >= limit:
                    raise
                if fallback and not fallback_used:
                    target = fallback
                    fallback_used = True
                elif exc.code == "RATE_LIMITED":
                    wait = min(3.0, 1.0 * attempts)
                    if overall_deadline - time.monotonic() > wait + 0.8:
                        time.sleep(wait)
                continue
            if content:
                return result
            if attempts < limit:
                # 推理模型的思考 token 会计入 max_tokens：上限必须跟着配置走，
                # 否则重试时被 8192 卡死，正文永远挤不出来。
                cap = max(8192, settings.llm_max_tokens)
                tokens = min(max(tokens * 2, 1024), cap)
                continue
            raise LlmError("EMPTY_CONTENT", "模型没有返回正文", retryable=False, attempts=attempts)
        raise last_error or LlmError("EMPTY_CONTENT", "模型没有返回正文", retryable=False, attempts=attempts)

    # ------------------------------------------------------------------ 流式
    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: str,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        max_attempts: int | None = None,
    ) -> AsyncIterator[tuple[str, Any]]:
        """流式调用，产出 ``("delta"|"thinking"|"usage", 内容)``。

        与 ``complete()`` 共用同一套策略：主模型失败换备用模型、可重试错误退避、
        总预算按 ``timeout`` 截止、用量随流回传。区别只有输出形态。

        一个刻意约束：**已经吐出正文之后不再重试。** 重试会让前端的文本重复，
        宁可让调用方退回 ``complete()`` 重新成文（它自己会做整段替换）。
        """

        settings = self.settings
        limit = max(
            1,
            min(int(max_attempts or settings.model_max_attempts), settings.model_max_attempts),
        )
        budget = float(timeout or settings.llm_timeout_seconds)
        overall_deadline = time.monotonic() + budget
        primary = (settings.llm_base_url, settings.llm_api_key, settings.llm_model)
        fallback = None
        if settings.llm_fallback_base_url and settings.llm_fallback_model:
            fallback = (
                settings.llm_fallback_base_url,
                settings.llm_fallback_api_key,
                settings.llm_fallback_model,
            )
        target = primary
        fallback_used = False
        attempts = 0
        tokens = int(max_tokens or settings.llm_max_tokens)
        emitted = False

        while attempts < limit:
            remaining = overall_deadline - time.monotonic()
            if remaining <= 0.5:
                raise LlmError("TIMEOUT", "模型总预算已耗尽", retryable=False, attempts=attempts)
            attempts += 1
            try:
                async for kind, payload in self._stream_once(
                    base_url=target[0],
                    api_key=target[1],
                    model=target[2],
                    messages=messages,
                    temperature=(
                        settings.llm_temperature if temperature is None else temperature
                    ),
                    max_tokens=tokens,
                    timeout=min(remaining, max(1.0, budget)),
                ):
                    if kind in {"delta", "thinking"}:
                        emitted = True
                    yield kind, payload
                return
            except LlmError as exc:
                exc.attempts = attempts
                if emitted:
                    # 已输出正文：不能重放，交给调用方整段重写。
                    raise
                if not exc.retryable or attempts >= limit:
                    raise
                logger.warning(
                    "llm stream retry purpose=%s code=%s attempt=%s",
                    purpose,
                    exc.code,
                    attempts,
                )
                if fallback and not fallback_used:
                    target = fallback
                    fallback_used = True
                elif exc.code == "RATE_LIMITED":
                    wait = min(3.0, 1.0 * attempts)
                    if overall_deadline - time.monotonic() > wait + 0.8:
                        await asyncio.sleep(wait)
                continue

    async def _stream_once(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        timeout: float,
    ) -> AsyncIterator[tuple[str, Any]]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            **self._thinking_params(),
        }
        client = _async_http_client()
        try:
            async with client.stream(
                "POST",
                f"{base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json=body,
                timeout=httpx.Timeout(
                    connect=15.0, read=timeout, write=30.0, pool=15.0
                ),
            ) as resp:
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode("utf-8", "ignore")[:300]
                    raise _http_error(resp.status_code, detail)
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if not chunk or chunk == "[DONE]":
                        continue
                    try:
                        obj = json.loads(chunk)
                    except json.JSONDecodeError:
                        continue
                    usage = obj.get("usage")
                    if isinstance(usage, dict):
                        yield "usage", {
                            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                            "completion_tokens": int(usage.get("completion_tokens") or 0),
                        }
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    reasoning = delta.get("reasoning_content") or ""
                    if reasoning:
                        yield "thinking", str(reasoning)
                    content = delta.get("content")
                    if isinstance(content, list):
                        content = "".join(
                            str(item.get("text") or "")
                            for item in content
                            if isinstance(item, dict)
                        )
                    if content:
                        yield "delta", str(content)
        except httpx.TimeoutException as exc:
            raise LlmError("TIMEOUT", "模型流式调用超时", retryable=True) from exc
        except httpx.NetworkError as exc:
            raise LlmError(
                "UPSTREAM_UNAVAILABLE",
                f"模型网络错误：{type(exc).__name__}",
                retryable=True,
            ) from exc


def _http_error(status: int, detail: str) -> LlmError:
    if status == 429:
        return LlmError("RATE_LIMITED", f"模型限流: {detail}", retryable=True)
    if status in {401, 403}:
        return LlmError("AUTH_FAILED", "模型鉴权失败", retryable=False)
    if status >= 500:
        return LlmError("UPSTREAM_UNAVAILABLE", f"模型 HTTP {status}: {detail}", retryable=True)
    return LlmError("BAD_REQUEST", f"模型 HTTP {status}: {detail}", retryable=False)


_async_clients: dict[int, httpx.AsyncClient] = {}


def _async_http_client() -> httpx.AsyncClient:
    """按事件循环共享的异步客户端：连接复用，避免每次成文都重新握手。

    httpx 的 AsyncClient 绑定 loop，不能跨 loop 使用；worker 里每个执行任务
    可能跑在自己的 loop 上，所以按 loop 分别持有。
    """

    key = id(asyncio.get_running_loop())
    client = _async_clients.get(key)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            trust_env=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        _async_clients[key] = client
    return client


_client: LlmClient | None = None


def get_llm_client() -> LlmClient:
    global _client
    if _client is None:
        _client = LlmClient()
    return _client
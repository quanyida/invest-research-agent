"""用户投资画像注入中间件。

与 ``MemoryServiceMiddleware`` 的分工不同：

- **它做检索**：从历史对话里捞与当前问题相关的记忆片段，解决"细节不失真"。
- **本中间件不做检索**：按 user_id 读一条结构化画像，规模是一个用户一行，
  解决"回答像给这个人答的"。

三个设计选择：

1. **注入在 context 而非 system**。画像属于个性化设置，不该改系统提示的骨架；
   落到 ``state.context``，每轮重建。
2. **轮末移除**，与记忆中间件一致，避免长会话里一轮堆一条。
3. **进程内 TTL 缓存**。画像变化以天为单位，没必要每轮打一次 API；
   默认 60 秒，用户改完画像最多一分钟后生效。

失败策略：拉取失败只记 warning，绝不打断对话——拿不到画像就当没有画像。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

import httpx

from agentscope.event import (
    ExternalExecutionResultEvent,
    ReplyStartEvent,
    UserConfirmResultEvent,
)
from agentscope.message import AssistantMsg, HintBlock, Msg
from agentscope.middleware import MiddlewareBase

from agent_service.agents.context_sources import fetch_profile_text

logger = logging.getLogger(__name__)

DEFAULT_HEADER = "【用户投资画像】以下内容来自该用户的自述，用于决定回答的组织方式："

# 画像为空时的轻提示。只问一个，不追问，且只在任务确实需要时问。
EMPTY_HINT = (
    "【用户画像未填写】这位用户还没有填写投资偏好。"
    "只有在本次任务确实需要个性化判断时（例如拿不准该给多深的分析、要不要给多空对比），"
    "才在回答末尾顺带问 1 个最关键的偏好问题；一次只问一个，不要连续追问，"
    "也不要在每次回答里重复询问。"
)


def _skip(inputs: Any) -> bool:
    """恢复类事件不是用户主动提问的轮次，不注入。"""
    if isinstance(inputs, (ExternalExecutionResultEvent, UserConfirmResultEvent)):
        return True
    return False


class UserProfileMiddleware(MiddlewareBase):
    def __init__(
        self,
        *,
        base_url: str,
        internal_token: str,
        user_id_provider: Callable[[], str | None] | None = None,
        tenant_id_provider: Callable[[], str | None] | None = None,
        timeout: float = 2.0,
        cache_ttl: float = 60.0,
        enabled: bool = True,
        header: str = DEFAULT_HEADER,
        max_chars: int = 2400,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._user_id_provider = user_id_provider
        self._tenant_id_provider = tenant_id_provider
        self._timeout = float(timeout)
        self._cache_ttl = float(cache_ttl)
        self._enabled = bool(enabled)
        self._header = header
        self._max_chars = int(max_chars)
        self._client: httpx.AsyncClient | None = None
        # user_id -> (expire_at, injected_text)
        self._cache: dict[str, tuple[float, str]] = {}

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self._timeout),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    def _resolve(self, provider: Callable[[], str | None] | None) -> str | None:
        if provider is None:
            return None
        try:
            value = provider()
        except Exception:  # noqa: BLE001
            logger.warning("user_profile: provider 失败", exc_info=True)
            return None
        text = str(value or "").strip()
        return text or None

    async def _fetch(self, user_id: str, tenant_id: str) -> str:
        """返回可直接注入的文本；空字符串表示不注入。

        取数走 ``context_sources``，与快路共用同一份实现——只在这里做
        "空画像补轻提示"和缓存，注入方式仍归中间件。
        """
        cached = self._cache.get(user_id)
        now = time.monotonic()
        if cached and cached[0] > now:
            return cached[1]

        rendered = await fetch_profile_text(
            self._http(),
            base_url=self._base_url,
            internal_token=self._internal_token,
            user_id=user_id,
            tenant_id=tenant_id,
            max_chars=self._max_chars,
        )
        text = rendered if rendered else EMPTY_HINT
        if len(text) > self._max_chars:
            text = text[: self._max_chars] + "…"

        if self._cache_ttl > 0:
            self._cache[user_id] = (now + self._cache_ttl, text)
        return text

    def _build_message(self, text: str) -> Msg:
        return AssistantMsg(
            name="profile",
            content=[HintBlock(hint=f"{self._header}\n{text}")],
        )

    async def on_reply(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., Any],
    ) -> Any:
        user_id = self._resolve(self._user_id_provider)
        tenant_id = self._resolve(self._tenant_id_provider)

        if not self._enabled or not user_id or not tenant_id or _skip(input_kwargs.get("inputs")):
            async for item in next_handler(**input_kwargs):
                yield item
            return

        text = ""
        try:
            text = await self._fetch(user_id, tenant_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("user_profile 拉取失败 user_id=%s: %s", user_id, exc)

        injected_msg: Msg | None = None
        try:
            async for item in next_handler(**input_kwargs):
                if injected_msg is None and text and isinstance(item, ReplyStartEvent):
                    injected_msg = self._build_message(text)
                    agent.state.context.append(injected_msg)
                    logger.info(
                        "user_profile 注入 user_id=%s chars=%d head=%r",
                        user_id, len(text), text[:40],
                    )
                yield item
        finally:
            if injected_msg is not None:
                try:
                    agent.state.context.remove(injected_msg)
                except ValueError:
                    pass

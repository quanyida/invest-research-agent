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

from agent_service.agents.conversation_summary import dedupe_long_term
from agent_service.agents.context_sources import fetch_memory_context, fetch_profile_text

logger = logging.getLogger(__name__)

DEFAULT_HEADER = "【用户画像与长期记忆】以下内容用于个性化回答；记忆条目带有来源与置信度，仅供参考："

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
        profile_enabled: bool = True,
        header: str = DEFAULT_HEADER,
        max_chars: int = 2400,
        memory_base_url: str = "",
        memory_budget: int | None = None,
        recent_questions: tuple[str, ...] = (),
        task_type_provider: Callable[[], str | None] | None = None,
        conversation_history_hint: str = "",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._user_id_provider = user_id_provider
        self._tenant_id_provider = tenant_id_provider
        self._timeout = float(timeout)
        self._cache_ttl = float(cache_ttl)
        self._enabled = bool(enabled)
        self._profile_enabled = bool(profile_enabled)
        self._header = header
        self._max_chars = int(max_chars)
        # 注入层的第二段：记忆索引（画像摘要 + 主题页 + 最近结论），服务端已按预算拼好
        self._memory_base_url = str(memory_base_url or "").rstrip("/")
        self._memory_budget = memory_budget
        self._recent_questions = recent_questions
        self._task_type_provider = task_type_provider
        self._conversation_history_hint = conversation_history_hint
        self._client: httpx.AsyncClient | None = None
        # user_id -> (expire_at, 画像文本)；记忆段每轮现取，不进缓存
        self._cache: dict[tuple[str, str], tuple[float, str]] = {}
        # 本轮实际注入了多少字。给 runtime 上报用——"没调记忆工具却答对了"
        # 必须能证明是注入层给的，否则测试无法区分"召回到了"和"模型猜对了"。
        self.last_injected_chars = 0
        self.last_memory_chars = 0
        self._last_memory_text = ""
        # 诊断用：本轮真正注入的全文。经 memory_context SSE 上报给测试框架，
        # 用于区分「召回排序没给到」和「模型拿到了却没用」。只含发起请求用户自己的内容。
        self.last_injected_text = ""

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

    async def _fetch(self, user_id: str, tenant_id: str, query: str = "", task_type: str = "chat") -> str:
        """返回可直接注入的文本；空字符串表示不注入。

        取数走 ``context_sources``，与快路共用同一份实现——只在这里做
        "空画像补轻提示"和缓存，注入方式仍归中间件。

        **画像进缓存，记忆段不进**。画像以天为单位变化，记忆以轮为单位变化：
        同一会话里第 3 轮还没有任何记忆、第 5 轮刚抽出来一条，缓存会把第 3 轮
        的"空"锁 60 秒，注入层就永远慢半拍（实测 S01 第 15 轮 chars=114 全是
        空画像提示、recall_chars=0，就是这个原因）。记忆段是本机 HTTP，代价可忽略。
        """
        now = time.monotonic()
        cache_key = (tenant_id, user_id)
        rendered = ""
        if self._profile_enabled:
            cached = self._cache.get(cache_key)
            if cached and cached[0] > now:
                rendered = cached[1]
            else:
                rendered = await fetch_profile_text(
                    self._http(), base_url=self._base_url,
                    internal_token=self._internal_token, user_id=user_id,
                    tenant_id=tenant_id, max_chars=self._max_chars,
                )
                if self._cache_ttl > 0:
                    self._cache[cache_key] = (now + self._cache_ttl, rendered)

        # 注入层两段：用户自述（画像）+ 记忆索引。记忆索引拿不到就不加，
        # 但画像为空时不再补"请询问偏好"——有记忆说明这不是新用户。
        memory_text = ""
        if self._memory_base_url:
            memory_text = await fetch_memory_context(
                self._http(),
                base_url=self._memory_base_url,
                user_id=user_id,
                tenant_id=tenant_id,
                query=query,
                task_type=task_type,
                budget=self._memory_budget,
                recent_questions=self._recent_questions,
            )
        memory_text = dedupe_long_term(memory_text, self._conversation_history_hint)
        self._last_memory_text = memory_text
        if rendered and memory_text:
            text = f"{rendered}\n\n{memory_text}"
        elif rendered:
            text = rendered
        elif memory_text:
            text = memory_text
        else:
            text = EMPTY_HINT if self._profile_enabled else ""
        # API profile is capped on fetch. L4 already packs complete source references.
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
        self.last_injected_text = ""
        self._last_memory_text = ""
        self.last_injected_chars = 0
        self.last_memory_chars = 0
        user_id = self._resolve(self._user_id_provider)
        tenant_id = self._resolve(self._tenant_id_provider)

        if not self._enabled or not user_id or not tenant_id or _skip(input_kwargs.get("inputs")):
            async for item in next_handler(**input_kwargs):
                yield item
            return

        text = ""
        self.last_injected_chars = 0
        self.last_memory_chars = 0
        inputs = input_kwargs.get("inputs")
        messages = inputs if isinstance(inputs, list) else [inputs]
        query = "\n".join(
            str(message.get_text_content() or "")
            for message in messages
            if isinstance(message, Msg) and getattr(message, "role", "") == "user"
        )
        task_type = "chat"
        if self._task_type_provider is not None:
            try:
                raw_task = str(self._task_type_provider() or "chat").lower()
                task_type = "research" if any(x in raw_task for x in ("research", "deep")) else ("portfolio" if "portfolio" in raw_task else "chat")
            except Exception:
                task_type = "chat"
        try:
            text = await self._fetch(user_id, tenant_id, query, task_type)
        except Exception as exc:  # noqa: BLE001
            logger.warning("user_profile 拉取失败 (%s)", type(exc).__name__)

        injected_msg: Msg | None = None
        try:
            async for item in next_handler(**input_kwargs):
                if injected_msg is None and text and isinstance(item, ReplyStartEvent):
                    injected_msg = self._build_message(text)
                    agent.state.context.append(injected_msg)
                    self.last_injected_chars = len(text)
                    self.last_injected_text = text
                    # 记忆索引段单独计：只有它才是"跨会话召回"，画像可能是用户手填的
                    self.last_memory_chars = len(self._last_memory_text)
                    logger.info(
                        "user_profile 注入 chars=%d memory_chars=%d",
                        len(text), self.last_memory_chars,
                    )
                yield item
        finally:
            if injected_msg is not None:
                try:
                    agent.state.context.remove(injected_msg)
                except ValueError:
                    pass

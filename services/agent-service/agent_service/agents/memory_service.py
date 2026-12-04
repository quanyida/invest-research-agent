"""记忆服务中间件：把 memory-service 的召回结果注入 Agent 上下文。

设计参考 AgentScope 自带的 ``Mem0Middleware``，但有几处刻意不同：

1. **注入在 context，不在 system**。业务四层记忆走 system prompt，
   本中间件只负责"这一轮相关的长期记忆"，落到 ``state.context``，
   紧跟用户消息之后。
2. **注入的消息在轮次结束时移除**。Mem0Middleware 让 hint 常驻，
   长会话会一轮堆一条；这里每轮重建、每轮清理，不累积。
3. **记忆在独立服务里**，通过 HTTP 访问，不绑定任何 SDK。

失败策略与 mem0 一致：检索或写入失败只记 warning，绝不打断对话。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

import httpx

from agentscope.event import (
    ExternalExecutionResultEvent,
    ReplyStartEvent,
    UserConfirmResultEvent,
)
from agentscope.message import AssistantMsg, HintBlock, Msg
from agentscope.middleware import MiddlewareBase

logger = logging.getLogger(__name__)

DEFAULT_HEADER = "【长期记忆】以下是与当前问题相关的历史记忆，仅供参考，与本次回答冲突时以本次分析为准："
DEFAULT_INTRO = ""


def extract_query_text(inputs: Any) -> str | None:
    """从 agent inputs 里取出用户本轮的文字。

    恢复类事件（外部执行结果、用户确认结果）返回 None，
    这类轮次既不该检索也不该写入。
    """
    if inputs is None:
        return None
    if isinstance(inputs, (ExternalExecutionResultEvent, UserConfirmResultEvent)):
        return None

    msgs = inputs if isinstance(inputs, list) else [inputs]
    texts: list[str] = []
    for m in msgs:
        if not isinstance(m, Msg) or m.role != "user":
            continue
        text = m.get_text_content()
        if text:
            texts.append(text)
    return "\n".join(texts) if texts else None


class MemoryServiceMiddleware(MiddlewareBase):
    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8765",
        user_id_provider: Callable[[], str | None] | None = None,
        agent_id: str | None = None,
        top_k: int = 5,
        min_score: float | None = 0.45,
        kinds: list[str] | None = None,
        enabled: bool = True,
        timeout: float = 3.0,
        memory_header: str = DEFAULT_HEADER,
        memory_intro: str = DEFAULT_INTRO,
        max_item_chars: int = 200,
        write_exchange: bool = True,
        write_kind: str = "episode",
        write_importance: float = 0.25,
        write_max_chars: int = 1500,
        await_write: bool = False,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._user_id_provider = user_id_provider
        self._agent_id = agent_id
        self._top_k = int(top_k)
        self._min_score = min_score
        self._kinds = kinds
        self._enabled = bool(enabled)
        self._timeout = float(timeout)
        self._header = memory_header
        self._intro = memory_intro
        self._max_item_chars = max_item_chars
        self._write_exchange = bool(write_exchange)
        self._write_kind = write_kind
        self._write_importance = float(write_importance)
        self._write_max_chars = int(write_max_chars)
        self._await_write = bool(await_write)
        self._client: httpx.AsyncClient | None = None
        self._bg_tasks: set[asyncio.Task] = set()
        # 最近一轮召回条数：回答守卫据此判断能否保留"只靠记忆"的回答
        self._last_hits = 0

    @property
    def last_hits(self) -> int:
        return self._last_hits

    # ---------------- 内部工具 ----------------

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

    def _resolve_user_id(self) -> str | None:
        if self._user_id_provider is None:
            return None
        try:
            value = self._user_id_provider()
        except Exception:  # noqa: BLE001
            logger.warning("memory_service: user_id provider 失败", exc_info=True)
            return None
        text = str(value or "").strip()
        return text or None

    async def _search(self, user_id: str, query: str) -> list[str]:
        body = {
            "user_id": user_id,
            "query": query[:2000],
            "top_k": self._top_k,
        }
        if self._kinds:
            body["kinds"] = self._kinds
        if self._min_score is not None:
            body["min_score"] = self._min_score

        resp = await self._http().post("/search", json=body)
        resp.raise_for_status()
        payload = resp.json()

        out: list[str] = []
        for hit in payload.get("hits") or []:
            text = str(hit.get("content") or "").strip()
            if not text:
                continue
            if len(text) > self._max_item_chars:
                text = text[: self._max_item_chars] + "…"
            out.append(text)
        return out

    def _build_memory_message(self, memories: list[str]) -> Msg:
        bullets = "\n".join(f"- {m}" for m in memories)
        parts = [self._header]
        if self._intro:
            parts.append(self._intro)
        parts.append(bullets)
        return AssistantMsg(
            name="memory",
            content=[HintBlock(hint="\n".join(parts))],
        )

    async def _post_memory(self, user_id: str, content: str) -> None:
        body: dict[str, Any] = {
            "user_id": user_id,
            "content": content,
            "kind": self._write_kind,
            "importance": self._write_importance,
        }
        if self._agent_id:
            body["agent_id"] = self._agent_id
        resp = await self._http().post("/memories", json=body)
        resp.raise_for_status()

    async def _dispatch_write(
        self, user_id: str, query: str, answer: str,
    ) -> None:
        if not self._write_exchange:
            return
        content = f"问：{query}\n答：{answer}".strip()
        if len(content) > self._write_max_chars:
            content = content[: self._write_max_chars] + "…"

        if self._await_write:
            try:
                await self._post_memory(user_id, content)
                logger.info("memory_service 写回完成 user_id=%s", user_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("memory_service 写回失败 user_id=%s: %s", user_id, exc)
            return

        async def _bg() -> None:
            try:
                await self._post_memory(user_id, content)
                logger.info("memory_service 后台写回完成 user_id=%s", user_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "memory_service 后台写回失败 user_id=%s: %s", user_id, exc,
                )

        task = asyncio.create_task(_bg())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    # ---------------- 钩子 ----------------

    async def on_reply(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., Any],
    ) -> Any:
        if not self._enabled:
            async for item in next_handler(**input_kwargs):
                yield item
            return

        user_id = self._resolve_user_id()
        query_text = extract_query_text(input_kwargs.get("inputs"))
        self._last_hits = 0

        memories: list[str] = []
        if user_id and query_text:
            try:
                memories = await self._search(user_id, query_text)
                self._last_hits = len(memories)
                logger.info(
                    "memory_service 召回 user_id=%s hits=%d query=%r",
                    user_id, len(memories), query_text[:40],
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("memory_service 召回失败 user_id=%s: %s", user_id, exc)

        injected_msg: Msg | None = None
        final_msg: Msg | None = None

        try:
            async for item in next_handler(**input_kwargs):
                if injected_msg is None and memories and isinstance(item, ReplyStartEvent):
                    injected_msg = self._build_memory_message(memories)
                    agent.state.context.append(injected_msg)
                if isinstance(item, Msg) and getattr(item, "role", "") == "assistant":
                    final_msg = item
                yield item
        finally:
            # 每轮清理，避免 hint 在 context 里逐轮累积
            if injected_msg is not None:
                try:
                    agent.state.context.remove(injected_msg)
                except ValueError:
                    # 已被压缩阶段移走，忽略
                    pass

            if user_id and query_text and final_msg is not None:
                answer = final_msg.get_text_content() or ""
                if answer.strip():
                    await self._dispatch_write(user_id, query_text, answer)

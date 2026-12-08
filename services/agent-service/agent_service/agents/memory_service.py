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

from agent_service.agents.context_sources import search_memories
from agent_service.agents.memory_extractor import (
    extract_memories,
    query_hints,
    summarize_candidates,
    worth_extracting,
)

logger = logging.getLogger(__name__)

DEFAULT_HEADER = "【长期记忆】以下是与当前问题相关的历史记忆，仅供参考，与本次回答冲突时以本次分析为准："
DEFAULT_INTRO = ""


def memory_writer_from_settings(
    settings: Any,
    *,
    user_id: str | None,
    tenant_id: str | None,
    agent_id: str | None = None,
) -> "MemoryServiceMiddleware | None":
    """按配置造一个「只写不读」的中间件实例，给没有钩子的快路用。

    快路不走 AgentScope 中间件，但记忆写入不该因此只在慢路生效——
    同一套抽取与冲突规则，两路共用。
    """
    base_url = str(getattr(settings, "memory_service_url", "") or "").strip()
    if not base_url or not user_id:
        return None
    return MemoryServiceMiddleware(
        base_url=base_url,
        user_id_provider=lambda: user_id,
        tenant_id_provider=lambda: tenant_id,
        agent_id=agent_id,
        write_exchange=bool(getattr(settings, "memory_service_write", True)),
        write_mode=str(getattr(settings, "memory_extract_mode", "extract") or "extract"),
        await_write=True,
        extract_max_items=int(getattr(settings, "memory_extract_max_items", 3) or 3),
        extract_timeout=float(
            getattr(settings, "memory_extract_timeout_seconds", 25) or 25
        ),
    )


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
        tenant_id_provider: Callable[[], str | None] | None = None,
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
        write_mode: str = "extract",
        write_kind: str = "episode",
        write_importance: float = 0.25,
        write_max_chars: int = 1500,
        await_write: bool = False,
        llm: Any | None = None,
        extract_max_items: int = 3,
        extract_timeout: float = 25.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._user_id_provider = user_id_provider
        self._tenant_id_provider = tenant_id_provider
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
        self._write_mode = write_mode if write_mode in ("extract", "raw") else "extract"
        self._write_kind = write_kind
        self._write_importance = float(write_importance)
        self._write_max_chars = int(write_max_chars)
        self._await_write = bool(await_write)
        self._llm = llm
        self._extract_max_items = max(0, int(extract_max_items))
        self._extract_timeout = float(extract_timeout)
        self._client: httpx.AsyncClient | None = None
        self._bg_tasks: set[asyncio.Task] = set()
        self._bg_remaining = 0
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

    def _resolve_tenant_id(self) -> str | None:
        if self._tenant_id_provider is None:
            return None
        try:
            value = self._tenant_id_provider()
        except Exception:  # noqa: BLE001
            logger.warning("memory_service: tenant_id provider 失败", exc_info=True)
            return None
        text = str(value or "").strip()
        return text or None

    def _get_llm(self) -> Any | None:
        if self._llm is not None:
            return self._llm
        try:
            from agent_service.infrastructure.llm.client import get_llm_client

            self._llm = get_llm_client()
        except Exception as exc:  # noqa: BLE001
            logger.warning("memory_service: 取 LLM 客户端失败: %s", exc)
            return None
        return self._llm

    async def _search(self, user_id: str, query: str) -> list[str]:
        """检索走 ``context_sources``，与快路共用同一份取数与截断规则。

        中间件仍负责"什么时候检索、注入到哪、要不要写回"，这里只管发请求。
        """

        hints = query_hints(query)
        kinds = hints.get("kinds") or self._kinds
        return await search_memories(
            self._http(),
            base_url=self._base_url,
            user_id=user_id,
            query=query,
            top_k=self._top_k,
            min_score=self._min_score,
            max_item_chars=self._max_item_chars,
            kinds=kinds,
            ticker=hints.get("ticker"),
            tenant_id=self._resolve_tenant_id(),
        )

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

    async def _post_memory(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        body: dict[str, Any] = {"user_id": user_id, "content": payload["content"]}
        body["kind"] = payload.get("kind") or self._write_kind
        body["importance"] = float(payload.get("importance", self._write_importance))
        body["source"] = payload.get("source") or "user_explicit"
        if payload.get("metadata"):
            body["metadata"] = payload["metadata"]
        if payload.get("dimension"):
            body["dimension"] = payload["dimension"]
        if self._agent_id:
            body["agent_id"] = self._agent_id
        tenant_id = self._resolve_tenant_id()
        if tenant_id:
            body["tenant_id"] = tenant_id
        resp = await self._http().post("/memories", json=body)
        resp.raise_for_status()
        return resp.json()

    async def _post_raw_exchange(self, user_id: str, query: str, answer: str) -> None:
        """旧的原始问答写入路径，只在 ``write_mode="raw"`` 时启用，留作对比。"""
        content = f"问：{query}\n答：{answer}".strip()
        if len(content) > self._write_max_chars:
            content = content[: self._write_max_chars] + "…"
        await self._post_memory(
            user_id,
            {
                "content": content,
                "kind": self._write_kind,
                "importance": self._write_importance,
                "source": "external_source",
            },
        )

    async def _extract_and_write(self, user_id: str, query: str, answer: str) -> None:
        """记忆抽取 + 写入。任何失败只记 warning，不写垃圾、不回退成原文。"""
        if self._extract_max_items <= 0:
            return
        llm = self._get_llm()
        if llm is None:
            logger.warning("memory_service 抽取跳过：没有可用 LLM user_id=%s", user_id)
            return

        candidates = await extract_memories(
            llm,
            query,
            answer,
            max_items=self._extract_max_items,
            timeout=self._extract_timeout,
        )
        if not candidates:
            logger.info("memory_service 抽取为空 user_id=%s", user_id)
            return

        actions: list[str] = []
        for item in candidates:
            try:
                result = await self._post_memory(user_id, item)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "memory_service 写入失败 user_id=%s kind=%s: %s",
                    user_id, item.get("kind"), exc,
                )
                continue
            action = str(result.get("action") or "insert")
            actions.append(f"{item.get('kind')}:{action}")
            if action == "insert":
                logger.info(
                    "memory_service 记忆入库 user_id=%s id=%s kind=%s",
                    user_id, result.get("id"), item.get("kind"),
                )
            elif action == "supersede":
                logger.info(
                    "memory_service 观点更新 user_id=%s superseded=%s new=%s",
                    user_id, result.get("superseded"), result.get("id"),
                )

        if actions:
            logger.info(
                "memory_service 抽取完成 user_id=%s cands=%s actions=%s",
                user_id, summarize_candidates(candidates), ",".join(actions),
            )

    async def _dispatch_write(
        self, user_id: str, query: str, answer: str,
    ) -> None:
        if not self._write_exchange:
            return

        if self._write_mode == "raw":
            runner = lambda: self._post_raw_exchange(user_id, query, answer)  # noqa: E731
        else:
            if not worth_extracting(query):
                logger.info("memory_service 规则过滤：本轮无记忆信号 user_id=%s", user_id)
                return
            runner = lambda: self._extract_and_write(user_id, query, answer)  # noqa: E731

        if self._await_write:
            try:
                await runner()
            except Exception as exc:  # noqa: BLE001
                logger.warning("memory_service 写回失败 user_id=%s: %s", user_id, exc)
            finally:
                await self.aclose()
            return

        async def _bg() -> None:
            try:
                await runner()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "memory_service 后台写回失败 user_id=%s: %s", user_id, exc,
                )
            finally:
                self._bg_remaining -= 1
                if self._bg_remaining <= 0:
                    self._bg_remaining = 0
                    # 用完即关：中间件每轮新建，不关会按轮次泄漏连接
                    await self.aclose()

        self._bg_remaining += 1
        task = asyncio.create_task(_bg())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    # ---------------- 钩子 ----------------

    async def write_turn(self, user_id: str, query: str, answer: str) -> None:
        """独立写入入口：调用方自己负责放到后台，这里写完就关连接。"""
        try:
            await self._dispatch_write(user_id, query, answer)
        finally:
            await self.aclose()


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

            if self._bg_remaining == 0:
                await self.aclose()

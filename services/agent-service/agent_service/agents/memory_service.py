"""Agent -> Memory Service 的 L1 轮次提交适配器。

本模块不再在 Agent 进程内执行 LLM 抽取或 Dreaming，也不负责预取 L2/L3：
- 每轮回答完成后，通过 HTTP 提交 request_id 和检索索引文本；
- Memory Service 将完整原文读取、L2 抽取和 Dreaming 投递到持久化作业队列；
- L2/L3 的按需检索由 MCP 工具提供，L4 由 context_sources 统一组装。

失败只记录 warning，不阻断用户回答；提交请求本身是短 HTTP 调用，不承载 LLM。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

import httpx

from agentscope.event import ExternalExecutionResultEvent, UserConfirmResultEvent
from agentscope.message import Msg
from agentscope.middleware import MiddlewareBase

from agent_service.agents.memory_mcp import MEMORY_TOOL_NAMES

logger = logging.getLogger(__name__)


def memory_writer_from_settings(
    settings: Any,
    *,
    user_id: str | None,
    tenant_id: str | None,
    conversation_id_provider: Callable[[], str | None] | None = None,
    turn_provider: Callable[[], int | None] | None = None,
    request_id_provider: Callable[[], str | None] | None = None,
) -> "MemoryServiceMiddleware | None":
    """按配置造一个「只写不读」的中间件实例，给没有钩子的快路用。

    快路不走 AgentScope 中间件，但 L1 轮次索引仍由 Memory Service 持久化接收；
    L2 抽取与 Dreaming 统一由 Memory Service Worker 执行。
    """
    base_url = str(getattr(settings, "memory_service_url", "") or "").strip()
    if not base_url or not user_id:
        return None
    return MemoryServiceMiddleware(
        base_url=base_url,
        user_id_provider=lambda: user_id,
        tenant_id_provider=lambda: tenant_id,
        conversation_id_provider=conversation_id_provider,
        turn_provider=turn_provider,
        request_id_provider=request_id_provider,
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
        enabled: bool = True,
        timeout: float = 3.0,
        conversation_id_provider: Callable[[], str | None] | None = None,
        turn_provider: Callable[[], int | None] | None = None,
        request_id_provider: Callable[[], str | None] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._user_id_provider = user_id_provider
        self._tenant_id_provider = tenant_id_provider
        self._enabled = bool(enabled)
        self._timeout = float(timeout)
        self._client: httpx.AsyncClient | None = None
        # 本轮是否调用过记忆工具（不是召回条数）：答案守卫据此放行"只靠记忆"的回答
        self._last_hits = 0
        # 写入需要的三个标识：会话、轮次、本轮请求。读取侧走 MCP，不需要它们。
        self._conversation_id_provider = conversation_id_provider
        self._turn_provider = turn_provider
        self._request_id_provider = request_id_provider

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

    def _resolve_conversation_id(self) -> str | None:
        return self._call_provider(self._conversation_id_provider, "conversation_id")

    def _resolve_request_id(self) -> str | None:
        return self._call_provider(self._request_id_provider, "request_id")

    def _resolve_turn(self) -> int:
        if self._turn_provider is None:
            return 0
        try:
            return max(0, int(self._turn_provider() or 0))
        except Exception:  # noqa: BLE001
            logger.warning("memory_service: turn provider 失败", exc_info=True)
            return 0

    @staticmethod
    def _call_provider(provider: Callable[[], str | None] | None, label: str) -> str | None:
        if provider is None:
            return None
        try:
            value = provider()
        except Exception:  # noqa: BLE001
            logger.warning("memory_service: %s provider 失败", label, exc_info=True)
            return None
        text = str(value or "").strip()
        return text or None

    # ---------------- 钩子 ----------------

    async def write_turn(self, user_id: str, query: str, answer: str) -> dict[str, Any] | None:
        """独立写入入口：只提交 L1 轮次；L2 抽取由 Memory Service 的持久化队列执行。"""
        try:
            return await self._write_turn(user_id, query, answer)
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
        final_msg: Msg | None = None

        try:
            async for item in next_handler(**input_kwargs):
                if isinstance(item, Msg) and getattr(item, "role", "") == "assistant":
                    final_msg = item
                yield item
        finally:
            # 不再预取记忆塞进 context：查不查历史由模型通过 MCP 工具自己决定。
            # 这里只统计"本轮调过几次记忆工具"，供答案守卫放行"只靠记忆"的回答。
            self._last_hits = self._count_memory_calls(agent)

            if user_id and query_text and final_msg is not None:
                answer = final_msg.get_text_content() or ""
                if answer.strip():
                    try:
                        await self._write_turn(user_id, query_text, answer)
                    except Exception as exc:  # noqa: BLE001 - 索引失败不该拖垮回答
                        logger.warning(
                            "memory_service 轮次索引失败 user_id=%s: %s", user_id, exc,
                        )
            await self.aclose()

    # ---------------- 轮次索引 ----------------

    @staticmethod
    def _count_memory_calls(agent: Any) -> int:
        """数本轮 context 里出现过多少次记忆工具调用。"""
        try:
            messages = list(getattr(getattr(agent, "state", None), "context", None) or [])
        except Exception:  # noqa: BLE001
            return 0
        count = 0
        for message in messages:
            content = getattr(message, "content", None)
            if not isinstance(content, (list, tuple)):
                continue
            for block in content:
                name = getattr(block, "name", None)
                if not name:
                    continue
                # AgentScope 会把 MCP 工具名加前缀：mcp__memory__memory_search
                text = str(name)
                core = text.split("__")[-1] if text.startswith("mcp__") else text
                if core in MEMORY_TOOL_NAMES:
                    count += 1
        return count

    async def _write_turn(self, user_id: str, query: str, answer: str) -> dict[str, Any] | None:
        """登记 L1 引用（不是写入原文）。

        原文只存 api_db.messages，记忆库只留 request_id / message_id 指针，
        L2 抽取时由记忆服务按 request_id 回读。所以这里不再发文本：
        ``user_text`` / ``assistant_text`` 一旦发过去，就等于把原文又抄一份，
        抄的还是有截断的副本——检索会命中副本，引用却要回原文，两处不一致。

        ``query`` / ``answer`` 保留在签名里只为调用方不改动，函数内不读取。
        """
        del query, answer
        request_id = self._resolve_request_id()
        conversation_id = self._resolve_conversation_id()
        if not request_id or not conversation_id:
            logger.info(
                "memory_service 跳过轮次索引：request_id=%s conversation_id=%s",
                request_id, conversation_id,
            )
            return None
        body: dict[str, Any] = {
            "request_id": request_id,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "turn": self._resolve_turn(),
        }
        tenant_id = self._resolve_tenant_id()
        if tenant_id:
            body["tenant_id"] = tenant_id
        resp = await self._http().post("/turns", json=body)
        resp.raise_for_status()
        return resp.json()

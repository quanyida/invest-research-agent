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

from agent_service.agents.memory_extractor import extract_memories, summarize_candidates
from agent_service.agents.memory_mcp import MEMORY_TOOL_NAMES

logger = logging.getLogger(__name__)

DEFAULT_INTRO = ""


def memory_writer_from_settings(
    settings: Any,
    *,
    user_id: str | None,
    tenant_id: str | None,
    agent_id: str | None = None,
    conversation_id_provider: Callable[[], str | None] | None = None,
    turn_provider: Callable[[], int | None] | None = None,
    request_id_provider: Callable[[], str | None] | None = None,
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
        conversation_id_provider=conversation_id_provider,
        turn_provider=turn_provider,
        request_id_provider=request_id_provider,
        settings=settings,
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
        memory_header: str = "",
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
        conversation_id_provider: Callable[[], str | None] | None = None,
        turn_provider: Callable[[], int | None] | None = None,
        request_id_provider: Callable[[], str | None] | None = None,
        settings: Any | None = None,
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
        # 本轮是否调用过记忆工具（不是召回条数）：答案守卫据此放行"只靠记忆"的回答
        self._last_hits = 0
        # 写入需要的三个标识：会话、轮次、本轮请求。读取侧走 MCP，不需要它们。
        self._conversation_id_provider = conversation_id_provider
        self._turn_provider = turn_provider
        self._request_id_provider = request_id_provider
        self._settings = settings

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
        """读取已交给 Agent 侧的记忆工具，这里只保留向下兼容的空实现。

        方案定的读链路是「工具面由记忆服务声明、模型自己决定何时调」，
        中间件不再预取记忆塞进 context——预取等于用代码替模型做了"要不要查历史"
        的判断。留着这个方法是为了老的调用点不炸，返回空列表。
        """
        return []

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

    async def _post_memory(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        body: dict[str, Any] = {"user_id": user_id, "content": payload["content"]}
        body["kind"] = payload.get("kind") or self._write_kind
        body["source"] = payload.get("source") or "user_explicit"
        # v2 的覆盖键是 topic + dimension：没有 topic 就只能追加，永远不会取代旧条。
        # 抽取器保证 profile 一定带 topic，这里原样透传，不做二次猜测。
        meta = payload.get("metadata") or {}
        topic = payload.get("topic") or meta.get("topic")
        if topic:
            body["topic"] = str(topic)
        if payload.get("dimension") or meta.get("dimension"):
            body["dimension"] = payload.get("dimension") or meta.get("dimension")
        if meta.get("sentiment"):
            body["stance"] = meta["sentiment"]
        if payload.get("reason"):
            body["reason"] = payload["reason"]
        if self._agent_id:
            body["agent_id"] = self._agent_id
        # 会话 ID 不补的话，生产数据全是 NULL，"按会话取集合"整条链路失效
        conversation_id = self._resolve_conversation_id()
        if conversation_id:
            body["conversation_id"] = conversation_id
        # 指针：一条记忆指向产生它的那一轮请求，据此能回溯原文
        episode_id = str(payload.get("episode_id") or "").strip() or self._resolve_request_id()
        if episode_id:
            body["source_request"] = episode_id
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
            # 过滤交给模型：原来那套 worth_extracting 字符串规则已删，
            # "有没有值得记的东西"不该由关键词决定。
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
            await self._write_turn(user_id, query, answer)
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
                    # 轮次索引先落：一句 HTTP，不调 LLM。原文由此可按 request_id 回读，
                    # 是四层里唯一"当轮必达"的写。抽取在它之后，异步。
                    try:
                        await self._write_turn(user_id, query_text, answer)
                    except Exception as exc:  # noqa: BLE001 - 索引失败不该拖垮回答
                        logger.warning(
                            "memory_service 轮次索引失败 user_id=%s: %s", user_id, exc,
                        )
                    await self._dispatch_write(user_id, query_text, answer)

            if self._bg_remaining == 0:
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

    async def _write_turn(self, user_id: str, query: str, answer: str) -> None:
        """写 L1 轮次索引。

        不做摘要：原文本身就是原文，再压一遍只是有损替代品。摘要那条路
        每 N 轮要一次额外 LLM 调用、还会把"两个请求合成一个块"，检索时
        定位不到某一轮的原话——块表因此整个删掉。
        """
        request_id = self._resolve_request_id()
        conversation_id = self._resolve_conversation_id()
        if not request_id or not conversation_id:
            logger.info(
                "memory_service 跳过轮次索引：request_id=%s conversation_id=%s",
                request_id, conversation_id,
            )
            return
        body: dict[str, Any] = {
            "request_id": request_id,
            "user_id": user_id,
            "conversation_id": conversation_id,
            "user_text": query,
            "assistant_text": answer,
            "turn": self._resolve_turn(),
        }
        tenant_id = self._resolve_tenant_id()
        if tenant_id:
            body["tenant_id"] = tenant_id
        resp = await self._http().post("/turns", json=body)
        resp.raise_for_status()

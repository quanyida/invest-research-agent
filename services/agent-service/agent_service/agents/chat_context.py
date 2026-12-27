"""普通聊天的统一上下文：历史窗口 + 投资画像 + 长期记忆。

存在的理由：同一个人问同一个问题，走快路和走 AgentScope 会拿到不同厚度的
上下文——快路只有最近 1–2 轮历史，AgentScope 有画像和记忆。路由是按问题形态
分的，用户感知的却是"同一个助手"；所以两者必须共享同一份上下文来源，只在
**注入方式**上不同：

- AgentScope：画像/记忆作为 hint 消息放进 ``state.context``（中间件做注入）；
- 快路：没有中间件钩子，拼成一段系统提示里的附注。

本模块只负责"取到什么"，不负责"怎么塞"，因此两条路径都能用。

窗口大小也收在这里：以前 answer_only 取 2 轮、single_hop 取 1 轮，同一个
"结合刚才的定义，某公司怎么看"在两条路径里还原意图的能力不一样。现在统一
由 ``window`` 决定（默认取 ``HISTORY_TURNS``，快路取上限 4 轮）。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from agent_service.agents.context_sources import (
    PROFILE_HEADER,
    MEMORY_HEADER,
    fetch_memory_context,
    fetch_profile_text,
)
from agent_service.agents.canonical_turns import complete_turns
from agent_service.agents.history_window import (
    split_history,
    turns_from_history,
    turns_to_messages,
)
from agent_service.clients.history_client import load_history_turns
from agent_service.infrastructure.database import handoff_store

logger = logging.getLogger(__name__)

# 单轮上下文里注入的画像/记忆上限，按字符算——两者都是补充信息，不能挤掉
# 用户这一轮的问题本身。
PROFILE_MAX_CHARS = 1200


@dataclass
class ChatContext:
    """一轮聊天所需的全部上下文，框架无关。"""

    recent_turns: list[dict[str, Any]] = field(default_factory=list)
    profile_text: str = ""
    memories: list[str] = field(default_factory=list)
    memory_context: str = ""
    handoff_summary: str = ""
    handoff_row: dict | None = None
    handoff_covered: int = 0
    history_gap_turns: int = 0
    canonical_history: list[dict] = field(default_factory=list)
    history_source: str = "api"
    history_complete: bool = False
    history_pages: int = 0
    window: int = 0

    @property
    def has_extras(self) -> bool:
        return bool(self.profile_text or self.memories or self.memory_context)

    def hint_block(self) -> str:
        """拼成可插入 system prompt 的一段附注；没有内容时返回空串。

        画像是"这个人是谁"，记忆是"之前聊过什么"，两者分开标头，
        模型才知道哪一条该优先——画像稳定，记忆可能过期。
        """

        parts: list[str] = []
        if self.profile_text:
            parts.append(f"{PROFILE_HEADER}\n{self.profile_text}")
        if self.memory_context:
            parts.append(f"{MEMORY_HEADER}\n{self.memory_context}")
        if self.memories:
            parts.append(f"{MEMORY_HEADER}\n" + "\n".join(f"- {item}" for item in self.memories))
        return "\n\n".join(parts)

    def plain_messages(self, limit: int | None = None) -> list[dict[str, str]]:
        """``{role, content}`` 形式的历史消息，给不走 AgentScope 的路径用。"""

        turns = self.recent_turns
        if limit is not None:
            turns = turns[-max(1, int(limit)) :]
        messages: list[dict[str, str]] = []
        for item in turns:
            question = str(item.get("question") or "").strip()
            answer = str(item.get("answer") or "").strip()
            if question:
                messages.append({"role": "user", "content": question})
            if answer:
                messages.append({"role": "assistant", "content": answer})
        return messages

    def scope_messages(self) -> list[Any]:
        """AgentScope 消息对象，与 ``_load_history_context`` 原来的产出等价。"""

        return turns_to_messages(self.recent_turns)


class ChatContextBuilder:
    """取上下文的唯一入口。所有失败都降级为"没有这部分信息"。"""

    def __init__(self, settings: Any, *, history_loader: Any = None) -> None:
        self.settings = settings
        # 历史读取默认走内部历史接口；注入点留给"按模块打桩"的运行期
        # （AgentScope 侧一直按模块名打桩，统一后仍然有效）。
        self._history_loader = history_loader or load_history_turns
        self._profile_cache: dict[tuple[str, str], tuple[float, str]] = {}
        self._client: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------ HTTP
    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(3.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    # ------------------------------------------------------------------ 取数
    async def _history(self, run: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        info: dict[str, Any] = {
            "history_source": "api",
            "history_complete": False,
            "history_pages": 0,
        }
        turns: list[dict[str, Any]] = []
        try:
            result = await asyncio.to_thread(
                self._history_loader,
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                run.request_id,
                settings=self.settings,
            )
            turns = list(getattr(result, "turns", result) or [])
            info["history_complete"] = bool(getattr(result, "complete", True))
            info["history_pages"] = int(getattr(result, "pages", 0) or 0)
            info["source_rows"] = getattr(result, "source_rows", [])
        except Exception:  # noqa: BLE001 - 历史读不到不影响本轮
            logger.warning("chat context history load failed", exc_info=True)
            info["history_source"] = "unavailable"
        if not turns and getattr(run, "history", None):
            turns = turns_from_history(run.history)
            info["history_source"] = "run_history"
        return turns, info

    async def _profile(self, run: Any, query: str = "") -> str:
        if not bool(getattr(self.settings, "user_profile_enabled", False)):
            return ""
        user_id = str(getattr(run, "user_id", "") or "")
        tenant_id = str(getattr(run, "tenant_id", "") or "")
        if not user_id or not tenant_id:
            return ""
        ttl = float(getattr(self.settings, "user_profile_cache_ttl_seconds", 60) or 0)
        now = time.monotonic()
        cache_key = (tenant_id, user_id)
        cached = self._profile_cache.get(cache_key)
        if cached and cached[0] > now:
            return cached[1]
        try:
            text = await fetch_profile_text(
                self._http(), base_url=str(getattr(self.settings, "api_service_url", "") or ""),
                internal_token=str(getattr(self.settings, "agent_internal_token", "") or ""),
                user_id=user_id, tenant_id=tenant_id, max_chars=PROFILE_MAX_CHARS,
            )
        except Exception as exc:  # noqa: BLE001 - 画像失败只影响个性化
            logger.warning("chat context profile failed: %s", exc)
            return ""
        if ttl > 0:
            self._profile_cache[cache_key] = (now + ttl, text)
        return text

    async def _memory_context(self, run: Any, query: str = "", recent_questions=()) -> str:
        user_id = str(getattr(run, "user_id", "") or "")
        tenant_id = str(getattr(run, "tenant_id", "") or "")
        base_url = str(getattr(self.settings, "memory_service_url", "") or "")
        if not user_id or not tenant_id or not base_url:
            return ""
        try:
            return await fetch_memory_context(
                self._http(), base_url=base_url, user_id=user_id, tenant_id=tenant_id,
                query=query, task_type="chat", recent_questions=recent_questions,
            )
        except Exception as exc:  # noqa: BLE001 - memory failure must not block the answer
            logger.warning("chat context memory V3 failed: %s", exc)
            return ""

    # ------------------------------------------------------------------ 组装
    async def build(
        self,
        run: Any,
        *,
        window: int | None = None,
        query: str | None = None,
        with_history: bool = True,
        with_profile: bool = True,
        with_memory: bool = True,
    ) -> ChatContext:
        """并行取历史、画像、记忆——三者互不依赖，串行就是白等。

        ``with_history=False`` 给"历史另有取法"的调用方用（快路要在单测里
        打桩历史读取），此时 ``recent_turns`` 由调用方自己填。
        """

        size = max(1, int(window or getattr(self.settings, "history_turns", 3) or 3))
        question = (query if query is not None else str(getattr(run, "question", "") or "")).strip()
        (turns, info), profile_text = await asyncio.gather(
            self._history(run) if with_history else _empty_history(),
            self._profile(run, question) if with_profile else _empty_text(),
        )
        memories: list[str] = []
        _early, recent = split_history(turns, size)
        raw = info.get("source_rows") or []
        handoff_summary = ""
        handoff_row = None
        handoff_covered = 0
        history_gap_turns = 0
        canonical_history = []
        if raw and info["history_complete"] and info["history_source"] == "api":
            # Canonical export provides identity even for a regenerated assistant.
            # Do not use adjacency pairing when explicit source rows are available.
            valid = complete_turns(raw)
            recent = valid[-size:]
            if valid and getattr(self.settings, "context_handoff_enabled", True):
                try:
                    row = await asyncio.to_thread(handoff_store.load, handoff_store.scope_of(run))
                    covered = handoff_store.covered_prefix(row, valid)
                    handoff_row, handoff_covered = row, covered
                    canonical_history = valid
                    if covered:
                        handoff_summary = row["summary_text"]
                        recent = valid[covered:][-size:]
                    history_gap_turns = len(valid) - covered - len(recent)
                except Exception as exc:
                    logger.warning("handoff lookup unavailable (%s)", type(exc).__name__)
        memory_context = ""
        if with_memory:
            if getattr(self.settings, "memory_service_url", "") and recent:
                questions = tuple(str(t.get("question") or "") for t in recent[-3:])
                memory_context = await self._memory_context(run, question, questions)
            else:
                memory_context = await self._memory_context(run, question)
        return ChatContext(
            recent_turns=recent,
            handoff_summary=handoff_summary,
            handoff_row=handoff_row,
            handoff_covered=handoff_covered,
            history_gap_turns=history_gap_turns,
            canonical_history=canonical_history,
            profile_text=profile_text,
            memories=list(memories),
            memory_context=memory_context,
            history_source=str(info.get("history_source", "api")),
            history_complete=bool(info.get("history_complete", False)),
            history_pages=int(info.get("history_pages", 0) or 0),
            window=size,
        )


async def _empty_text() -> str:
    return ""


async def _empty_history() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    return [], {"history_source": "none", "history_complete": False, "history_pages": 0}


_builders: dict[int, ChatContextBuilder] = {}


def context_builder_for(settings: Any) -> ChatContextBuilder:
    """按 settings 复用 builder：httpx 客户端与画像缓存都挂在实例上。"""

    key = id(settings)
    builder = _builders.get(key)
    if builder is None:
        builder = ChatContextBuilder(settings)
        _builders[key] = builder
    return builder

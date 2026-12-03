"""压缩拦截中间件：用会话总览填充框架的压缩摘要位。

框架负责"什么时候压"和"保留多少原文"，本中间件负责"压完以后 summary
写什么"。压缩时不再调用模型，直接把会话总览（带覆盖轮次头）写成
``state.summary``，跳过框架的 LLM 摘要调用。

与业务记忆的边界：summary 只承担短期上下文压缩，**不再抑制** system 里的
业务记忆段。结构化条目每轮从数据库注入，压缩快照覆盖到的轮次由
``covered_through`` 过滤，避免同一段历史出现两遍；细粒度依据仍可由
``memory_search`` 按需召回。

若业务记忆为空（新会话、构建失败），直接放行 ``next_handler``，行为与
框架默认完全一致。
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from agentscope.middleware import MiddlewareBase

logger = logging.getLogger(__name__)


class CompactionMiddleware(MiddlewareBase):
    def __init__(
        self,
        *,
        block_provider: Callable[[], str],
        enabled: bool = True,
    ) -> None:
        self._block_provider = block_provider
        self._enabled = bool(enabled)

    def _block(self) -> str:
        try:
            return str(self._block_provider() or "").strip()
        except Exception:
            logger.exception("memory block provider failed")
            return ""

    async def on_compress_context(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., Any],
    ) -> None:
        if not self._enabled:
            return await next_handler(**input_kwargs)

        block = self._block()
        already = str(getattr(agent.state, "summary", "") or "").strip()
        if not block and not already:
            # 没有可用的长期记忆：交给框架生成默认摘要。
            return await next_handler(**input_kwargs)

        try:
            cfg = input_kwargs.get("context_config") or agent.context_config
            kwargs = await agent._prepare_model_input()
            estimated = await agent.model.count_tokens(**kwargs)
            if estimated < cfg.trigger_ratio * agent.model.context_size:
                return
            if not agent.state.context:
                return await next_handler(**input_kwargs)

            tools = kwargs.get("tools", [])
            to_compress, to_reserve = await agent._split_context_for_compression(
                cfg.reserve_ratio * agent.model.context_size,
                tools,
            )
            if not to_compress:
                return await next_handler(**input_kwargs)

            # 与框架默认行为保持一致的收尾：清理未保留消息的读缓存。
            clear_cache = getattr(agent, "_clear_unreserved_read_cache", None)
            if callable(clear_cache):
                try:
                    await clear_cache(to_reserve)
                except Exception:
                    logger.exception("clear read cache failed")

            if block:
                agent.state.summary = block
            agent.state.context = to_reserve
            logger.info(
                "[AGENT %s] memory compaction applied: summary=%d chars "
                "(rewritten=%s), dropped=%d msgs, kept=%d msgs",
                getattr(agent, "name", ""),
                len(str(agent.state.summary or "")),
                bool(block),
                len(to_compress),
                len(to_reserve),
            )
            # 有意不调用 next_handler：跳过框架的 LLM 摘要调用。
            return
        except Exception:
            logger.exception("memory compaction middleware failed; falling back")
            return await next_handler(**input_kwargs)

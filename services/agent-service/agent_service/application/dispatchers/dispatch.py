"""执行编排：一条 run 进来，决定它由哪个执行器跑。

这一层存在的理由只有一个：**执行形态的决策不该焊在 worker 上**。

历史上的形态是 worker 里一句 ``AgentScopeRunner().stream(run)``，于是"跑什么"
只能由提交时就固定的 ``run_type`` 决定，而真正该决定它的信息（问题内容、
本轮可用工具）只有 worker 拿到之后才存在。把决策挪到这里之后：

- ``run_type`` 回到它本来的含义——资源池与预算档位；
- ``route.kind`` 表示执行策略，运行期确定；
- 关掉 ``FAST_PATH_ENABLED`` 就整条回退，不需要回滚代码。
"""
from __future__ import annotations

import logging
from typing import Any, AsyncIterator

logger = logging.getLogger(__name__)

FAST_PATH_RUN_TYPES = {"chat"}


async def dispatch_stream(
    run: Any,
    settings: Any = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """按 run_type + 开关选择执行器，产出与两条轨道一致的事件流。"""

    if settings is None:
        from agent_service.core.config import get_settings

        settings = get_settings()

    run_type = str(getattr(run, "run_type", "chat") or "chat")
    fast_enabled = bool(getattr(settings, "fast_path_enabled", False))

    if fast_enabled and run_type in FAST_PATH_RUN_TYPES:
        from agent_service.application.dispatchers.chat_fast_path import (
            ChatFastPathRunner,
        )

        logger.info(
            "dispatch fast_path run=%s question=%r",
            getattr(run, "run_id", None),
            str(getattr(run, "question", "") or "")[:80],
        )
        async for item in ChatFastPathRunner(settings).stream(run):
            yield item
        return

    from agent_service.agents.agentscope_runtime import AgentScopeRunner

    async for item in AgentScopeRunner().stream(run):
        yield item

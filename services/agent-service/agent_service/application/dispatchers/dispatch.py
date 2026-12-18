"""执行编排：一条 run 进来，交给 AgentScope ReAct 执行器。

历史上这里有一条"快路"（router/planner/chat_fast_path），在 REQ-TOOL-BUILTIN
架构重构中已移除——统一走 AgentScope 原生 ReAct，不再按问题内容做规则路由。
保留这一层是为了让 worker 不直接依赖具体执行器，未来替换执行实现只改这里。
"""
from __future__ import annotations

from typing import Any, AsyncIterator


async def dispatch_stream(
    run: Any,
    settings: Any = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """统一走 AgentScope ReAct，产出事件流。

    ``settings`` 保留为兼容参数（worker / agent_eval 仍会传入），执行器本身
    通过配置单例自行读取所需设置。
    """
    from agent_service.agents.agentscope_runtime import AgentScopeRunner

    async for item in AgentScopeRunner().stream(run):
        yield item

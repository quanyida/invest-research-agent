"""记忆服务 MCP 客户端的装配。

Agent 侧与记忆服务之间只走 MCP：工具面由记忆服务声明，这边只负责
"连谁"和"以谁的身份连"。身份（user_id / tenant_id / conversation_id）
放在 HTTP 头里，不放进工具参数——模型看不到，也就没法填错别人的 id。

连接失败一律返回 None，调用方当作"没有记忆能力"继续跑，不阻断对话。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_MCP_URL = "http://127.0.0.1:8766/mcp"

# 记忆工具的四个名字：守卫靠它判断本轮有没有查过记忆
MEMORY_TOOL_NAMES = frozenset(
    {"memory_search", "knowledge_search", "conversation_search", "conversation_read", "session_overview"}
)


def memory_mcp_url(settings: Any) -> str:
    value = str(getattr(settings, "memory_mcp_url", "") or "").strip()
    return value or DEFAULT_MCP_URL


def build_memory_mcp(
    *,
    settings: Any,
    user_id: str | None,
    tenant_id: str | None = None,
    conversation_id: str | None = None,
) -> Any | None:
    """按当前 run 的身份造一个无状态 MCPClient；条件不全时返回 None。

    每次 run 新建是刻意的：身份写在 headers 里，复用实例会把上一个用户的
    身份带给下一个用户。
    """
    url = memory_mcp_url(settings)
    if not url or not user_id:
        return None

    try:
        from agentscope.mcp import HttpMCPConfig, MCPClient
    except Exception as exc:  # noqa: BLE001 - 老版本 AgentScope 没有 MCP 支持
        logger.warning("memory_mcp: AgentScope MCP 不可用: %s", exc)
        return None

    headers: dict[str, str] = {"x-user-id": str(user_id)}
    if tenant_id:
        headers["x-tenant-id"] = str(tenant_id)
    if conversation_id:
        headers["x-conversation-id"] = str(conversation_id)

    try:
        return MCPClient(
            name="memory",
            is_stateful=False,
            mcp_config=HttpMCPConfig(url=url, headers=headers, timeout=15.0),
            execution_timeout=float(
                getattr(settings, "memory_mcp_timeout_seconds", 30.0) or 30.0
            ),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("memory_mcp: 建 MCPClient 失败: %s", exc)
        return None
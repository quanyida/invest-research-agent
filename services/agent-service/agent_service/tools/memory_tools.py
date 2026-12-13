"""记忆读取里唯一留在本地的工具：``conversation_read``。

三个检索工具走记忆服务的 MCP；原文回读不走去那儿，因为会话原文存在 api_db、
不在记忆库里。api-service 本来就是 Agent 的下游，从这里直接查，比让记忆服务
反向依赖 api-service 干净（方案第 9 节）。

工具是只读的，不产生证据——记忆是背景，不能当本轮结论的依据。
"""
from __future__ import annotations

import logging
from typing import Any

import httpx
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import ToolBase, ToolChunk

logger = logging.getLogger(__name__)

MAX_IDS = 100
READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "message_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "conversation_search 返回的块里带的 message_ids，原样传入",
        },
        "request_ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "memory_search 结果里的 source_message_id",
        },
        "limit": {
            "type": "integer",
            "default": 20,
            "description": "最多返回多少条消息",
        },
    },
    "required": [],
}


def _ok(text: str) -> ToolChunk:
    return ToolChunk(
        content=[TextBlock(type="text", text=text)],
        state=ToolResultState.SUCCESS,
    )


def _err(text: str) -> ToolChunk:
    return ToolChunk(
        content=[TextBlock(type="text", text=text)],
        state=ToolResultState.ERROR,
    )


class ConversationReadTool(ToolBase):
    """按 id 取回会话消息原文。"""

    name = "conversation_read"
    description = (
        "按 id 读会话原文。用户问「你原话是怎么说的」「当时为什么这么判断」「用的什么口径」时，"
        "先用 conversation_search 或 memory_search 拿到 message_ids / source_message_id，"
        "再用这个工具取原话。摘要不能替代原文——论证过程只在原文里。\n"
        "message_ids 与 request_ids 可以同时给，结果按时间序返回。"
    )
    input_schema = READ_SCHEMA
    is_read_only = True
    is_concurrency_safe = True

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx

    async def check_permissions(
        self, tool_input: dict, context: Any
    ) -> PermissionDecision:
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="local read-only memory tool",
        )

    async def call(self, **kwargs: Any) -> ToolChunk:
        settings = getattr(self.ctx, "settings", None)
        base_url = str(getattr(settings, "api_service_url", "") or "").rstrip("/")
        token = str(getattr(settings, "agent_internal_token", "") or "")
        run = getattr(self.ctx, "run", None)
        tenant_id = str(getattr(run, "tenant_id", "") or "")
        user_id = str(getattr(run, "user_id", "") or "")
        if not base_url or not token or not tenant_id or not user_id:
            return _err("原文工具未配置 api-service 地址或内部令牌")

        message_ids = [str(item) for item in (kwargs.get("message_ids") or [])][:MAX_IDS]
        request_ids = [str(item) for item in (kwargs.get("request_ids") or [])][:MAX_IDS]
        if not message_ids and not request_ids:
            return _err("message_ids 与 request_ids 至少要给一个")

        try:
            limit = max(1, min(500, int(kwargs.get("limit") or 20)))
        except (TypeError, ValueError):
            limit = 20

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{base_url}/internal/v1/messages/by-ids",
                    json={
                        "message_ids": message_ids,
                        "request_ids": request_ids,
                        "limit": limit,
                    },
                    headers={
                        "x-internal-token": token,
                        "x-tenant-id": tenant_id,
                        "x-user-id": user_id,
                    },
                )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001 - 读不到原文不该打断对话
            logger.warning("conversation_read 失败: %s", exc)
            return _err(f"读取会话原文失败: {exc}")

        items = payload.get("items") or []
        if not items:
            return _ok("（未取到对应的会话原文，可能已被删除或不属于该用户）")

        lines: list[str] = []
        for item in items:
            role = "用户" if str(item.get("role")) == "user" else "助手"
            created = str(item.get("created_at") or "")
            lines.append(
                f"[{item.get('id')}] {role}（{created}）：{item.get('content') or ''}"
            )
        return _ok("\n\n".join(lines))
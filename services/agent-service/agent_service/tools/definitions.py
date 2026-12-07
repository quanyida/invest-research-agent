"""Agent Service 的统一工具定义。

工具定义只描述能力，不包含数据库、队列或具体执行实现。MCP 工具由
``MCPManager`` 从 Nacos 目录发现后转换为 ``ToolDefinition``。Agent 核心只依赖
本模块，不感知具体 MCP SDK 或数据源。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from packages.source_meta.channels import channel_for_provider

@dataclass(frozen=True)
class ToolDefinition:
    """跨 MCP 工具的统一描述。"""

    tool_id: str
    name: str
    description: str
    parameters_schema: dict[str, Any]
    source_type: str = "mcp"
    source_id: str = ""
    permission: str = "read"
    timeout_seconds: float = 30.0
    enabled: bool = True
    version: str = "1.0"
    server: str = ""
    upstream: str = ""
    provider: str = "mcp"
    source_kind: str = "external"
    source_kind_label: str = "MCP 工具"
    source_name: str = ""
    cache_ttl_seconds: int = 0
    cache_scope: str = "tenant"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def schema(self) -> dict[str, Any]:
        """兼容现有审计/AgentScope 适配层对 ``schema`` 的访问。"""
        return self.parameters_schema

    @property
    def agent_name(self) -> str:
        """LLM 工具名只允许字母、数字、下划线和连字符。"""
        override = str(self.metadata.get("agent_name") or "").strip()
        if override:
            return override
        return self.name.replace(".", "_")

    @property
    def is_read_only(self) -> bool:
        return self.permission in {"read", "readonly", "read-only"}

    @property
    def channel(self) -> str:
        return channel_for_provider(self.provider).key

    @property
    def channel_label(self) -> str:
        return channel_for_provider(self.provider).label

    def source_info(self) -> dict[str, str]:
        return {
            "channel": self.channel,
            "channel_label": self.channel_label,
            "source_kind": self.source_kind,
            "source_kind_label": self.source_kind_label or self.channel_label,
            "source_name": self.source_name,
        }

    def public_payload(self) -> dict[str, Any]:
        return {
            "tool_id": self.tool_id,
            "name": self.name,
            "agent_name": self.agent_name,
            "description": self.description,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "permission": self.permission,
            "timeout_seconds": self.timeout_seconds,
            "enabled": self.enabled,
            "version": self.version,
            "parameters_schema": self.parameters_schema,
        }

def normalize_parameters_schema(schema: Any) -> dict[str, Any]:
    """MCP 返回的 schema 可能缺字段；补齐成可校验的 object schema。"""

    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}, "required": []}
    normalized = dict(schema)
    normalized.setdefault("type", "object")
    normalized.setdefault("properties", {})
    normalized.setdefault("required", [])
    return normalized
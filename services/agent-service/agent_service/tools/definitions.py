"""Agent Service 的统一工具定义。

这里只描述工具能力，不包含数据库、队列或具体工具实现。内置工具由
``packages.tool_meta`` 的静态目录转换而来，MCP 工具由 MCP Manager 在发现
阶段转换为同样的定义。Agent 核心只依赖本模块的 ``ToolDefinition``。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from packages.tool_meta.channels import channel_for_provider
from packages.tool_meta.registry import ToolSpec

@dataclass(frozen=True)
class ToolDefinition:
    """跨内置工具和 MCP 工具的统一描述。"""

    tool_id: str
    name: str
    description: str
    parameters_schema: dict[str, Any]
    source_type: str = "builtin"
    source_id: str = ""
    permission: str = "read"
    timeout_seconds: float = 30.0
    enabled: bool = True
    version: str = "1.0"
    server: str = ""
    upstream: str = ""
    provider: str = ""
    source_kind: str = "unknown"
    source_kind_label: str = ""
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

def definition_from_spec(spec: ToolSpec, *, default_timeout: float = 30.0) -> ToolDefinition:
    """把静态 ToolSpec 转换为统一工具定义。"""

    provider = str(spec.provider or "")
    source_id = str(spec.server or provider or "builtin")
    return ToolDefinition(
        tool_id=f"builtin:{provider}:{spec.name}",
        name=spec.name,
        description=spec.description,
        parameters_schema=spec.schema,
        source_type="builtin",
        source_id=source_id,
        permission="read",
        timeout_seconds=default_timeout,
        enabled=True,
        version="1.0",
        server=spec.server,
        upstream=spec.upstream,
        provider=provider,
        source_kind=spec.source_kind,
        source_kind_label=spec.source_kind_label,
        cache_ttl_seconds=spec.cache_ttl_seconds,
        cache_scope=spec.cache_scope,
    )

def normalize_parameters_schema(schema: Any) -> dict[str, Any]:
    """MCP 返回的 schema 可能缺字段；补齐成可校验的 object schema。"""

    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}, "required": []}
    normalized = dict(schema)
    normalized.setdefault("type", "object")
    normalized.setdefault("properties", {})
    normalized.setdefault("required", [])
    return normalized
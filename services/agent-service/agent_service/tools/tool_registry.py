"""统一 Tool Registry。

Registry 只保存 ``ToolDefinition``，不执行工具。所有工具定义都来自 Nacos
目录下发的 MCP Server：``MCPManager`` 连接后把原生工具注册进来。进程内不再
存在静态工具表，新增工具不需要修改 Agent 代码。
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

from agent_service.tools.definitions import ToolDefinition

logger = logging.getLogger(__name__)

class ToolConflict(ValueError):
    """两个不同工具声明了相同的 LLM 工具名。"""

def _one_line(text: str, limit: int = 160) -> str:
    value = " ".join(str(text or "").split())
    return value[:limit]

class ToolRegistry:
    def __init__(self, definitions: Iterable[ToolDefinition] | None = None) -> None:
        self._by_name: dict[str, ToolDefinition] = {}
        self._by_agent_name: dict[str, str] = {}
        for definition in definitions or []:
            self.register(definition)

    def register(self, definition: ToolDefinition) -> ToolDefinition:
        agent_name = definition.agent_name
        owner = self._by_agent_name.get(agent_name)
        if owner is not None and owner != definition.name:
            raise ToolConflict(
                f"agent tool name {agent_name!r} already used by {owner!r}"
            )
        self._by_name[definition.name] = definition
        self._by_agent_name[agent_name] = definition.name
        return definition

    def unregister(self, name: str) -> bool:
        definition = self.get(name)
        if definition is None:
            return False
        self._by_name.pop(definition.name, None)
        if self._by_agent_name.get(definition.agent_name) == definition.name:
            self._by_agent_name.pop(definition.agent_name, None)
        return True

    def unregister_source(self, source_type: str, source_id: str) -> int:
        removed = 0
        for definition in list(self._by_name.values()):
            if (
                definition.source_type == source_type
                and definition.source_id == source_id
            ):
                if self.unregister(definition.name):
                    removed += 1
        return removed

    def set_enabled(self, name: str, enabled: bool) -> ToolDefinition | None:
        definition = self.get(name)
        if definition is None:
            return None
        updated = ToolDefinition(
            **{
                **definition.__dict__,
                "enabled": bool(enabled),
            }
        )
        self.register(updated)
        return updated

    def get(self, name: str) -> ToolDefinition | None:
        value = str(name or "")
        if value in self._by_name:
            return self._by_name[value]
        canonical = self._by_agent_name.get(value)
        if canonical is not None:
            return self._by_name.get(canonical)
        return None

    def require(self, name: str) -> ToolDefinition:
        definition = self.get(name)
        if definition is None:
            raise KeyError(f"unknown tool: {name}")
        return definition

    def list(self, *, enabled_only: bool = True) -> list[ToolDefinition]:
        values = list(self._by_name.values())
        if enabled_only:
            values = [item for item in values if item.enabled]
        return values

    def names(self, *, enabled_only: bool = True) -> list[str]:
        return [item.name for item in self.list(enabled_only=enabled_only)]

    def agent_names(self, *, enabled_only: bool = True) -> list[str]:
        return [item.agent_name for item in self.list(enabled_only=enabled_only)]

    def catalog(self, *, max_items: int = 0) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for definition in self.list():
            rows.append(
                {
                    "name": definition.agent_name,
                    "tool_id": definition.tool_id,
                    "source_type": definition.source_type,
                    "source_id": definition.source_id,
                    "description": _one_line(definition.description),
                }
            )
            if max_items > 0 and len(rows) >= max_items:
                break
        return rows

    def render_catalog(self, *, max_items: int = 0, max_chars: int = 0) -> str:
        lines: list[str] = []
        used = 0
        for row in self.catalog(max_items=max_items):
            line = (
                f"- {row['name']} [{row['source_type']}:{row['source_id']}]"
                f"：{row['description']}"
            )
            if max_chars > 0 and used + len(line) > max_chars:
                break
            lines.append(line)
            used += len(line)
        return "\n".join(lines)

    def public_tools(self) -> list[dict[str, Any]]:
        return [item.public_payload() for item in self.list()]

    def __len__(self) -> int:
        return len(self._by_name)

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None

def build_tool_registry(settings: Any = None) -> ToolRegistry:
    """构建本轮工具目录：已连接的 Nacos MCP 工具 + Skill+Script 工具。

    Skill+Script 工具由已注册 Skill 目录里的 manifest 声明，与 MCP 工具一样
    进入同一 Registry、走同一审计链。二者都失败时 Agent 仍可启动（无工具）。
    """

    registry = ToolRegistry()
    try:
        from agent_service.mcp.manager import get_mcp_manager

        get_mcp_manager(settings).register_into(registry)
    except Exception:  # noqa: BLE001 - Nacos/MCP 不可用时 Agent 仍可启动
        logger.warning("mcp_registry_unavailable", exc_info=True)

    try:
        from agent_service.skills.registry import get_skill_registry
        from agent_service.tools.skill_script_tools import build_skill_script_definitions

        skill_paths = [skill.directory for skill in get_skill_registry().list()]
        for definition in build_skill_script_definitions(skill_paths):
            try:
                registry.register(definition)
            except Exception as exc:  # noqa: BLE001 - 单个坏定义不拖垮目录
                logger.warning(
                    "skill_script_register_failed name=%s type=%s",
                    definition.name,
                    type(exc).__name__,
                )
    except Exception:  # noqa: BLE001 - Skill 目录不可用时 MCP 工具仍可用
        logger.warning("skill_script_registry_unavailable", exc_info=True)

    return registry
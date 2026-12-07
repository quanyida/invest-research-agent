"""能力发现：Nacos 注册了什么，本轮就暴露什么。

注册即能力。凡是登记在 Nacos AI Registry 里的 MCP 工具与 Skill，默认对本轮可用，
这里不按问题关键词做裁剪——"注册了却调不到"比"多给模型几个选项"代价更大。
什么时候用哪个工具、参数怎么给，由工具 description 和 Skill 正文约定；运行时再由
``Budget.max_tools`` 限制调用次数，而不是提前把它们藏起来。

代价是每轮下发的工具定义变多（当前 49 个），这是有意的取舍。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CapabilitySelection:
    domain: str
    tools: list[str]
    skills: list[str]
    skill_paths: list[str]


def discover_agentscope_tools(
    question: str,
    settings: Any = None,
    *,
    registry: Any = None,
) -> list[str]:
    """本轮可用的 MCP 工具全集。

    ``question`` 只为兼容旧调用保留，不参与筛选。
    """

    if registry is None:
        from agent_service.tools.tool_registry import build_tool_registry

        registry = build_tool_registry(settings)
    return list(registry.names())


def discover_capabilities(
    question: str,
    settings: Any = None,
    *,
    registry: Any = None,
    max_tools: int | None = None,
) -> CapabilitySelection:
    """暴露全部已注册的 MCP 工具与 Skill。

    ``max_tools`` 仅为签名兼容保留，不参与裁剪；调用次数由运行时预算控制。
    """

    from agent_service.skills.registry import get_skill_registry
    from agent_service.tools.tool_registry import build_tool_registry

    if registry is None:
        registry = build_tool_registry(settings)

    skill_enabled = bool(getattr(settings, "skill_context_enabled", True))
    skill_registry = get_skill_registry() if skill_enabled else None
    skills = skill_registry.list() if skill_registry is not None else []

    return CapabilitySelection(
        domain="auto",
        tools=list(registry.names()),
        skills=[skill.name for skill in skills],
        skill_paths=[skill.directory for skill in skills],
    )

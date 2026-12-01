"""Skill 目录：只负责元数据发现与按需正文加载，不执行工具。"""
from agent_service.skills.registry import (
    SkillDefinition,
    SkillRegistry,
    build_skill_registry,
    get_skill_registry,
)

__all__ = [
    "SkillDefinition",
    "SkillRegistry",
    "build_skill_registry",
    "get_skill_registry",
]
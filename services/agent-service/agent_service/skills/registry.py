"""Skill Registry：发现 SKILL.md 元数据，按需加载正文。

Skill 只提供“何时使用、怎么使用工具”的说明，不执行任何工具；工具调用统一
经过 MCP。Skill 目录只来自 Nacos 3.3 统一资源搜索物化出的本地快照；Nacos 不可用时
沿用上一次快照，不回退仓库内置 ``skills/``。注册表只负责“选出与当前问题相关的
skill 目录”，目录文本和正文都由 AgentScope 处理：``Toolkit`` 把名称/描述/目录写进
``<agent-skills>`` 提示块，正文由内置的 ``Skill`` 查看器在模型需要时读取。
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from packages.env import ROOT

logger = logging.getLogger(__name__)

_FRONT_MATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?", re.DOTALL)
_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")

@dataclass(frozen=True)
class SkillDefinition:
    name: str
    description: str
    path: str
    version: str = "1.0"
    author: str = ""
    tags: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    enabled: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def agent_name(self) -> str:
        value = _NAME_RE.sub("_", self.name).strip("_")
        return value or "skill"

    @property
    def directory(self) -> str:
        return str(Path(self.path).parent)

    def public_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "agent_name": self.agent_name,
            "description": self.description,
            "version": self.version,
            "author": self.author,
            "tags": list(self.tags),
            "tools": list(self.tools),
            "enabled": self.enabled,
        }

    def catalog_line(self, *, max_chars: int = 160) -> str:
        desc = " ".join(str(self.description or "").split())
        if max_chars > 0 and len(desc) > max_chars:
            desc = desc[: max_chars - 1] + "…"
        version = f" v{self.version}" if self.version else ""
        return f"- {self.name}{version}：{desc}"

class SkillRegistry:
    """按目录扫描 SKILL.md；正文只在 ``load`` 时读取。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else _default_skill_root()
        self._skills: dict[str, SkillDefinition] = {}
        self.nacos_generation: tuple[float, int] | None = None
        self.reload()

    def _roots(self) -> list[Path]:
        """Skill 只从构造时指定的目录读取。

        生产默认目录是 Nacos 物化缓存；仓库里的 ``skills/`` 只作为发布源，
        不参与运行时发现，避免已下线或尚未发布的副本被误当成可用能力。
        """

        return [self.root] if self.root.is_dir() else []

    def reload(self) -> None:
        skills: dict[str, SkillDefinition] = {}
        for base in self._roots():
            for skill_md in sorted(base.glob("*/SKILL.md")):
                try:
                    definition = _read_skill(skill_md)
                except Exception as exc:  # noqa: BLE001 - 单个坏 skill 不能拖垮目录
                    logger.warning(
                        "skill_load_failed path=%s type=%s", skill_md, type(exc).__name__
                    )
                    continue
                if definition is not None:
                    skills[definition.name] = definition
        self._skills = skills

    def register(self, definition: SkillDefinition) -> SkillDefinition:
        self._skills[definition.name] = definition
        return definition

    def unregister(self, name: str) -> bool:
        return self._skills.pop(name, None) is not None

    def get(self, name: str) -> SkillDefinition | None:
        return self._skills.get(str(name or ""))

    def require(self, name: str) -> SkillDefinition:
        skill = self.get(name)
        if skill is None:
            raise KeyError(f"unknown skill: {name}")
        return skill

    def list(self, *, enabled_only: bool = True) -> list[SkillDefinition]:
        values = list(self._skills.values())
        if enabled_only:
            values = [item for item in values if item.enabled]
        return values

    def names(self, *, enabled_only: bool = True) -> list[str]:
        return [item.name for item in self.list(enabled_only=enabled_only)]

    def load(self, name: str) -> str:
        skill = self.require(name)
        return Path(skill.path).read_text(encoding="utf-8-sig")

    def catalog(self, *, max_items: int = 0, max_chars: int = 0) -> list[str]:
        rows: list[str] = []
        used = 0
        for skill in self.list():
            line = skill.catalog_line(max_chars=0)
            if max_chars > 0 and used + len(line) > max_chars:
                break
            rows.append(line)
            used += len(line)
            if max_items > 0 and len(rows) >= max_items:
                break
        return rows

    def select(
        self,
        question: str,
        *,
        tool_names: Iterable[str] = (),
        max_items: int = 3,
    ) -> list[SkillDefinition]:
        """按问题关键词和已选工具做轻量匹配；无命中时退回唯一 skill。"""
        skills = self.list()
        if not skills:
            return []
        text = str(question or "").strip().lower()
        tools = [str(item) for item in tool_names]
        scored: list[tuple[int, str, SkillDefinition]] = []
        for skill in skills:
            score = 0
            haystack = " ".join(
                [skill.name, skill.description, *skill.tags, *skill.tools]
            ).lower()
            for token in _tokens(text):
                if token in haystack:
                    score += 2
            if any(_tool_matches(tool, prefix) for prefix in skill.tools for tool in tools):
                score += 3
            scored.append((score, skill.name, skill))
        scored.sort(key=lambda item: (-item[0], item[1]))
        chosen = [item[2] for item in scored if item[0] > 0]
        if not chosen and len(skills) == 1:
            chosen = skills
        if not chosen:
            chosen = [item[2] for item in scored]
        limit = max(0, int(max_items))
        return chosen[:limit] if limit else chosen

    def public_catalog(self) -> list[dict[str, Any]]:
        return [item.public_payload() for item in self.list()]

    def __len__(self) -> int:
        return len(self._skills)

    def __contains__(self, name: str) -> bool:
        return name in self._skills

def _tool_matches(tool: str, pattern: str) -> bool:
    prefix = str(pattern or "")
    prefix = prefix[:-1] if prefix.endswith("*") else prefix
    prefix = prefix.strip()
    if not prefix:
        return False
    return (
        tool == prefix
        or tool.startswith(prefix + ".")
        or tool.startswith(prefix)
    )

def _tokens(text: str) -> list[str]:
    values = re.split(r"[\s,，。;；:：/\\|()\[\]{}<>\"'`]+", text)
    return [item for item in values if len(item) >= 2][:24]

def _read_skill(path: Path) -> SkillDefinition | None:
    raw = path.read_text(encoding="utf-8-sig")
    match = _FRONT_MATTER_RE.match(raw)
    if not match:
        return None
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        return None
    name = str(meta.get("name") or "").strip()
    description = str(meta.get("description") or "").strip()
    if not name or not description:
        return None
    metadata = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
    tags = _as_tuple(metadata.get("tags") or meta.get("tags"))
    tools = _as_tuple(metadata.get("tools") or meta.get("tools"))
    return SkillDefinition(
        name=name,
        description=description,
        path=str(path),
        version=str(metadata.get("version") or meta.get("version") or "1.0"),
        author=str(metadata.get("author") or meta.get("author") or ""),
        tags=tags,
        tools=tools,
        enabled=bool(metadata.get("enabled", True)),
        metadata=dict(metadata),
    )

def _as_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple, set)):
        return tuple(str(item) for item in value if str(item).strip())
    return ()

def _default_skill_root() -> Path:
    cache_dir = os.getenv("NACOS_CACHE_DIR", "").strip()
    base = Path(cache_dir) if cache_dir else ROOT / ".cache" / "nacos"
    return base / "skills"

def build_skill_registry(root: str | Path | None = None) -> SkillRegistry:
    return SkillRegistry(root)

def _nacos_skill_root() -> Path:
    """刷新一次 Nacos 目录并返回物化路径；失败时继续使用上一次快照。"""

    try:
        from agent_service.core.nacos_source import get_capability_source

        source = get_capability_source()
        if source.enabled:
            source.refresh()
        return source.skill_root
    except Exception as exc:  # noqa: BLE001 - 控制面故障时使用本地快照
        logger.debug("nacos_skill_root_failed type=%s", type(exc).__name__)
        return _default_skill_root()

_REGISTRY: SkillRegistry | None = None

def _maybe_reload_from_nacos(registry: SkillRegistry) -> bool:
    """Nacos 应用过新快照后让目录重新扫描。

    不能只看 ``source.refresh()`` 的返回值：worker 的后台 watch 可能已经
    应用过同一个快照，此时 refresh 返回 False，但本进程的目录还是旧的。
    因此用 ``(updated_at, skill_count)`` 判断这份内容是不是最新的。
    """

    try:
        from agent_service.core.nacos_source import get_capability_source

        source = get_capability_source()
        if not source.enabled:
            return False
        if registry.root != source.skill_root:
            registry.root = source.skill_root
            return True
        source.refresh()
        signature = (float(source.updated_at), len(source.skill_refs()))
        if registry.nacos_generation == signature:
            return False
        registry.nacos_generation = signature
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("nacos_skill_refresh_failed type=%s", type(exc).__name__)
        return False

def get_skill_registry() -> SkillRegistry:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = build_skill_registry(_nacos_skill_root())
    elif _maybe_reload_from_nacos(_REGISTRY):
        _REGISTRY.reload()
    return _REGISTRY
"""Snapshot verified skills once per run."""
from dataclasses import dataclass, field

from agent_service.core.nacos_source import get_capability_source


@dataclass
class CapabilitySelection:
    domain: str = "auto"
    operations: dict = field(default_factory=dict)
    skills: list[str] = field(default_factory=list)
    skill_paths: list[str] = field(default_factory=list)

    @property
    def tools(self):
        return list(self.operations)


def discover_capabilities(settings):
    selected = CapabilitySelection()
    if getattr(settings, "nacos_enabled", False) and getattr(settings, "skill_context_enabled", True):
        for name, (path, operations, _) in get_capability_source(settings).skills.items():
            selected.skills.append(name)
            selected.skill_paths.append(path)
            selected.operations.update(operations)
    return selected

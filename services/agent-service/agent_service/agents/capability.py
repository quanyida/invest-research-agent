"""Snapshot verified skills once per run."""
from dataclasses import dataclass, field

from agent_service.tools.loader import ToolLoader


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
    loader = ToolLoader()
    selected = CapabilitySelection(operations=loader.operations())
    if getattr(settings, "skill_context_enabled", True):
        for name, path in loader.skills():
            selected.skills.append(name)
            selected.skill_paths.append(path)
    return selected

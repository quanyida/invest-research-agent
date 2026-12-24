"""Snapshot verified skills once per run."""
from dataclasses import dataclass, field

from packages.local_skills import local_skill_paths
from packages.local_tools import local_tools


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
    for _, operations in local_tools():
        selected.operations.update(operations)
    if getattr(settings, "skill_context_enabled", True):
        for path in local_skill_paths():
            selected.skills.append(path.name)
            selected.skill_paths.append(str(path))
    return selected

"""Snapshot verified skills once per run."""
from dataclasses import dataclass, field

from packages.local_skills import local_skills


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
    if getattr(settings, "skill_context_enabled", True):
        for path, _, operations in local_skills():
            selected.skills.append(path.name)
            selected.skill_paths.append(str(path))
            selected.operations.update(operations)
    return selected

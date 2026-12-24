"""Discover instruction-only skills; AgentScope handles progressive disclosure."""
import re

from packages.env import ROOT

SKILLS = ROOT / "skills"


def local_skill_paths():
    for path in sorted(SKILLS.glob("*")):
        if (not path.is_dir() or path.is_symlink() or path.resolve().parent != SKILLS.resolve()
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", path.name)):
            continue
        md = path / "SKILL.md"
        if md.is_file() and not md.is_symlink() and md.stat().st_size <= 2 * 1024 * 1024:
            yield path

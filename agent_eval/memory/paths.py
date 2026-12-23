"""Shared locations for bundled Memory Eval datasets."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "agent_eval/cases/memory"
LONG_TERM = DATA / "long_term"
SUMMARY = DATA / "conversation_summary"


def legacy_case_path(name):
    for group in ("main", "trace"):
        path = LONG_TERM / group / name
        if path.is_file():
            return path
    return None

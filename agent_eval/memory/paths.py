"""Shared locations for bundled Memory Eval datasets."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "agent_eval/cases/memory"
LONG_TERM = DATA / "long_term"
SUMMARY = DATA / "conversation_summary"


RUBRICS = {
    "memory-process@1.0": "memory-process.json",
    "memory-process@2.0": "memory-process-v2.json",
    "memory-smoke@1.0": "memory-smoke.json",
    "memory-trace@1.0": "memory-trace.json",
}

_CASE_ALIASES = {
    "memory_eval_cases_v1.jsonl": "main/cases.jsonl",
    "memory.jsonl": "special/memory.jsonl",
    "seeded.jsonl": "special/seeded.jsonl",
    "memory_trace.jsonl": "trace/cases.jsonl",
    "trace.jsonl": "trace/cases.jsonl",
    "memory_calibration.json": "main/memory_calibration.json",
}


def legacy_case_path(relative):
    """Resolve superseded bundled paths only, not missing user-owned files."""
    if relative.parent.as_posix() in {
        ".", "cases", "memory/cases", "cases/memory/long_term/main", "cases/memory/long_term/trace"
    } and relative.name in _CASE_ALIASES:
        return LONG_TERM / _CASE_ALIASES[relative.name]
    return None


def bundled_rubric(cases):
    refs = {case.get("rubric_ref") for case in cases if case.get("domain") == "memory"}
    if not refs & RUBRICS.keys():
        return None
    if len(refs) != 1 or any(case.get("domain") != "memory" for case in cases):
        raise ValueError("multiple case rubrics: specify --rubric or run datasets separately")
    return Path(__file__).parent / "rubrics" / RUBRICS[refs.pop()]

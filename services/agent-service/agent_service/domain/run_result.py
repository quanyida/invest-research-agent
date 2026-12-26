"""Final, validated output of a single Agent runtime execution."""
from dataclasses import dataclass
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class RunResult:
    run_id: UUID
    status: str
    answer: str
    meta: dict[str, Any]
    evidences: list[dict[str, Any]]
    tool_audits: list[dict[str, Any]]
    llm_audits: list[dict[str, Any]]
    usage: dict[str, Any]
    elapsed_ms: int

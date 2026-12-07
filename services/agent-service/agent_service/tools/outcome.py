from __future__ import annotations

from dataclasses import dataclass
from typing import Any

@dataclass
class ToolOutcome:
    """执行器返回的统一结果；与任何具体数据源无关。"""

    status: str
    evidence: dict[str, Any] | None
    error_code: str | None
    latency_ms: int
    cached: bool
    query_text: str
    upstream_calls: list[dict[str, Any] | str]
    raw_text: str | None = None
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

@dataclass(frozen=True)
class SseEvent:
    """One Server-Sent Event frame, already parsed from the Agent internal stream."""

    id: int | None
    event: str
    data: dict[str, Any] = field(default_factory=dict)

def format_sse(event: str, data: dict[str, Any], event_id: int | None = None) -> str:
    """Serialize one SSE frame. Shared by the Agent gateway and the API proxy."""
    payload = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {payload}\n\n"
from __future__ import annotations

import uuid
from dataclasses import dataclass

@dataclass
class ChatRun:
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    request_id: uuid.UUID
    question: str
    history: list[dict[str, str]]
    turn: int = 1
    run_id: uuid.UUID | None = None
    worker_id: str | None = None
    attempt: int | None = None
    timeout_seconds: float | None = None
    convergence_seconds: float | None = None
    run_type: str = "chat"
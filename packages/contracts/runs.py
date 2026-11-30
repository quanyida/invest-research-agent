from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

RunCreationReason = Literal["new_turn", "regenerate", "user_retry"]


class RunCreateRequest(BaseModel):
    """API -> Agent 创建任务。``request_id`` 同时用作 Idempotency-Key。"""

    tenant_id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    request_id: uuid.UUID
    creation_reason: RunCreationReason
    question: str = Field(min_length=1, max_length=2000)
    turn: int | None = Field(default=None, ge=1)
    client_request_id: str | None = Field(default=None, max_length=128)


class RunCreateResponse(BaseModel):
    message_id: uuid.UUID
    status: str = "queued"
    idempotent: bool = False


class RunInfo(BaseModel):
    run_id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    request_id: uuid.UUID
    run_type: str
    status: str
    attempt: int = 0
    error_code: str | None = None
    error_message: str | None = None


class RunResult(BaseModel):
    run_id: uuid.UUID
    status: str
    answer: str = ""
    message_id: uuid.UUID
    request_id: uuid.UUID
    run_type: str
    usage: dict[str, Any] = Field(default_factory=dict)
    meta: dict[str, Any] = Field(default_factory=dict)
    turn: int | None = None
    artifact_id: uuid.UUID | None = None
    error: dict[str, Any] | None = None
    # False 表示 run 已终态但结果行尚未写入；API 侧不能据此完成消息。
    result_ready: bool = True
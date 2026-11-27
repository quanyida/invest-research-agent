from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

class HistoryMessage(BaseModel):
    """API -> Agent 的历史消息导出条目（只含已完成轮次）。"""

    message_id: uuid.UUID
    role: str
    content: str = ""
    status: str
    turn: int | None = None
    created_at: datetime

class HistoryPage(BaseModel):
    items: list[HistoryMessage] = Field(default_factory=list)
    next_after_message_id: uuid.UUID | None = None
    has_more: bool = False
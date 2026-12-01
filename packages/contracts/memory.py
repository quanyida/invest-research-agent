from __future__ import annotations

from pydantic import BaseModel, Field


class MemoryInvalidateRequest(BaseModel):
    """API -> Agent：请求将某个会话的记忆标记为失效。"""

    reason: str = Field(default="memory_invalidated", max_length=200)


class MemoryInvalidateResponse(BaseModel):
    """失效结果：AgentState 是否已标记，以及结构化条目失效的笔数。"""

    agent_state_invalidated: bool
    items_invalidated: int = 0
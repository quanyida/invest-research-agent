from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

class HistoryMessage(BaseModel):
    """API -> Agent 的历史消息导出条目（只含已完成轮次）。"""

    message_id: uuid.UUID
    role: str
    content: str = ""
    status: str
    turn: int | None = None
    created_at: datetime
    # 一轮请求的 id：会话块用它作为批次边界（唯一键的一部分），
    # 也是 memories.episode_id 指向的那一轮
    request_id: uuid.UUID | None = None
    user_message_id: uuid.UUID | None = None

class HistoryPage(BaseModel):
    items: list[HistoryMessage] = Field(default_factory=list)
    next_after_message_id: uuid.UUID | None = None
    has_more: bool = False

class EvidenceRecord(BaseModel):
    """Agent -> API 的证据记录；只暴露渲染历史消息所需字段。"""

    id: uuid.UUID
    message_id: uuid.UUID
    seq: int
    tool: str
    server: str
    upstream_tool: str = ""
    args: dict[str, Any] = Field(default_factory=dict)
    args_hash: str = ""
    query_text: str | None = None
    period_end: date | None = None
    data_as_of: datetime | None = None
    as_of_label: str | None = None
    fetched_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)
    facts: list[Any] = Field(default_factory=list)
    raw_excerpt: str | None = None
    truncated: bool = False
    parse_quality: float = 0.0
    channel: str = "unknown"
    source_title: str | None = None
    source_url: str | None = None
    source_publisher: str | None = None
    source_published_at: datetime | None = None

class EvidenceList(BaseModel):
    items: list[EvidenceRecord] = Field(default_factory=list)
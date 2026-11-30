from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol

from api_service.domain.message_text import failed_message_payload


class _MessageLike(Protocol):
    status: str
    content: str
    meta: Any


def apply_failed_status(
    row: _MessageLike | None,
    status: str,
    code: str,
    message: str,
) -> bool:
    """Mutate a queued/running message into a failed one; caller owns the transaction."""
    if row is None or row.status not in {"queued", "running"}:
        return False
    content, meta = failed_message_payload(code, message)
    row.content = content
    row.status = status
    # 保留 run_type 等展示元数据；公开输出会过滤历史 run_id。
    previous = row.meta if isinstance(row.meta, dict) else {}
    row.meta = {**previous, **meta}
    if hasattr(row, "updated_at"):
        row.updated_at = datetime.now(timezone.utc)
    return True
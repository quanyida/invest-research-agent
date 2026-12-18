from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

_PREVIEW_CITATION_RE = re.compile(r"[\[(（【〔]\s*E\s*\d+\s*[-–—]\s*\d+\s*[\])）】〕]")
_PREVIEW_WHITESPACE_RE = re.compile(r"\s+")

def message_preview(text: str, limit: int = 80) -> str:
    """Remove citation markers and collapse whitespace for the conversation list."""
    value = _PREVIEW_CITATION_RE.sub("", str(text or ""))
    value = _PREVIEW_WHITESPACE_RE.sub(" ", value).strip()
    return value[:limit]

def failed_message_payload(
    code: str,
    message: str,
) -> tuple[str, dict[str, Any]]:
    content = "用户已取消任务" if code == "USER_CANCELLED" else "回答未完成，请重试。"
    meta = {
        "error": {"code": code, "message": message},
        "failed_at": datetime.now(timezone.utc).isoformat(),
    }
    return content, meta
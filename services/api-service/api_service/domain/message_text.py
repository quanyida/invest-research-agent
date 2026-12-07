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
    content = (
        "结论：本次回答未完成。\n"
        "依据：服务端没有保存到可用的完整回答。\n"
        "关键数据：本轮无关键数字。\n"
        f"待确认：{message}"
    )
    meta = {
        "error": {"code": code, "message": message},
        "failed_at": datetime.now(timezone.utc).isoformat(),
    }
    return content, meta
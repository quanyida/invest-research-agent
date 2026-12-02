"""异步记忆生成的模型调用（不依赖 AgentScope Runtime）。

对话线程不再生成任何摘要；worker 通过本模块调用模型完成
L1 段 / L2 主题 / 会话总览。所有函数只依赖 ``Settings``，
与 ``AgentScopeRunner`` 解耦，替换 Agent 框架时无需改动。
"""
from __future__ import annotations

import logging
import time
from typing import Any

from agentscope.credential import OpenAICredential
from agentscope.message import SystemMsg, UserMsg
from agentscope.model import OpenAIChatModel

from agent_service.core.config import Settings, get_settings
from agent_service.memory.history_context import (
    OVERVIEW_SYSTEM_PROMPT,
    SEGMENT_SYSTEM_PROMPT,
    TOPIC_SYSTEM_PROMPT,
    segment_summary_body,
    topic_summary_body,
)

logger = logging.getLogger(__name__)

SEGMENT_MAX_TOKENS = 16000
OVERVIEW_MAX_TOKENS = 16000


def _model(
    settings: Settings,
    *,
    max_tokens: int,
    timeout: float,
) -> OpenAIChatModel:
    return OpenAIChatModel(
        credential=OpenAICredential(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
        ),
        model=settings.llm_model,
        context_size=settings.llm_context_size,
        parameters=OpenAIChatModel.Parameters(
            temperature=0.1,
            max_tokens=max_tokens,
        ),
        stream=False,
        max_retries=0,
        client_kwargs={"timeout": timeout},
    )


def _response_text(response: Any) -> str:
    parts: list[str] = []
    for block in getattr(response, "content", None) or []:
        value = getattr(block, "text", None)
        if not isinstance(value, str) or not value:
            continue
        kind = getattr(block, "type", None)
        if kind is not None and kind != "text":
            continue
        parts.append(value)
    return "".join(parts).strip()


def _audit(
    settings: Settings,
    purpose: str,
    max_tokens: int,
    started: float,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "kind": "llm",
        "purpose": purpose,
        "model": settings.llm_model,
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "finish_reason": "",
        "latency_ms": int((time.monotonic() - started) * 1000),
        "status": "ok",
        "calls": 0,
        **extra,
    }


async def _call(
    settings: Settings,
    *,
    system_prompt: str,
    user_content: str,
    max_tokens: int,
    timeout: float,
    audit: dict[str, Any],
) -> str:
    model = _model(settings, max_tokens=max_tokens, timeout=timeout)
    audit["calls"] = 1
    try:
        response = await model(
            [
                SystemMsg(name="system", content=system_prompt),
                UserMsg(name="user", content=user_content),
            ]
        )
    except Exception:
        logger.exception("memory generation failed: %s", audit.get("purpose"))
        audit["status"] = "error"
        return ""
    usage = getattr(response, "usage", None)
    audit["prompt_tokens"] = int(getattr(usage, "input_tokens", 0) or 0)
    audit["completion_tokens"] = int(getattr(usage, "output_tokens", 0) or 0)
    audit["finish_reason"] = str(getattr(response, "finished_reason", "") or "")
    text = _response_text(response)
    if not text:
        audit["status"] = "empty"
    return text


async def generate_segment(
    settings: Settings,
    *,
    body: str,
    start_turn: int,
    end_turn: int,
) -> tuple[str, dict[str, Any]]:
    """生成一份 L1 阶段摘要正文（不含范围头，由调用方包裹）。"""
    started = time.monotonic()
    audit = _audit(
        settings,
        "memory_segment_summary",
        SEGMENT_MAX_TOKENS,
        started,
        segment_start_turn=int(start_turn),
        segment_end_turn=int(end_turn),
    )
    if not body.strip():
        audit["status"] = "empty"
        return "", audit
    text = await _call(
        settings,
        system_prompt=SEGMENT_SYSTEM_PROMPT,
        user_content=body,
        max_tokens=SEGMENT_MAX_TOKENS,
        timeout=max(
            5.0, float(getattr(settings, "memory_segment_timeout_seconds", 90.0))
        ),
        audit=audit,
    )
    audit["latency_ms"] = int((time.monotonic() - started) * 1000)
    if not text:
        return "", audit
    max_chars = max(
        1000, int(getattr(settings, "memory_segment_max_chars", 6000))
    )
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text.strip(), audit


async def generate_topic(
    settings: Settings,
    *,
    segments: list[dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    started = time.monotonic()
    max_chars = max(1000, int(getattr(settings, "memory_topic_max_chars", 8000)))
    max_tokens = min(SEGMENT_MAX_TOKENS, max(1024, max_chars))
    audit = _audit(
        settings,
        "memory_topic_summary",
        max_tokens,
        started,
        segment_indexes=[int(item.get("segment_index") or 0) for item in segments],
    )
    blocks: list[str] = []
    for segment in segments:
        body = segment_summary_body(str(segment.get("summary") or ""))
        if not body:
            continue
        blocks.append(
            f"【阶段{int(segment.get('segment_index') or 0)}"
            f"（第{int(segment.get('start_turn') or 0)}-"
            f"{int(segment.get('end_turn') or 0)}轮）】\n{body}"
        )
    if not blocks:
        audit["status"] = "empty"
        return "", audit
    text = await _call(
        settings,
        system_prompt=TOPIC_SYSTEM_PROMPT,
        user_content="\n\n".join(blocks),
        max_tokens=max_tokens,
        timeout=max(
            5.0, float(getattr(settings, "memory_topic_timeout_seconds", 90.0))
        ),
        audit=audit,
    )
    audit["latency_ms"] = int((time.monotonic() - started) * 1000)
    if not text:
        return "", audit
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text.strip(), audit


async def generate_overview(
    settings: Settings,
    *,
    old_body: str,
    segments: list[dict[str, Any]],
    topics: list[dict[str, Any]] | None = None,
) -> tuple[str, dict[str, Any]]:
    started = time.monotonic()
    audit = _audit(settings, "memory_overview", OVERVIEW_MAX_TOKENS, started)
    blocks: list[str] = []
    if old_body.strip():
        blocks.append("【已有会话总览】\n" + old_body.strip())
    topic_rows = [
        topic_summary_body(str(item.get("summary") or ""))
        for item in topics or []
    ]
    topic_body = "\n\n".join(row for row in topic_rows if row)
    if topic_body:
        blocks.append("【新增主题摘要】\n" + topic_body)
    segment_body = "\n\n".join(
        segment_summary_body(str(item.get("summary") or ""))
        for item in segments
        if item.get("summary")
    )
    if segment_body:
        blocks.append("【新增阶段摘要】\n" + segment_body)
    if not blocks:
        audit["status"] = "empty"
        return "", audit
    text = await _call(
        settings,
        system_prompt=OVERVIEW_SYSTEM_PROMPT,
        user_content="\n\n".join(blocks),
        max_tokens=OVERVIEW_MAX_TOKENS,
        timeout=max(
            5.0, float(getattr(settings, "memory_overview_timeout_seconds", 90.0))
        ),
        audit=audit,
    )
    audit["latency_ms"] = int((time.monotonic() - started) * 1000)
    if not text:
        return "", audit
    max_chars = max(500, int(getattr(settings, "memory_overview_max_chars", 2000)))
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text.strip(), audit


def settings_or_default(settings: Settings | None) -> Settings:
    return settings or get_settings()

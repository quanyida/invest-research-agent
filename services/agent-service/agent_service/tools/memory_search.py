"""``memory_search`` 工具：按需召回会话记忆（统一检索引擎）。

与自动上下文注入共用 :mod:`agent_service.memory.retrieval`：
同一套关键词/实体解析、候选召回、评分、L2→L1 扩展与去重，避免
「工具查得到、注入查不到」两套行为。

设计取舍：
* 只读；
* 单轮最多 3 次，单次最多 3 条、每条 1200 字，防止检索变成上下文黑洞；
* 默认 ``all`` 覆盖总览/结构化条目/主题/阶段四类本地来源；``history``
  会跨服务拉原始对话，只在显式指定时启用。
"""
from __future__ import annotations

import logging
from typing import Any

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolBase, ToolChunk

from agent_service.core.config import get_settings
from agent_service.infrastructure.database.session import agent_tenant_scope
from agent_service.memory.history_context import (
    segment_summary_body,
    topic_summary_body,
)
from agent_service.memory.retrieval import (
    AUTO_SOURCE_TYPES,
    SOURCE_HISTORY,
    SOURCE_ITEM,
    SOURCE_OVERVIEW,
    SOURCE_SEGMENT,
    SOURCE_TOPIC,
    RetrievalResult,
    retrieve_memories,
)

logger = logging.getLogger(__name__)

MAX_CALLS_PER_TURN = 3
MAX_ROWS = 3
MAX_CHARS_PER_ROW = 1200
HISTORY_MAX_TURNS = 60

_SCOPE_ALIASES: dict[str, tuple[str, ...]] = {
    "all": AUTO_SOURCE_TYPES,
    "structured_items": (SOURCE_ITEM,),
    "items": (SOURCE_ITEM,),
    "segments": (SOURCE_SEGMENT,),
    "topics": (SOURCE_TOPIC,),
    "both": (SOURCE_SEGMENT, SOURCE_TOPIC),
    "overview": (SOURCE_OVERVIEW,),
    "history": (SOURCE_HISTORY,),
}


def _resolve_scope(scope: str) -> tuple[str, ...]:
    text = (scope or "all").strip().lower()
    if text in _SCOPE_ALIASES:
        return _SCOPE_ALIASES[text]
    resolved: list[str] = []
    for part in text.replace(";", ",").split(","):
        for source in _SCOPE_ALIASES.get(part.strip(), ()):
            if source not in resolved:
                resolved.append(source)
    return tuple(resolved) or AUTO_SOURCE_TYPES


class MemorySearchTool(ToolBase):
    name = "memory_search"
    description = (
        "检索本次会话更早阶段的记忆：会话总览、结构化结论、主题摘要、阶段摘要。"
        "当问题涉及早期结论的依据、当时的口径/数字/推理过程，或需要跨阶段汇总时，"
        "调用本工具按关键词召回。scope=history 可回查原始对话轮次（较慢）。"
        "无命中时表示没有可用的历史记录，不要据此编造。"
    )
    input_schema = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "检索关键词，例如标的名、指标名、结论关键词",
            },
            "scope": {
                "type": "string",
                "enum": [
                    "all",
                    "structured_items",
                    "segments",
                    "topics",
                    "both",
                    "overview",
                    "history",
                ],
                "description": (
                    "检索范围：all=总览+条目+主题+阶段（默认）；"
                    "structured_items=结构化条目；topics=主题摘要；"
                    "segments=阶段摘要；both=主题+阶段；"
                    "overview=会话总览；history=原始对话（较慢）"
                ),
            },
            "limit": {
                "type": "integer",
                "description": "返回条数上限，1-3，默认 3",
            },
        },
        "required": ["query"],
    }
    is_read_only = True
    is_concurrency_safe = False

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self._calls = 0

    async def check_permissions(self, tool_input: dict, context: Any) -> Any:
        from agentscope.permission import PermissionBehavior, PermissionDecision

        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="read-only conversation memory search",
        )

    async def call(self, **kwargs: Any) -> ToolChunk:
        if self._calls >= MAX_CALLS_PER_TURN:
            return ToolChunk(
                content=[
                    TextBlock(
                        text=(
                            f"本轮记忆检索已达上限（{MAX_CALLS_PER_TURN} 次）。"
                            "请基于已有信息作答；仍不确定时明确说明“未取到”。"
                        )
                    )
                ],
                state=ToolResultState.ERROR,
            )
        self._calls += 1

        query = str(kwargs.get("query") or "").strip()
        scope = str(kwargs.get("scope") or "all").strip().lower()
        try:
            limit = max(1, min(MAX_ROWS, int(kwargs.get("limit") or MAX_ROWS)))
        except (TypeError, ValueError):
            limit = MAX_ROWS
        if not query:
            return ToolChunk(
                content=[TextBlock(text="query 不能为空。")],
                state=ToolResultState.ERROR,
            )

        run = self.ctx.run
        source_types = _resolve_scope(scope)
        settings = get_settings()
        latest_turn = int(getattr(self.ctx, "turn", 0) or 0)

        def history_loader() -> list[dict[str, Any]]:
            from agent_service.clients.history_client import load_history_turns

            result = load_history_turns(
                run.tenant_id,
                run.user_id,
                run.conversation_id,
                run.request_id,
                max_turns=HISTORY_MAX_TURNS,
                settings=settings,
            )
            return list(getattr(result, "turns", result) or [])

        result = RetrievalResult(memories=[], retrieval_stats={"status": "skipped"})
        try:
            with agent_tenant_scope(run.tenant_id, run.user_id) as db:
                result = retrieve_memories(
                    db,
                    conversation_id=run.conversation_id,
                    query=query,
                    tenant_id=run.tenant_id,
                    user_id=run.user_id,
                    source_types=source_types,
                    top_k=limit,
                    mode="deep",
                    latest_turn=latest_turn,
                    history_loader=(
                        history_loader if SOURCE_HISTORY in source_types else None
                    ),
                )
        except Exception:
            logger.exception("memory_search failed for %s", run.conversation_id)
            return ToolChunk(
                content=[TextBlock(text="记忆检索失败，请基于已有信息作答。")],
                state=ToolResultState.ERROR,
            )

        logger.info(
            "memory_search retrieval conversation=%s stats=%s",
            run.conversation_id,
            result.retrieval_stats,
        )
        memories = list(result.memories or [])
        if not memories:
            return ToolChunk(
                content=[
                    TextBlock(
                        text=(
                            f"未找到与「{query}」相关的历史摘要。"
                            "可视为该会话没有相关记录，不要据此编造。"
                        )
                    )
                ]
            )

        blocks = [_render(memory) for memory in memories[:limit]]
        return ToolChunk(
            content=[
                TextBlock(
                    text=(
                        f"命中 {len(blocks)} 条历史记忆（query={query}，"
                        f"scope={scope}）：\n\n" + "\n\n".join(blocks)
                    )
                )
            ]
        )


def _render(memory: Any) -> str:
    meta = dict(getattr(memory, "metadata", {}) or {})
    body = str(getattr(memory, "content", "") or "")
    source_type = str(getattr(memory, "source_type", ""))
    if source_type == SOURCE_SEGMENT:
        header = (
            f"### 阶段{int(meta.get('segment_index') or 0)}"
            f"（第{int(meta.get('start_turn') or 0)}-"
            f"{int(meta.get('end_turn') or 0)}轮）"
        )
        body = segment_summary_body(body)
    elif source_type == SOURCE_TOPIC:
        header = (
            f"### 主题{int(meta.get('topic_index') or 0)}"
            f"（第{int(meta.get('start_turn') or 0)}-"
            f"{int(meta.get('end_turn') or 0)}轮）"
        )
        body = topic_summary_body(body)
    elif source_type == SOURCE_ITEM:
        header = (
            f"### 结构化记忆·{meta.get('kind') or 'fact'}"
            f"（第{int(meta.get('source_turn') or 0)}轮）"
        )
    elif source_type == SOURCE_OVERVIEW:
        header = "### 会话总览"
    elif source_type == SOURCE_HISTORY:
        header = f"### 原始对话（第{int(meta.get('turn') or 0)}轮）"
    else:
        header = f"### {source_type}"
    text = body.strip()
    if len(text) > MAX_CHARS_PER_ROW:
        text = text[:MAX_CHARS_PER_ROW].rstrip() + "…"
    return f"{header}\n{text}"

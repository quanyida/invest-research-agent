"""``memory_search`` 工具：压缩后按需召回 L1 阶段摘要与 L2 主题摘要。

system 记忆段在压缩后被抑制，细节只能靠本工具取回。设计取舍：
* 只读、只在 ``state.summary`` 非空的轮次注入（避免模型绕过常驻记忆查库）；
* 单轮最多 3 次，单次最多 3 条、每条 1200 字，防止检索变成新的上下文黑洞；
* 中文用 ``ilike`` 为主、``tsvector`` 兜底：``simple`` 分词对中文几乎无效，
  关键词包含匹配反而更准。
"""
from __future__ import annotations

import logging
from typing import Any

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolBase, ToolChunk

from agent_service.infrastructure.database.session import agent_tenant_scope
from agent_service.memory.history_context import (
    segment_summary_body,
    topic_summary_body,
)

logger = logging.getLogger(__name__)

MAX_CALLS_PER_TURN = 3
MAX_ROWS = 3
MAX_CHARS_PER_ROW = 1200


class MemorySearchTool(ToolBase):
    name = "memory_search"
    description = (
        "检索本次会话更早阶段的历史摘要。当前上下文只保留了会话总览与结构化结论，"
        "如果问题涉及早期结论的依据、当时的口径/数字/推理过程，调用本工具按关键词"
        "召回相关阶段摘要。无命中时表示没有可用的历史记录，不要据此编造。"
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
                "enum": ["segments", "topics", "both"],
                "description": "检索范围：阶段摘要 / 主题摘要 / 两者（默认）",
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
        scope = str(kwargs.get("scope") or "both").strip().lower()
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
        rows: list[tuple[str, dict[str, Any]]] = []
        try:
            with agent_tenant_scope(run.tenant_id, run.user_id) as db:
                if scope in {"segments", "both"}:
                    rows.extend(
                        ("segment", item)
                        for item in _search_segments(
                            db, run.conversation_id, query, limit
                        )
                    )
                if scope in {"topics", "both"}:
                    rows.extend(
                        ("topic", item)
                        for item in _search_topics(
                            db, run.conversation_id, query, max(1, limit - len(rows))
                        )
                    )
        except Exception:
            logger.exception("memory_search failed for %s", run.conversation_id)
            return ToolChunk(
                content=[TextBlock(text="记忆检索失败，请基于已有信息作答。")],
                state=ToolResultState.ERROR,
            )

        if not rows:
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

        blocks: list[str] = []
        for kind, item in rows[:limit]:
            if kind == "segment":
                header = (
                    f"### 阶段{int(item.get('segment_index') or 0)}"
                    f"（第{int(item.get('start_turn') or 0)}-"
                    f"{int(item.get('end_turn') or 0)}轮）"
                )
                body = segment_summary_body(str(item.get("summary") or ""))
            else:
                header = (
                    f"### 主题{int(item.get('topic_index') or 0)}"
                    f"（第{int(item.get('start_turn') or 0)}-"
                    f"{int(item.get('end_turn') or 0)}轮）"
                )
                body = topic_summary_body(str(item.get("summary") or ""))
            if len(body) > MAX_CHARS_PER_ROW:
                body = body[:MAX_CHARS_PER_ROW].rstrip() + "…"
            blocks.append(f"{header}\n{body}")

        return ToolChunk(
            content=[
                TextBlock(
                    text=(
                        f"命中 {len(rows)} 条历史摘要（query={query}）：\n\n"
                        + "\n\n".join(blocks)
                    )
                )
            ]
        )


def _search_segments(db: Any, conversation_id: Any, query: str, limit: int) -> list[dict]:
    sql = (
        "select segment_index, start_turn, end_turn, summary"
        "  from conversation_summary_segments"
        " where conversation_id = :cid and status = 'ACTIVE'"
        "   and (summary ilike :like"
        "        or to_tsvector('simple', summary) @@ plainto_tsquery('simple', :q))"
        " order by end_turn desc, segment_index desc"
        " limit :limit"
    )
    return [
        dict(row)
        for row in db.execute(
            _text(sql),
            {"cid": str(conversation_id), "like": f"%{query}%", "q": query, "limit": limit},
        ).mappings().all()
    ]


def _search_topics(db: Any, conversation_id: Any, query: str, limit: int) -> list[dict]:
    sql = (
        "select topic_index, start_turn, end_turn, summary"
        "  from conversation_topic_summaries"
        " where conversation_id = :cid and status = 'ACTIVE'"
        "   and needs_rebuild = false"
        "   and (summary ilike :like"
        "        or to_tsvector('simple', summary) @@ plainto_tsquery('simple', :q))"
        " order by end_turn desc, topic_index desc"
        " limit :limit"
    )
    return [
        dict(row)
        for row in db.execute(
            _text(sql),
            {"cid": str(conversation_id), "like": f"%{query}%", "q": query, "limit": limit},
        ).mappings().all()
    ]


def _text(sql: str) -> Any:
    from sqlalchemy import text

    return text(sql)

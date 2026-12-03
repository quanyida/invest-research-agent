"""Memory Context Builder：按当前问题与 Token 预算组装注入上下文。

三层摘要 + 结构化记忆的持久化数量不等于每轮注入数量。本模块只做纯函数
组装：调用方负责从 Agent DB 读取候选（有界分页），并可选提供历史召回
回调。不得在这里全量扫描 L1 摘要。

Token 预算使用无 tokenizer 依赖的近似估计：CJK 字符约 1 token，ASCII
约 4 字符 1 token。预算本身以 token 计，不使用固定字符数代替。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace as dataclass_replace
from typing import Any, Callable, Iterable

from agent_service.memory.context_formatter import format_memory_context
from agent_service.memory.memory_items import (
    MAX_INJECT_ITEM_CHARS,
    MEMORY_ITEM_KINDS,
    clip_injected_text,
    injected_dedupe_key,
    KIND_CONCLUSION,
    KIND_DECISION,
    KIND_FACT,
    KIND_HYPOTHESIS,
    KIND_OPEN_QUESTION,
    KIND_SCOPE,
    render_memory_block,
)

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_MARKUP_RE = re.compile(r"[#>*`\-\s]+")

# XML 标签与缩进带来的固定 token 开销（估算用，宁可略高）。
_MEMORY_TAG_OVERHEAD_TOKENS = 14

# <business_memory_context> 外壳（description + 外层标签）的固定成本：
# 它每轮都要输出，必须先占住总预算，否则记忆部分会把总预算撑破。
_CONTEXT_SHELL_TOKENS = 150

@dataclass(frozen=True)
class MemoryBudget:
    """按类别配置的 Token 预算。"""

    max_total_tokens: int = 3000
    overview_tokens: int = 600
    items_tokens: int = 900
    topics_tokens: int = 700
    segments_tokens: int = 500
    recent_tokens: int = 1200
    max_topics: int = 2
    max_segments: int = 2
    max_items: int = 20

@dataclass
class BuiltMemoryContext:
    block: str
    stats: dict[str, Any] = field(default_factory=dict)

def estimate_tokens(text: Any) -> int:
    """Estimate LLM tokens without a tokenizer dependency.

    CJK characters are counted as one token each; remaining characters are
    approximated at four characters per token. This is intentionally
    conservative for mixed Chinese/English research text.
    """
    value = str(text or "")
    if not value:
        return 0
    cjk = len(_CJK_RE.findall(value))
    other = max(0, len(value) - cjk)
    return int(cjk + math.ceil(other / 4))

def _clip_to_tokens(text: str, max_tokens: int) -> tuple[str, bool]:
    value = str(text or "").strip()
    if max_tokens <= 0:
        return "", bool(value)
    if estimate_tokens(value) <= max_tokens:
        return value, False
    # Binary search the largest prefix that fits the token budget.
    low, high = 0, len(value)
    while low < high:
        mid = (low + high + 1) // 2
        if estimate_tokens(value[:mid]) <= max_tokens:
            low = mid
        else:
            high = mid - 1
    clipped = value[:low].rstrip()
    if clipped and clipped != value:
        clipped += "…"
    return clipped, True

def _keywords(text: Any) -> set[str]:
    value = _MARKUP_RE.sub(" ", str(text or ""))
    tokens: set[str] = set()
    for word in _WORD_RE.findall(value.lower()):
        tokens.add(word)
    cjk_chars = _CJK_RE.findall(value)
    for index in range(len(cjk_chars) - 1):
        tokens.add(cjk_chars[index] + cjk_chars[index + 1])
    for char in cjk_chars:
        tokens.add(char)
    return tokens

def relevance_score(question: Any, text: Any) -> float:
    """Keyword/character-bigram overlap, normalized by question size."""
    query = _keywords(question)
    if not query:
        return 0.0
    document = _keywords(text)
    if not document:
        return 0.0
    overlap = len(query & document)
    return round(overlap / max(1, len(query)), 4)

def select_topics(
    topics: Iterable[dict[str, Any]],
    question: str,
    *,
    max_topics: int,
    preserve_order: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select relevant topics; always keep the latest valid topic as fallback.

    ``preserve_order=True`` 表示候选已由统一检索引擎排好序：这里只做截断，
    不再用本地关键词打分覆盖检索结果。
    """
    rows = [dict(item) for item in topics or []]
    if not rows:
        return [], []
    if preserve_order:
        limit = max(0, int(max_topics))
        selected = rows[:limit]
        dropped = rows[limit:]
        return selected, dropped
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for row in rows:
        score = relevance_score(question, row.get("summary", ""))
        scored.append((score, int(row.get("topic_index") or 0), row))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected: list[dict[str, Any]] = []
    limit = max(0, int(max_topics))
    for score, _index, row in scored:
        if len(selected) >= limit:
            break
        if score <= 0:
            continue
        selected.append({**row, "relevance": score})
    if not selected and limit > 0:
        latest = max(rows, key=lambda item: int(item.get("topic_index") or 0))
        selected.append({**latest, "relevance": 0.0})
    selected_indexes = {int(item.get("topic_index") or 0) for item in selected}
    dropped = [
        {**row, "relevance": score}
        for score, _index, row in scored
        if int(row.get("topic_index") or 0) not in selected_indexes
    ]
    return selected, dropped

def select_segments(
    segments: Iterable[dict[str, Any]],
    question: str,
    *,
    max_segments: int,
    preserve_order: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = [dict(item) for item in segments or []]
    if not rows:
        return [], []
    if preserve_order:
        limit = max(0, int(max_segments))
        return rows[:limit], rows[limit:]
    scored = [
        (
            relevance_score(question, row.get("summary", "")),
            int(row.get("segment_index") or 0),
            row,
        )
        for row in rows
    ]
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected: list[dict[str, Any]] = []
    for score, _index, row in scored:
        if len(selected) >= max(0, int(max_segments)):
            break
        if score <= 0:
            continue
        selected.append({**row, "relevance": score})
    selected_indexes = {int(item.get("segment_index") or 0) for item in selected}
    dropped = [
        {**row, "relevance": score}
        for score, _index, row in scored
        if int(row.get("segment_index") or 0) not in selected_indexes
    ]
    return selected, dropped

def _select_items(
    items: list[dict[str, Any]],
    *,
    max_items: int,
    token_budget: int,
    include_summary_derived: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按预算挑选可注入的结构化条目，返回"选中行"而不是成品文本。

    与 ``render_memory_block`` 的区别：这里为 XML 逐条渲染服务，保留每条
    的元数据；筛选规则（ACTIVE / kind 白名单 / 去重 / 摘要派生过滤）保持一致。
    """
    stats: dict[str, Any] = {
        "injected_count": 0,
        "truncated": False,
        "dropped": [],
        "active_count": 0,
        "skipped_summary_derived": 0,
    }
    if token_budget <= 0 or max_items <= 0:
        stats["truncated"] = bool(items)
        stats["dropped"] = list(items or [])
        return [], stats

    used_tokens = 0
    seen: set[str] = set()
    selected: list[dict[str, Any]] = []
    for item in items or []:
        status = str(item.get("status") or "ACTIVE").upper()
        if status != "ACTIVE":
            stats["dropped"].append(item)
            continue
        stats["active_count"] += 1
        if not include_summary_derived and item.get("source_summary_version") is not None:
            stats["skipped_summary_derived"] += 1
            stats["dropped"].append(item)
            continue
        kind = str(item.get("kind") or "")
        if kind not in MEMORY_ITEM_KINDS:
            continue
        content = clip_injected_text(str(item.get("content") or ""), MAX_INJECT_ITEM_CHARS)
        if not content:
            continue
        key = injected_dedupe_key({**item, "kind": kind, "content": content})
        if key in seen:
            stats["dropped"].append(item)
            continue
        seen.add(key)
        if len(selected) >= max_items:
            stats["truncated"] = True
            stats["dropped"].append(item)
            continue
        # 预算按 token 计，并预留每条 <memory ...> 的标签成本，
        # 避免 CJK 文本用"字符≈token/2"近似时整体超出总预算。
        remaining = token_budget - used_tokens - _MEMORY_TAG_OVERHEAD_TOKENS
        if remaining <= 8:
            stats["truncated"] = True
            stats["dropped"].append(item)
            continue
        content, clipped = _clip_to_tokens(content, remaining)
        if clipped:
            stats["truncated"] = True
        if not content:
            stats["dropped"].append(item)
            continue
        used_tokens += estimate_tokens(content) + _MEMORY_TAG_OVERHEAD_TOKENS
        selected.append({**item, "kind": kind, "content": content, "status": "ACTIVE"})
    stats["injected_count"] = len(selected)
    return selected, stats


def _render_items(
    items: list[dict[str, Any]],
    *,
    max_items: int,
    token_budget: int,
    include_summary_derived: bool,
) -> tuple[str, dict[str, Any]]:
    """Render structured items within a token budget."""
    if token_budget <= 0 or max_items <= 0:
        return "", {
            "injected_count": 0,
            "truncated": bool(items),
            "dropped": list(items),
        }
    # render_memory_block budgets by chars; start from a token-derived char
    # bound and tighten if the estimate still exceeds the token budget.
    char_budget = max(1, token_budget * 2)
    block, stats = render_memory_block(
        items,
        max_items=max_items,
        max_chars=char_budget,
        include_summary_derived=include_summary_derived,
    )
    for _ in range(3):
        if estimate_tokens(block) <= token_budget:
            break
        ratio = token_budget / max(1, estimate_tokens(block))
        next_chars = max(1, int(char_budget * ratio))
        if next_chars >= char_budget:
            break
        char_budget = next_chars
        block, stats = render_memory_block(
            items,
            max_items=max_items,
            max_chars=char_budget,
            include_summary_derived=include_summary_derived,
        )
    # The renderer deduplicates by key, so an input key maps to at most one
    # injected row. Consume keys in order to attribute duplicates as dropped.
    remaining: dict[str, int] = {}
    for key in stats.get("injected_keys") or []:
        remaining[key] = remaining.get(key, 0) + 1
    dropped: list[dict[str, Any]] = []
    for item in items:
        key = injected_dedupe_key(item)
        if not key or remaining.get(key, 0) <= 0:
            dropped.append(item)
            continue
        remaining[key] -= 1
    return block, {**stats, "dropped": dropped}

def _render_topic(topic: dict[str, Any]) -> str:
    start_seg = int(topic.get("start_segment") or 0)
    end_seg = int(topic.get("end_segment") or 0)
    start_turn = int(topic.get("start_turn") or 0)
    end_turn = int(topic.get("end_turn") or 0)
    header = f"### 阶段{start_seg}-{end_seg}（第{start_turn}-{end_turn}轮）"
    return header + "\n" + str(topic.get("summary") or "").strip()

def _render_segment(segment: dict[str, Any]) -> str:
    index = int(segment.get("segment_index") or 0)
    start_turn = int(segment.get("start_turn") or 0)
    end_turn = int(segment.get("end_turn") or 0)
    header = f"### 阶段{index}（第{start_turn}-{end_turn}轮）"
    return header + "\n" + str(segment.get("summary") or "").strip()

def _item_brief(item: dict[str, Any]) -> dict[str, Any]:
    content = str(item.get("content") or "")
    return {
        "kind": str(item.get("kind") or ""),
        "content": content[:120],
        "source_turn": item.get("source_turn"),
    }

def build_memory_context(
    *,
    question: str,
    overview: str,
    items: Iterable[dict[str, Any]] = (),
    topics: Iterable[dict[str, Any]] = (),
    segments: Iterable[dict[str, Any]] = (),
    recent_text: str = "",
    budget: MemoryBudget | None = None,
    include_summary_derived: bool = True,
    segment_loader: Callable[[list[dict[str, Any]]], Iterable[dict[str, Any]]] | None = None,
    history_recall: Callable[[dict[str, Any]], str] | None = None,
    covered_through: int = 0,
    overview_covered_turn: int = 0,
    pre_ranked: bool = False,
) -> BuiltMemoryContext:
    """Assemble the memory block under per-category and total token budgets.

    ``segment_loader`` is called only for selected topics and must return a
    bounded set of L1 rows (for example, only the segment indexes covered by
    those topics). ``history_recall`` is invoked only when key structured
    memory cannot fit; failures are recorded, never raised.

    ``covered_through`` is the last turn already carried by the framework's
    ``AgentState.summary`` (the compaction snapshot). It never suppresses the
    block: L1/L2 rows that the snapshot already narrates are skipped so the
    same history is not injected twice, while everything newer — and every
    ACTIVE structured item — is still injected. ``overview_covered_turn`` is the
    coverage of the overview row; when the snapshot is at least as new, the
    overview section is skipped for the same reason.
    """
    limits = budget or MemoryBudget()
    covered_through = max(0, int(covered_through or 0))
    overview_covered_turn = max(0, int(overview_covered_turn or 0))
    stats: dict[str, Any] = {
        "status": "ok",
        "budget": {
            "max_total_tokens": limits.max_total_tokens,
            "overview_tokens": limits.overview_tokens,
            "items_tokens": limits.items_tokens,
            "topics_tokens": limits.topics_tokens,
            "segments_tokens": limits.segments_tokens,
            "recent_tokens": limits.recent_tokens,
        },
        "estimated_tokens": 0,
        "overview_tokens": 0,
        "items_tokens": 0,
        "topics_tokens": 0,
        "segments_tokens": 0,
        "recent_tokens": 0,
        "injected_topics": [],
        "injected_segments": [],
        "injected_items": 0,
        "truncated_by_budget": False,
        "dropped_items": [],
        "dropped_topics": [],
        "dropped_segments": [],
        "needs_history_recall": False,
        "history_recall_status": "skipped",
        "recent_turns_in_context": 0,
    }
    remaining = max(0, int(limits.max_total_tokens) - _CONTEXT_SHELL_TOKENS)
    overview_text = ""
    chosen_items: list[dict[str, Any]] = []
    chosen_topics: list[dict[str, Any]] = []
    chosen_segments: list[dict[str, Any]] = []
    recall_text = ""

    overview_body = str(overview or "").strip()
    overview_skipped = ""
    if overview_body and covered_through > 0 and overview_covered_turn <= covered_through:
        # 压缩快照已经把这份总览写进 state.summary：同一段历史不进 system 两次。
        overview_skipped = "covered_by_summary"
        overview_body = ""
    if overview_body and remaining > 0:
        text, clipped = _clip_to_tokens(
            overview_body, min(int(limits.overview_tokens), remaining)
        )
        if text:
            overview_text = text
            used = estimate_tokens(text)
            stats["overview_tokens"] = used
            stats["overview_block"] = text
            remaining -= used
            if clipped:
                stats["truncated_by_budget"] = True
                stats["overview_clipped"] = True
    stats["overview_skipped"] = overview_skipped
    stats["overview_covered_turn"] = overview_covered_turn
    stats["covered_through"] = covered_through

    item_rows = [dict(item) for item in items or []]
    if item_rows and remaining > 0:
        item_limit = min(int(limits.items_tokens), remaining)
        selected_items, item_stats = _select_items(
            item_rows,
            max_items=int(limits.max_items),
            token_budget=item_limit,
            include_summary_derived=include_summary_derived,
        )
        if selected_items:
            used = sum(
                estimate_tokens(str(row.get("content") or ""))
                + _MEMORY_TAG_OVERHEAD_TOKENS
                for row in selected_items
            )
            stats["items_tokens"] = used
            stats["injected_items"] = len(selected_items)
            remaining -= used
            chosen_items.extend(selected_items)
        dropped = list(item_stats.get("dropped") or [])
        stats["dropped_items"] = [_item_brief(item) for item in dropped]
        if dropped and any(
            str(item.get("kind") or "") in {
                KIND_SCOPE, KIND_FACT, KIND_HYPOTHESIS, KIND_CONCLUSION, KIND_DECISION,
                KIND_OPEN_QUESTION,
            }
            for item in dropped
        ):
            stats["needs_history_recall"] = True
        if item_stats.get("truncated"):
            stats["truncated_by_budget"] = True
            stats["items_truncated"] = True

    # Recent raw dialogue already lives in AgentState.context and is sent to
    # the model verbatim. Account for it so summaries do not crowd it out.
    recent_tokens = estimate_tokens(recent_text)
    if recent_text:
        reserved = min(int(limits.recent_tokens), remaining)
        stats["recent_tokens"] = min(recent_tokens, reserved)
        stats["recent_turns_in_context"] = int(
            str(recent_text).count("\n【第") or 0
        )
        remaining -= reserved if recent_tokens >= reserved else recent_tokens
        if recent_tokens > reserved:
            stats["truncated_by_budget"] = True
            stats["recent_clipped"] = True

    selected_topics, dropped_topics = select_topics(
        topics,
        question,
        max_topics=int(limits.max_topics),
        preserve_order=pre_ranked,
    )
    topic_budget = min(int(limits.topics_tokens), remaining)
    topic_used = 0
    selected_topic_rows: list[dict[str, Any]] = []
    skipped_covered_topics = 0
    for topic in selected_topics:
        if covered_through > 0 and int(topic.get("end_turn") or 0) <= covered_through:
            # 该主题已被压缩快照叙述过；注入只会和 summary 重复。
            skipped_covered_topics += 1
            stats["covered_topics_skipped"] = skipped_covered_topics
            continue
        body = str(topic.get("summary") or "").strip()
        cost = estimate_tokens(body) + _MEMORY_TAG_OVERHEAD_TOKENS
        if topic_used + cost > topic_budget:
            dropped_topics.append({**topic, "relevance": topic.get("relevance", 0)})
            continue
        topic_used += cost
        selected_topic_rows.append(topic)
        chosen_topics.append({**topic, "summary": body, "status": "active"})
        stats["injected_topics"].append(
            {
                "topic_index": topic.get("topic_index"),
                "start_turn": topic.get("start_turn"),
                "end_turn": topic.get("end_turn"),
                "relevance": topic.get("relevance"),
            }
        )
    if chosen_topics:
        stats["topics_tokens"] = topic_used
        remaining -= topic_used
    stats["dropped_topics"] = [
        {
            "topic_index": item.get("topic_index"),
            "relevance": item.get("relevance"),
        }
        for item in dropped_topics[:20]
    ]
    if len(dropped_topics) > len(stats["dropped_topics"]):
        stats["truncated_by_budget"] = True

    segment_rows: list[dict[str, Any]] = []
    if selected_topic_rows and segment_loader is not None:
        try:
            loaded = list(segment_loader(selected_topic_rows) or [])
        except Exception as exc:
            stats["segment_loader_error"] = type(exc).__name__
            loaded = []
        segment_rows.extend(loaded)
    segment_rows.extend(dict(item) for item in segments or [])
    if covered_through > 0:
        kept_segments = [
            row
            for row in segment_rows
            if int(row.get("end_turn") or 0) > covered_through
        ]
        stats["covered_segments_skipped"] = len(segment_rows) - len(kept_segments)
        segment_rows = kept_segments
    selected_segments, dropped_segments = select_segments(
        segment_rows,
        question,
        max_segments=int(limits.max_segments),
        preserve_order=pre_ranked,
    )
    segment_budget = min(int(limits.segments_tokens), remaining)
    segment_used = 0
    for segment in selected_segments:
        body = str(segment.get("summary") or "").strip()
        cost = estimate_tokens(body) + _MEMORY_TAG_OVERHEAD_TOKENS
        if segment_used + cost > segment_budget:
            dropped_segments.append({**segment, "relevance": segment.get("relevance", 0)})
            continue
        segment_used += cost
        chosen_segments.append({**segment, "summary": body, "status": "active"})
        stats["injected_segments"].append(
            {
                "segment_index": segment.get("segment_index"),
                "start_turn": segment.get("start_turn"),
                "end_turn": segment.get("end_turn"),
                "relevance": segment.get("relevance"),
            }
        )
    if chosen_segments:
        stats["segments_tokens"] = segment_used
        remaining -= segment_used
    stats["dropped_segments"] = [
        {
            "segment_index": item.get("segment_index"),
            "relevance": item.get("relevance"),
        }
        for item in dropped_segments[:20]
    ]

    if stats["needs_history_recall"] and history_recall is not None:
        try:
            recall_text = str(
                history_recall(
                    {
                        "question": question,
                        "dropped_items": stats["dropped_items"],
                        "remaining_tokens": max(0, remaining),
                    }
                )
                or ""
            ).strip()
        except Exception as exc:
            stats["history_recall_status"] = f"error:{type(exc).__name__}"
        else:
            if recall_text:
                budget_left = max(0, remaining)
                text, clipped = _clip_to_tokens(recall_text, budget_left)
                if text:
                    recall_text = text
                    used = estimate_tokens(text)
                    stats["history_recall_tokens"] = used
                    stats["history_recall_status"] = "ok"
                    remaining -= used
                    if clipped:
                        stats["truncated_by_budget"] = True
                else:
                    stats["history_recall_status"] = "no_budget"
            else:
                stats["history_recall_status"] = "empty"

    block = format_memory_context(
        overview=overview_text,
        items=chosen_items,
        topics=chosen_topics,
        segments=chosen_segments,
        history_recall=recall_text,
    )
    stats["estimated_tokens"] = estimate_tokens(block)
    stats["remaining_tokens"] = max(0, remaining)
    if stats["estimated_tokens"] <= 0:
        stats["status"] = "empty"
    return BuiltMemoryContext(block=block, stats=stats)


def build_context_from_retrieval(
    *,
    result: Any,
    question: str,
    budget: MemoryBudget | None = None,
    recent_text: str = "",
    include_summary_derived: bool = True,
    covered_through: int = 0,
    overview_covered_turn: int = 0,
    max_items: int | None = None,
    history_recall: Callable[[dict[str, Any]], str] | None = None,
) -> BuiltMemoryContext:
    """把统一检索引擎的结果渲染成 system prompt 里的记忆块。

    这里**不再做检索**：候选、排序、相关性过滤都已由
    :mod:`agent_service.memory.retrieval` 完成，本函数只负责按类型拆包、
    套用 token 预算并保留原有渲染格式，保证两条链路（自动注入与
    ``memory_search``）看到同一份排序结果。

    ``max_items`` 默认无限：条目条数由检索的 ``top_k`` 与预算共同约束，
    避免渲染层再按 ``kind`` 顺序二次截断掉高分条目。
    """
    limits = budget or MemoryBudget()
    memories = list(getattr(result, "memories", []) or [])
    buckets: dict[str, list[Any]] = {}
    for memory in memories:
        buckets.setdefault(str(getattr(memory, "source_type", "")), []).append(memory)

    overview = ""
    for memory in buckets.get("overview", []):
        overview = str(getattr(memory, "content", "") or "").strip()
        if overview:
            break

    item_rows: list[dict[str, Any]] = []
    for memory in buckets.get("structured_item", []):
        meta = dict(getattr(memory, "metadata", {}) or {})
        item_rows.append(
            {
                "kind": meta.get("kind"),
                "content": getattr(memory, "content", ""),
                "status": str(meta.get("status") or "ACTIVE"),
                "confidence": getattr(memory, "confidence", None),
                "importance": getattr(memory, "importance", None),
                "source_turn": meta.get("source_turn"),
                "source_summary_version": meta.get("source_summary_version"),
                "dedupe_key": getattr(memory, "memory_id", ""),
                "relevance": getattr(memory, "relevance_score", 0.0),
            }
        )

    topic_rows = [
        {**dict(getattr(memory, "metadata", {}) or {}),
         "summary": getattr(memory, "content", ""),
         "relevance": getattr(memory, "relevance_score", 0.0)}
        for memory in buckets.get("topic_summary", [])
    ]
    segment_rows = [
        {**dict(getattr(memory, "metadata", {}) or {}),
         "summary": getattr(memory, "content", ""),
         "relevance": getattr(memory, "relevance_score", 0.0)}
        for memory in buckets.get("segment_summary", [])
    ]

    built = build_memory_context(
        question=question,
        overview=overview,
        items=item_rows,
        topics=topic_rows,
        segments=segment_rows,
        recent_text=recent_text,
        budget=limits if max_items is None else dataclass_replace(limits, max_items=int(max_items)),
        include_summary_derived=include_summary_derived,
        covered_through=covered_through,
        overview_covered_turn=overview_covered_turn,
        history_recall=history_recall,
        pre_ranked=True,
    )
    built.stats["retrieval"] = dict(getattr(result, "retrieval_stats", {}) or {})
    built.stats["retrieval_selected"] = int(
        getattr(result, "selected_count", 0) or len(memories)
    )
    return built
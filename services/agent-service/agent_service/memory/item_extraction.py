# -*- coding: utf-8 -*-
"""规则式结构化记忆抽取（Phase 4b）。

只从本轮问题和最终回答中提取带显式结构（Markdown 标题、加粗标题、
“结论：”等标签）的条目，不做跨轮重抽，也不额外调用 LLM。抽取结果由
``memory_items.upsert_items`` 幂等写入，失败时不阻塞最终回答交付。
"""
from __future__ import annotations

import re
import uuid

from agent_service.memory.memory_items import (
    KIND_CONCLUSION,
    KIND_DECISION,
    KIND_HYPOTHESIS,
    KIND_OPEN_QUESTION,
    KIND_SCOPE,
    MemoryItemDraft,
    dedupe_key,
)

MAX_ITEMS_PER_TURN = 8
MAX_ITEM_CHARS = 400
MAX_SCOPE_CHARS = 200

_ATX = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
_BOLD = re.compile(r"^\*\*(.+?)\*\*\s*$")
_CJK_NUM = re.compile(r"^[一二三四五六七八九十]+[、.．]\s*(.+?)\s*$")
_INLINE = re.compile(
    r"^(结论|总结|核心结论|关键假设|研究口径|未决问题)\s*[：:]\s*(.+)$"
)
_CITATION = re.compile(r"\[E\d+-\d+\]")
_BULLET = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_SENTENCE_END = re.compile(r"[。！？!?；;]")
_SCOPE_MARKER = re.compile(
    r"(口径|统计范围|时间范围|研究范围|仅看|只看|排除|截至|范围(?:为|是))"
)

_KIND_RULES = (
    (KIND_CONCLUSION, ("结论", "总结", "核心观点", "主要判断", "conclusion", "summary")),
    (KIND_HYPOTHESIS, ("假设", "前提", "hypothesis", "assumption")),
    (KIND_SCOPE, ("口径", "研究范围", "统计范围", "scope")),
    (KIND_DECISION, ("决策", "建议", "操作建议", "decision", "recommendation")),
    (KIND_OPEN_QUESTION, (
        "未决", "待验证", "待跟踪", "后续跟踪", "风险提示", "open question", "follow-up",
    )),
)


def _heading_text(line: str) -> str | None:
    for pattern in (_ATX, _BOLD, _CJK_NUM):
        match = pattern.match(line)
        if match:
            return match.group(1).strip()
    return None


def _kind_for(heading: str) -> str | None:
    text = (heading or "").casefold()
    for kind, keywords in _KIND_RULES:
        if any(keyword.casefold() in text for keyword in keywords):
            return kind
    return None


def _sections(answer: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    heading: str | None = None
    body: list[str] = []
    for line in answer.splitlines():
        current = _heading_text(line.strip())
        if current is not None:
            if heading is not None:
                sections.append((heading, "\n".join(body)))
            heading = current
            body = []
        elif heading is not None:
            body.append(line)
    if heading is not None:
        sections.append((heading, "\n".join(body)))
    return sections


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    window = text[:limit]
    cut = 0
    for match in _SENTENCE_END.finditer(window):
        cut = match.end()
    if cut >= limit // 2:
        return window[:cut].strip()
    return window.rstrip() + "…"


def _content(body: str) -> str:
    text = (body or "").strip()
    if not text:
        return ""
    first_line = text.splitlines()[0].strip()
    if _BULLET.match(first_line):
        candidate = first_line
    else:
        candidate = re.split(r"\n\s*\n", text, maxsplit=1)[0]
    candidate = _CITATION.sub("", candidate)
    candidate = _BULLET.sub("", candidate, count=1)
    candidate = re.sub(r"\s+", " ", candidate).strip()
    return _clip(candidate, MAX_ITEM_CHARS)


def _scope_from_question(question: str) -> str | None:
    text = _CITATION.sub("", question or "").strip()
    if not text or not _SCOPE_MARKER.search(text):
        return None
    text = re.sub(r"\s+", " ", text)
    return _clip(text, MAX_SCOPE_CHARS)


def extract_memory_items(
    question: str,
    answer: str,
    *,
    run_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
    turn: int | None = None,
) -> list[MemoryItemDraft]:
    """从本轮问答提取结构化记忆候选；无来源锚点或无显式结构时返回空列表。"""
    if run_id is None and message_id is None:
        return []

    drafts: list[MemoryItemDraft] = []
    seen: set[str] = set()

    def _add(kind: str, content: str) -> None:
        content = (content or "").strip()
        if not content:
            return
        key = dedupe_key(kind, content)
        if key in seen:
            return
        seen.add(key)
        drafts.append(
            MemoryItemDraft(
                kind=kind,
                content=content,
                source_message_id=message_id,
                source_run_id=run_id,
                source_turn=turn,
            )
        )

    scope = _scope_from_question(question)
    if scope:
        _add(KIND_SCOPE, scope)

    answer_text = (answer or "").strip()
    if answer_text and answer_text not in {"未取到", "未取到数据"}:
        sections = _sections(answer_text)
        mapped = False
        for heading, body in sections:
            kind = _kind_for(heading)
            if kind is None:
                continue
            content = _content(body)
            if not content:
                continue
            mapped = True
            _add(kind, content)
        if not mapped:
            for line in answer_text.splitlines():
                match = _INLINE.match(line.strip())
                if not match:
                    continue
                kind = _kind_for(match.group(1))
                if kind is None:
                    continue
                content = _clip(
                    _CITATION.sub("", match.group(2)).strip(), MAX_ITEM_CHARS
                )
                _add(kind, content)

    return drafts[:MAX_ITEMS_PER_TURN]
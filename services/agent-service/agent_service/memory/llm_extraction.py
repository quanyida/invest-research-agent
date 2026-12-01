"""LLM 语义记忆抽取。

职责边界：LLM 负责理解本轮问答并给出候选记忆（含新增、更新、替代、失效），
Python 负责严格解析、Schema 校验、来源校验、去重、版本与持久化。

本模块不直接写数据库；输出 ``MemoryItemDraft`` 后由
``infrastructure.events.persist._write_memory_items`` 在 Agent DB 事务内幂等写入。
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any, Iterable

from pydantic import BaseModel, ConfigDict, Field

from agent_service.memory.memory_items import (
    MAX_CONTENT_CHARS,
    MEMORY_ITEM_KINDS,
    MemoryItemDraft,
    dedupe_key,
)

logger = logging.getLogger(__name__)

EXTRACTION_PROMPT_VERSION = "v1"
EXTRACTION_MAX_ITEMS = 8
EXTRACTION_MAX_TOKENS = 2000
EXTRACTION_MAX_EVIDENCES = 4
EXTRACTION_MAX_QUOTE_CHARS = 400
EXTRACTION_MAX_QUESTION_CHARS = 1500
EXTRACTION_MAX_ANSWER_CHARS = 8000
EXTRACTION_MAX_ACTIVE_ITEMS = 20
EXTRACTION_MAX_ACTIVE_ITEM_CHARS = 300

ALLOWED_ACTIONS = frozenset({"add", "update", "supersede", "invalidate", "none"})
_SUPERSEDE_ACTIONS = frozenset({"update", "supersede"})
_WHITESPACE = re.compile(r"\s+")

EXTRACTION_SYSTEM_PROMPT = """你是投研 Agent 的记忆抽取器。请判断本轮完整问答是否产生了值得长期保存的研究记忆，并严格输出 JSON。
只输出一个 JSON 对象，不要输出 Markdown 代码围栏、解释或思考过程。格式：
{"items":[{"kind":"scope|fact|hypothesis|conclusion|decision|open_question","content":"一句可独立理解的中文陈述","action":"add|update|supersede|invalidate|none","supersedes_id":"被替代的已有记忆 id，没有则 null","confidence":0.0,"importance":0.0,"reason":"为什么这样处理","evidence":[{"source":"user_message|assistant_answer|tool_result","quote":"输入中的原文片段"}]}]}

类型定义：
- scope：用户明确指定的研究口径、统计范围或分析约束（临时提问不是 scope）。
- fact：本轮有来源支持的重要客观事实或数据；不得编造，不得把预测写成事实。
- hypothesis：待验证的研究假设或预测。
- conclusion：阶段性或当前研究结论，尽量保留判断依据。
- decision：用户明确作出的研究决策；Agent 的普通建议不是 decision。
- open_question：需要长期跟踪的未决问题；普通讨论问题不要收录。

操作定义：
- add：新增记忆。
- update / supersede：新记忆替代已有记忆时，supersedes_id 必须来自输入中给出的已有记忆 id。
- invalidate：明确撤销已有记忆，supersedes_id 指向要撤销的 id。
- none：本轮没有值得保存的信息，items 返回空数组。

硬性要求：
1. 不得编造事实、数字、记忆 id；无法确认替代关系时用 add，不要随意 supersede。
2. evidence.quote 必须是输入中真实出现的原文片段（可截取），否则该条会被丢弃。
3. confidence 表示抽取可信度，importance 表示对本会话研究的重要性，均在 0 到 1 之间。
4. content 不超过 400 字，一条只表达一个独立事实/假设/结论。
5. 没有重要信息时必须返回 {"items":[]}。"""


class ExtractionEvidence(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: str = ""
    quote: str = ""


class ExtractionItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: str
    content: str
    action: str = "add"
    supersedes_id: str | None = None
    confidence: float | None = None
    importance: float | None = None
    reason: str | None = None
    evidence: list[ExtractionEvidence] = Field(default_factory=list)


class ExtractionResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[ExtractionItem] = Field(default_factory=list)


def _normalize(text: Any) -> str:
    return _WHITESPACE.sub(" ", str(text or "")).strip()


def _clip(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "…"


def _strip_fence(raw: str) -> str:
    value = str(raw or "").strip()
    if not value.startswith("```"):
        return value
    lines = value.splitlines()
    if lines and lines[0].strip().startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def parse_extraction(text: str) -> ExtractionResult:
    """严格解析 LLM 输出；非法 JSON 或字段类型错误直接拒绝。"""
    raw = _strip_fence(text)
    if not raw:
        raise ValueError("empty memory extraction output")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid json: {exc.msg}") from exc
    if isinstance(payload, list):
        payload = {"items": payload}
    if not isinstance(payload, dict):
        raise ValueError("memory extraction output must be a json object")
    try:
        return ExtractionResult.model_validate(payload)
    except Exception as exc:
        raise ValueError(f"invalid extraction schema: {type(exc).__name__}") from exc


def build_extraction_input(
    *,
    question: str,
    answer: str,
    evidences: Iterable[dict[str, Any]] | None = None,
    active_items: Iterable[dict[str, Any]] | None = None,
) -> str:
    """构造单轮抽取输入：本轮问答 + 证据摘要 + 少量 ACTIVE 记忆。"""
    parts: list[str] = [
        "【本轮用户问题】",
        _clip(question, EXTRACTION_MAX_QUESTION_CHARS),
        "",
        "【本轮助手最终回答】",
        _clip(answer, EXTRACTION_MAX_ANSWER_CHARS),
    ]
    evidence_lines: list[str] = []
    for item in list(evidences or [])[:EXTRACTION_MAX_EVIDENCES]:
        tool = str(item.get("tool") or item.get("upstream_tool") or "")
        source = str(item.get("source_title") or item.get("source_url") or "")
        excerpt = _clip(
            item.get("raw_excerpt") or item.get("raw_text") or item.get("query_text") or "",
            300,
        )
        line = " | ".join(part for part in (tool, source, excerpt) if part)
        if line:
            evidence_lines.append(f"- {line}")
    if evidence_lines:
        parts.extend(["", "【本轮工具证据摘要】", *evidence_lines])
    active_lines: list[str] = []
    for item in list(active_items or [])[:EXTRACTION_MAX_ACTIVE_ITEMS]:
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        kind = str(item.get("kind") or "")
        content = _clip(item.get("content"), EXTRACTION_MAX_ACTIVE_ITEM_CHARS)
        active_lines.append(f"- id={item_id} [{kind}] {content}")
    if active_lines:
        parts.extend(["", "【当前 ACTIVE 记忆（可用于 supersede/invalidate）】", *active_lines])
    parts.extend(["", "【输出】", "只输出 JSON。"])
    return "\n".join(parts)


def _quote_supported(quote: str, prompt_text: str) -> bool:
    value = _normalize(quote)
    if not value:
        return False
    return value in _normalize(prompt_text)


def validate_extraction(
    result: ExtractionResult,
    *,
    prompt_text: str,
    active_items: Iterable[dict[str, Any]] | None,
    run_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
    turn: int | None,
    max_items: int = EXTRACTION_MAX_ITEMS,
) -> tuple[list[MemoryItemDraft], list[uuid.UUID], dict[str, Any]]:
    """把 LLM 输出转换成可持久化的草稿；非法条目整条拒绝并记录原因。"""
    active_by_id = {
        str(item.get("id")): item
        for item in (active_items or [])
        if item.get("id")
    }
    drafts: list[MemoryItemDraft] = []
    invalidate_ids: list[uuid.UUID] = []
    seen: set[str] = set()
    rejected: list[dict[str, str]] = []
    limit = max(0, int(max_items))

    def reject(index: int, reason: str) -> None:
        rejected.append({"index": str(index), "reason": reason})

    for index, item in enumerate(result.items):
        if len(drafts) >= limit and str(item.action or "").lower() != "invalidate":
            reject(index, "max_items")
            continue
        kind = str(item.kind or "").strip().lower()
        action = str(item.action or "add").strip().lower()
        if action not in ALLOWED_ACTIONS:
            reject(index, "unknown_action")
            continue
        if action == "none":
            continue
        if kind not in MEMORY_ITEM_KINDS:
            reject(index, "unknown_kind")
            continue
        content = _normalize(item.content)
        if not content:
            reject(index, "empty_content")
            continue
        if len(content) > MAX_CONTENT_CHARS:
            reject(index, "content_too_long")
            continue
        if item.confidence is not None and not 0.0 <= float(item.confidence) <= 1.0:
            reject(index, "confidence_out_of_range")
            continue
        if item.importance is not None and not 0.0 <= float(item.importance) <= 1.0:
            reject(index, "importance_out_of_range")
            continue

        target_id: uuid.UUID | None = None
        raw_target = str(item.supersedes_id or "").strip()
        if action == "invalidate":
            if raw_target not in active_by_id:
                reject(index, "unknown_supersedes_id")
                continue
            invalidate_ids.append(uuid.UUID(raw_target))
            continue
        if action in _SUPERSEDE_ACTIONS and raw_target:
            if raw_target not in active_by_id:
                reject(index, "unknown_supersedes_id")
                continue
            target_id = uuid.UUID(raw_target)

        evidences = [
            {"source": _clip(ev.source, 40), "quote": _clip(ev.quote, EXTRACTION_MAX_QUOTE_CHARS)}
            for ev in item.evidence[:EXTRACTION_MAX_EVIDENCES]
            if _normalize(ev.quote)
        ]
        if item.evidence and not any(
            _quote_supported(ev.get("quote", ""), prompt_text) for ev in evidences
        ):
            reject(index, "evidence_not_found")
            continue
        if kind == "fact" and not evidences:
            # 事实必须带可核对来源，防止模型把推测写成事实。
            reject(index, "fact_requires_evidence")
            continue

        key = dedupe_key(kind, content)
        if key in seen:
            reject(index, "duplicate_in_output")
            continue
        seen.add(key)
        drafts.append(
            MemoryItemDraft(
                kind=kind,
                content=content,
                source_message_id=message_id,
                source_run_id=run_id,
                source_turn=turn,
                source_ref={
                    "action": action,
                    "reason": _clip(item.reason, 300),
                    "evidence": evidences,
                    "prompt_version": EXTRACTION_PROMPT_VERSION,
                },
                confidence=float(item.confidence) if item.confidence is not None else None,
                importance=(
                    float(item.importance) if item.importance is not None else None
                ),
                supersedes_id=target_id,
            )
        )

    info = {
        "status": "ok" if drafts or invalidate_ids else "empty",
        "prompt_version": EXTRACTION_PROMPT_VERSION,
        "parsed_items": len(result.items),
        "accepted": len(drafts),
        "invalidated": len(invalidate_ids),
        "rejected": len(rejected),
        "rejections": rejected[:20],
    }
    return drafts, invalidate_ids, info


def run_llm_extraction(
    client: Any,
    *,
    question: str,
    answer: str,
    evidences: Iterable[dict[str, Any]] | None,
    active_items: Iterable[dict[str, Any]] | None,
    run_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
    turn: int | None,
    max_items: int = EXTRACTION_MAX_ITEMS,
    max_tokens: int = EXTRACTION_MAX_TOKENS,
    timeout: float = 30.0,
) -> tuple[list[MemoryItemDraft], list[uuid.UUID], dict[str, Any], dict[str, Any]]:
    """调用 LLM 完成单轮抽取；失败时返回空结果和可审计的错误信息。"""
    prompt_text = build_extraction_input(
        question=question,
        answer=answer,
        evidences=evidences,
        active_items=active_items,
    )
    started = time.monotonic()
    status = "ok"
    error = ""
    result = None
    try:
        result = client.complete(
            [
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": prompt_text},
            ],
            purpose="memory_extraction",
            temperature=0.1,
            max_tokens=max_tokens,
            timeout=timeout,
        )
    except Exception as exc:
        status = "error"
        error = type(exc).__name__
        logger.warning(
            "memory extraction llm failed run=%s message=%s: %s",
            run_id,
            message_id,
            error,
        )
    audit = {
        "kind": "llm",
        "purpose": "memory_extraction",
        "prompt_version": EXTRACTION_PROMPT_VERSION,
        "model": str(getattr(result, "model", "") or ""),
        "temperature": 0.1,
        "max_tokens": int(max_tokens),
        "prompt_tokens": int(getattr(result, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(result, "completion_tokens", 0) or 0),
        "reasoning_tokens": int(getattr(result, "reasoning_tokens", 0) or 0),
        "finish_reason": str(getattr(result, "finish_reason", "") or ""),
        "latency_ms": int((time.monotonic() - started) * 1000),
        "status": status,
        "attempts": int(getattr(result, "attempts", 1) or 1),
        "calls": 1,
    }
    base_info: dict[str, Any] = {
        "status": status,
        "prompt_version": EXTRACTION_PROMPT_VERSION,
        "calls": 1,
        "prompt_tokens": audit["prompt_tokens"],
        "completion_tokens": audit["completion_tokens"],
        "latency_ms": audit["latency_ms"],
        "error": error,
        "parsed_items": 0,
        "accepted": 0,
        "invalidated": 0,
        "rejected": 0,
        "rejections": [],
    }
    if result is None:
        return [], [], base_info, audit
    try:
        parsed = parse_extraction(getattr(result, "content", "") or "")
    except ValueError as exc:
        audit["status"] = "invalid"
        base_info.update(status="invalid", error=str(exc)[:200])
        return [], [], base_info, audit
    drafts, invalidate_ids, info = validate_extraction(
        parsed,
        prompt_text=prompt_text,
        active_items=active_items,
        run_id=run_id,
        message_id=message_id,
        turn=turn,
        max_items=max_items,
    )
    base_info.update(info)
    base_info.update(
        prompt_tokens=audit["prompt_tokens"],
        completion_tokens=audit["completion_tokens"],
        latency_ms=audit["latency_ms"],
    )
    return drafts, invalidate_ids, base_info, audit


def merge_drafts(
    primary: Iterable[MemoryItemDraft],
    secondary: Iterable[MemoryItemDraft],
) -> list[MemoryItemDraft]:
    """按 dedupe_key 合并候选；primary（LLM）优先，secondary（规则）补空位。"""
    merged: list[MemoryItemDraft] = []
    seen: set[str] = set()
    for draft in list(primary) + list(secondary):
        key = dedupe_key(draft.kind, draft.content)
        if key in seen:
            continue
        seen.add(key)
        merged.append(draft)
    return merged
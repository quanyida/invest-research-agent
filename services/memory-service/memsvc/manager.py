# -*- coding: utf-8 -*-
"""记忆管理：分类之外的「更新与冲突」规则。

这一层只做判定，不碰数据库：给它候选记忆和同实体的现存记忆，它回答
「这条该插入、该跳过、还是该让旧的失效」。所有 SQL 由 store 执行。

判定依据来自文档里那条关键约束：**只有同一实体、同一维度、同一时间口径的
观点真正冲突时才 supersede**。否则「长期看好 NVDA」与「当前估值太高」会被
错误地互相覆盖。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

VALID_KINDS = ("profile", "viewpoint", "fact", "episode")
VALID_SOURCES = ("user_explicit", "user_inferred", "agent_generated", "external_source")

# 观点维度：同一实体下可以并存的几个判断面
VIEWPOINT_DIMENSIONS = ("fundamental", "valuation", "buy_intent", "horizon", "risk")

_POLARITY = {
    "bullish": "positive",
    "buy": "positive",
    "positive": "positive",
    "bearish": "negative",
    "sell": "negative",
    "negative": "negative",
    "neutral": "neutral",
    "hold": "neutral",
}

DEFAULT_IMPORTANCE_FLOOR = 0.3
NEAR_DUPLICATE_SCORE = 0.95


@dataclass(frozen=True)
class Candidate:
    kind: str
    content: str
    importance: float = 0.5
    metadata: Mapping[str, Any] = field(default_factory=dict)
    source: str = "user_explicit"

    @property
    def entity(self) -> str | None:
        return entity_key(self.metadata)

    @property
    def dimension(self) -> str:
        return dimension_of(self.metadata, self.kind)

    @property
    def sentiment(self) -> str | None:
        value = self.metadata.get("sentiment")
        return str(value).strip().lower() or None if value else None

    @property
    def period(self) -> str | None:
        for key in ("period", "report_period", "quarter"):
            value = self.metadata.get(key)
            if value:
                return str(value).strip()
        return None

    @property
    def polarity(self) -> str | None:
        return _POLARITY.get(self.sentiment or "")


@dataclass(frozen=True)
class Decision:
    action: str  # insert / dedupe / supersede / drop
    reason: str
    supersede_ids: tuple[str, ...] = ()
    dedupe_id: str | None = None


def entity_key(metadata: Mapping[str, Any] | None) -> str | None:
    """实体归一键：优先股票代码，其次主题/标的名称。"""
    if not metadata:
        return None
    for key in ("ticker", "entity", "theme", "symbol"):
        value = metadata.get(key)
        if value:
            return str(value).strip().upper()
    return None


def dimension_of(metadata: Mapping[str, Any] | None, kind: str) -> str:
    """观点的判断面。没写时按「未指定」处理，避免不同维度被误判为冲突。"""
    if metadata:
        value = metadata.get("dimension")
        if value:
            normalized = str(value).strip().lower()
            if normalized in VIEWPOINT_DIMENSIONS:
                return normalized
            return normalized
    return "unspecified" if kind == "viewpoint" else ""


def normalize_candidate(payload: Mapping[str, Any]) -> Candidate | None:
    """把外部传入的 dict 收成候选；非法 kind / 空正文直接丢。"""
    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in VALID_KINDS:
        return None
    content = str(payload.get("content") or "").strip()
    if not content:
        return None
    try:
        importance = float(payload.get("importance", 0.5))
    except (TypeError, ValueError):
        importance = 0.5
    importance = max(0.0, min(1.0, importance))
    metadata = payload.get("metadata") or {}
    if not isinstance(metadata, Mapping):
        metadata = {}
    source = str(payload.get("source") or metadata.get("source") or "user_explicit").strip()
    if source not in VALID_SOURCES:
        source = "user_explicit"
    return Candidate(
        kind=kind,
        content=content,
        importance=importance,
        metadata=dict(metadata),
        source=source,
    )


def _same_entity_and_dimension(candidate: Candidate, row: Mapping[str, Any]) -> bool:
    # 实体必须严格相等：候选没写实体时只与同样没写实体的记忆比较，
    # 否则「没有标的的观点」会误伤所有其它标的。
    if entity_key(row.get("metadata")) != candidate.entity:
        return False
    if candidate.kind == "viewpoint":
        return dimension_of(row.get("metadata"), candidate.kind) == candidate.dimension
    return True


def _conflicts(candidate: Candidate, row: Mapping[str, Any]) -> bool:
    """同一实体同一维度下，方向相反才算冲突。"""
    if candidate.kind == "viewpoint":
        other = str((row.get("metadata") or {}).get("sentiment") or "").strip().lower()
        left, right = candidate.polarity, _POLARITY.get(other)
        if left and right and left != right and "neutral" not in (left, right):
            return True
        return False
    if candidate.kind == "fact":
        other_period = str((row.get("metadata") or {}).get("period") or "").strip()
        return bool(candidate.period and other_period and candidate.period == other_period)
    return False


def decide(
    candidate: Candidate,
    existing: list[Mapping[str, Any]],
    *,
    near_duplicate_id: str | None = None,
    near_duplicate_score: float | None = None,
    importance_floor: float = DEFAULT_IMPORTANCE_FLOOR,
) -> Decision:
    """对一条候选给出动作。

    ``existing`` 是同 ``user_id + kind`` 下的活跃记忆（含 metadata 与 id）。
    ``near_duplicate_id`` 是向量近重复检测的结果，仅用于 episode / profile 兜底。
    """
    if candidate.source == "agent_generated" and candidate.kind in {"viewpoint", "profile"}:
        return Decision("drop", "agent_generated 不得写入用户观点或偏好")

    if candidate.kind == "episode" and candidate.importance < importance_floor:
        return Decision("drop", f"episode 重要性 {candidate.importance:.2f} 低于阈值")

    if (
        near_duplicate_id
        and near_duplicate_score is not None
        and near_duplicate_score >= NEAR_DUPLICATE_SCORE
    ):
        return Decision(
            "dedupe",
            f"近重复 {near_duplicate_score:.3f}",
            dedupe_id=str(near_duplicate_id),
        )

    matched = [row for row in existing if _same_entity_and_dimension(candidate, row)]

    if candidate.kind in {"viewpoint", "fact"}:
        conflicted = [row for row in matched if _conflicts(candidate, row)]
        if conflicted:
            ids = tuple(str(row["id"]) for row in conflicted)
            return Decision(
                "supersede",
                f"同实体同{'维度' if candidate.kind == 'viewpoint' else '报告期'}新判断取代旧记忆",
                supersede_ids=ids,
            )

    return Decision("insert", "无冲突，追加")

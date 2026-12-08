# -*- coding: utf-8 -*-
"""召回融合与排序。

两件事：

1. RRF 融合：向量召回和关键词召回各自给出有序列表，按 ``1/(k+rank)`` 累加，
   不依赖两边的分数刻度（cosine 与 ILIKE 命中数不可比）。
2. 排序加权：在 RRF 之上叠加重要性与时间权重，且**按记忆类型给不同的衰减**——
   投资偏好不该因为时间久就自动掉队，短期观点应该自然下沉。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Mapping

RRF_K = 60
W_IMPORTANCE = 0.12
W_RECENCY = 0.08
# 关键词路的 RRF 权重。ILIKE 命中数不是相关性，只能当"有精确词"的弱信号，
# 与向量路等权会把时间序当相关性（实测 recall@1 从 0.48 掉到 0.16）。
W_KEYWORD_RRF = 0.15

# 半衰期（天）。None 表示不随时间衰减。
RECENCY_HALF_LIFE_DAYS: dict[str, float | None] = {
    "profile": None,
    "viewpoint": 180.0,
    "fact": 120.0,
    "episode": 365.0,
}
DEFAULT_HALF_LIFE_DAYS = 180.0


def rrf_fuse(
    *rankings: Iterable[str],
    k: int = RRF_K,
    weights: Iterable[float] | None = None,
) -> dict[str, float]:
    """多路有序 id 列表融合成 ``{id: rrf_score}``。

    只按名词融合：同一个 id 在多路都排前面会累加，单路命中也能进候选。

    ``weights`` 让各路不等权。关键词路只能排序命中数、排不出真正的相关性，
    与向量路等权会把时间序当相关性，必须降权。
    """
    fused: dict[str, float] = {}
    ws = list(weights) if weights is not None else [1.0] * len(rankings)
    if len(ws) != len(rankings):
        raise ValueError("weights 数量必须与 rankings 一致")
    for ranking, weight in zip(rankings, ws):
        if not weight:
            continue
        for rank, item in enumerate(ranking, start=1):
            key = str(item)
            fused[key] = fused.get(key, 0.0) + weight / (k + rank)
    return fused


def normalize(fused: Mapping[str, float]) -> dict[str, float]:
    """把 RRF 原始分压到 0..1，方便与重要性和时间权重相加。"""
    if not fused:
        return {}
    top = max(fused.values()) or 1.0
    return {key: value / top for key, value in fused.items()}


def recency_weight(
    created_at: datetime | None,
    *,
    kind: str | None = None,
    now: datetime | None = None,
) -> float:
    """按类型的半衰期算 0..1 的时间权重；``profile`` 恒为 1。"""
    half_life = RECENCY_HALF_LIFE_DAYS.get(str(kind or ""), DEFAULT_HALF_LIFE_DAYS)
    if half_life is None or created_at is None:
        return 1.0
    current = now or datetime.now(timezone.utc)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (current - created_at).total_seconds() / 86400.0)
    return float(0.5 ** (age_days / half_life))


def final_score(
    *,
    rrf_norm: float,
    importance: float | None,
    created_at: datetime | None,
    kind: str | None,
    now: datetime | None = None,
) -> float:
    importance_value = 0.5 if importance is None else max(0.0, min(1.0, float(importance)))
    return (
        rrf_norm
        + W_IMPORTANCE * importance_value
        + W_RECENCY * recency_weight(created_at, kind=kind, now=now)
    )


def cosine_from_distance(distance: float | None) -> float:
    """pgvector ``<=>`` 返回余弦距离，转成 0..1 的相似度。"""
    if distance is None:
        return 0.0
    return max(0.0, min(1.0, 1.0 - float(distance)))


def decay_half_life_days(kind: str | None) -> float | None:
    """暴露给测试与文档：某类记忆的半衰期。"""
    return RECENCY_HALF_LIFE_DAYS.get(str(kind or ""), DEFAULT_HALF_LIFE_DAYS)


__all__ = [
    "RRF_K",
    "W_IMPORTANCE",
    "W_RECENCY",
    "W_KEYWORD_RRF",
    "cosine_from_distance",
    "decay_half_life_days",
    "final_score",
    "normalize",
    "recency_weight",
    "rrf_fuse",
]

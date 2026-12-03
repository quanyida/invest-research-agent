"""统一记忆检索引擎。

自动上下文注入（``_build_memory_context``）与 Agent 主动 ``memory_search``
都走这里：候选查询、关键词打分、实体加权、关联扩展、去重、截断只有一份
实现，避免两条链路给出不同结果。

设计边界：

* 本阶段不引入向量检索。中文靠"关键词拆分 + ILIKE 候选"召回，
  ``to_tsvector('simple', ...)`` 对中文几乎不切词，只作为额外加分项，
  不用它做候选过滤（否则中文长句永远零命中）。
* 结构化记忆不再"按 importance 取前 N 条"：先扩大候选（按查询词与最近
  窗口），再用统一评分排序，importance 只是一个权重项。
* 只读 ACTIVE 数据；失效、删除、``needs_rebuild`` 的行不进入候选。
* 检索失败不向上抛：调用方拿到空结果与 ``stats["error"]``，整轮继续。
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from agent_service.memory.context_builder import estimate_tokens

logger = logging.getLogger(__name__)

SOURCE_OVERVIEW = "overview"
SOURCE_ITEM = "structured_item"
SOURCE_TOPIC = "topic_summary"
SOURCE_SEGMENT = "segment_summary"
SOURCE_HISTORY = "history_message"

ALL_SOURCE_TYPES = (
    SOURCE_OVERVIEW,
    SOURCE_ITEM,
    SOURCE_TOPIC,
    SOURCE_SEGMENT,
    SOURCE_HISTORY,
)
# 自动注入默认不拉原始历史：Agent Service 只能经内部 API 访问历史消息，
# 每轮多一次跨服务请求不划算；主动检索（mode=deep）才打开。
AUTO_SOURCE_TYPES = (
    SOURCE_OVERVIEW,
    SOURCE_ITEM,
    SOURCE_TOPIC,
    SOURCE_SEGMENT,
)

# ``memory_search`` 的旧 scope 值映射，保持兼容。
_SCOPE_ALIASES: dict[str, tuple[str, ...]] = {
    "all": ALL_SOURCE_TYPES,
    "both": (SOURCE_TOPIC, SOURCE_SEGMENT),
    "segments": (SOURCE_SEGMENT,),
    "topics": (SOURCE_TOPIC,),
    "structured_items": (SOURCE_ITEM,),
    "items": (SOURCE_ITEM,),
    "overview": (SOURCE_OVERVIEW,),
    "history": (SOURCE_HISTORY,),
}

_STOPWORDS = frozenset(
    {
        "之前", "以前", "原先", "当时", "刚才", "上面", "前面",
        "为什么", "什么", "怎么", "怎样", "如何", "哪些", "哪个",
        "请问", "帮我", "给我", "一下", "一些", "我们", "你们",
        "讨论", "提到", "说过", "讲过", "记得", "还记得", "回忆", "回顾",
        "相关", "关于", "对于", "这个", "那个", "这些", "那些",
        "还是", "是否", "有没", "没有", "可以", "应该",
        "什么", "吗", "呢", "吧", "啊", "的", "了", "着", "过",
        "是", "在", "有", "和", "与", "及", "或", "也", "都", "就",
        "我", "你", "他", "她", "它", "这", "那",
    }
)

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_\-]{1,24}")
_MARKUP_RE = re.compile(r"<[^>]+>")
_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff%.]+")

# 精确实体：A 股代码、年份、带单位的数字、美股 ticker。
_STOCK_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_NUMBER_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(%|pct|个百分点|亿|万|元|美元|港元|倍|吨|台|GWh|GW|MW)"
)
_TICKER_RE = re.compile(r"\b([A-Z]{2,5})\b")

_MIN_TOKEN_LEN = 2
_MAX_TOKENS = 16

# 投研场景的高频等价说法。只做"查询扩展"，不改评分：命词组内任一词，
# 就把整组补进 token 列表，解决"用户说估值、记忆写市盈率"的召回缺口。
# 注意只用中文与长度 >=3 的英文词，避免 ilike '%pe%' 命中 capex/type。
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("估值", "市盈率", "市值", "贵不贵", "历史分位"),
    ("毛利率", "毛利", "利润率", "毛利额"),
    ("研发费用", "研发投入", "研发开支", "研发费用率"),
    ("营收", "营业收入", "收入", "销售额"),
    ("净利润", "归母净利润", "归母净利", "净利"),
    ("目标价", "目标价格", "止盈价"),
    ("止损", "止损位", "止损价"),
    ("增速", "同比增长", "环比增长", "增长率"),
    ("出货", "出货量", "销量", "交付量"),
    ("订单", "在手订单", "backlog"),
    ("产能", "扩产", "投产", "产线"),
    ("口径", "统计口径", "计算口径"),
)
_SYNONYM_INDEX: dict[str, tuple[str, ...]] = {}
for _group in _SYNONYM_GROUPS:
    for _word in _group:
        _SYNONYM_INDEX.setdefault(_word, _group)


@dataclass(frozen=True)
class RetrievalWeights:
    """统一评分权重。全部为可调配置，改动不需要动算法。"""

    relevance: float = 0.40
    entity: float = 0.20
    importance: float = 0.15
    confidence: float = 0.10
    recency: float = 0.10
    source_quality: float = 0.05

    def normalized(self) -> "RetrievalWeights":
        total = (
            self.relevance
            + self.entity
            + self.importance
            + self.confidence
            + self.recency
            + self.source_quality
        )
        if total <= 0:
            return RetrievalWeights()
        if abs(total - 1.0) < 1e-6:
            return self
        return RetrievalWeights(
            relevance=self.relevance / total,
            entity=self.entity / total,
            importance=self.importance / total,
            confidence=self.confidence / total,
            recency=self.recency / total,
            source_quality=self.source_quality / total,
        )


@dataclass(frozen=True)
class QuerySpec:
    raw: str
    cleaned: str
    tokens: tuple[str, ...]
    entities: tuple[str, ...]
    time_bias: str = ""

    @property
    def patterns(self) -> list[str]:
        """ILIKE 候选模式：实体优先，其次关键词，最后整句兜底。"""
        ordered: list[str] = []
        for token in list(self.entities) + list(self.tokens):
            if len(token) < _MIN_TOKEN_LEN and not token.isdigit():
                continue
            if token not in ordered:
                ordered.append(token)
        ordered = ordered[:16]
        if self.cleaned and self.cleaned not in ordered:
            ordered.append(self.cleaned)
        return [f"%{token}%" for token in ordered if token]

    @property
    def has_signal(self) -> bool:
        return bool(self.tokens or self.entities)


def build_query(query: Any) -> QuerySpec:
    """从自然语言问题里抽出检索用的关键词与精确实体。

    中文按"停用词切块 + 块内 2/3-gram"处理：不依赖分词服务，同时能覆盖
    "毛利率改善"和"改善毛利率"这类语序变化。
    """
    raw = str(query or "").strip()
    cleaned = _PUNCT_RE.sub(" ", _MARKUP_RE.sub(" ", raw)).strip().lower()

    entities: list[str] = []
    for regex in (_STOCK_CODE_RE, _YEAR_RE, _NUMBER_UNIT_RE):
        for match in regex.finditer(raw):
            value = "".join(part for part in match.groups() if part)
            if value and value not in entities:
                entities.append(value)
    for match in _TICKER_RE.finditer(raw):
        ticker = match.group(1)
        if ticker.lower() not in _STOPWORDS and ticker not in entities:
            entities.append(ticker)

    tokens: list[str] = []
    for run in _CJK_RUN_RE.findall(cleaned):
        for chunk in _split_stopwords(run):
            if len(chunk) < _MIN_TOKEN_LEN:
                continue
            if len(chunk) <= 6:
                tokens.append(chunk)
            # 长块补 2/3-gram，避免"中际旭创800G出货与毛利率"整体匹配不上。
            for size in (3, 2):
                if len(chunk) < size:
                    continue
                for index in range(len(chunk) - size + 1):
                    piece = chunk[index : index + size]
                    if piece not in tokens:
                        tokens.append(piece)
    for word in _WORD_RE.findall(cleaned):
        if word not in _STOPWORDS and not word.isdigit():
            tokens.append(word)

    # 同义词扩展：不做语义模型，只补投研场景的高频等价说法。
    # "估值贵不贵" 要能召回 "市盈率 17 倍" 这种换了词的同一条事实。
    expanded: list[str] = []
    for token in tokens:
        if token not in expanded:
            expanded.append(token)
        for synonym in _SYNONYM_INDEX.get(token, ()):
            if synonym not in expanded:
                expanded.append(synonym)
    tokens = expanded

    # 去重并优先保留长词（信息量高），总量有上限。
    deduped: list[str] = []
    for token in sorted(set(tokens), key=lambda item: (-len(item), item)):
        if token not in entities and token not in deduped:
            deduped.append(token)
    return QuerySpec(
        raw=raw,
        cleaned=cleaned,
        tokens=tuple(deduped[:_MAX_TOKENS]),
        entities=tuple(entities),
        time_bias=_time_bias(raw),
    )


_EARLY_HINTS = (
    "很久之前", "很早", "最早", "最初", "一开始", "当初", "开头", "第一天",
    "一开始讨论", "之前最早",
)
_LATE_HINTS = ("最近", "刚刚", "刚才", "最新", "这两天", "现在")


def _time_bias(raw: str) -> str:
    """识别 query 里明确的"早/晚"时间意图。

    "很久之前讨论过什么"和"最近聊了什么"在关键词上完全一样，只能靠这个
    信号翻转时间权重，否则早期记忆永远排在最近 80 条后面。
    """
    text = str(raw or "")
    if any(hint in text for hint in _EARLY_HINTS):
        return "early"
    if any(hint in text for hint in _LATE_HINTS):
        return "late"
    return ""


def _split_stopwords(run: str) -> list[str]:
    """按停用词把连续中文切成有意义片段。"""
    if not run:
        return []
    # 从长到短替换，避免"为什么"被"什么"先切坏。
    value = run
    for word in sorted(_STOPWORDS, key=len, reverse=True):
        if word in value and len(word) >= 1:
            value = value.replace(word, "|")
    return [chunk for chunk in value.split("|") if chunk]


@dataclass
class RetrievedMemory:
    memory_id: str
    source_type: str
    content: str
    relevance_score: float = 0.0
    importance: float | None = None
    confidence: float | None = None
    source_refs: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "source_type": self.source_type,
            "content": self.content,
            "relevance_score": round(self.relevance_score, 4),
            "importance": self.importance,
            "confidence": self.confidence,
            "source_refs": list(self.source_refs),
            "metadata": dict(self.metadata),
        }


@dataclass
class RetrievalResult:
    memories: list[RetrievedMemory]
    total_candidates: int = 0
    selected_count: int = 0
    retrieval_stats: dict[str, Any] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.memories


def resolve_source_types(source_types: Any, *, mode: str = "auto") -> tuple[str, ...]:
    if source_types is None or source_types == []:
        return AUTO_SOURCE_TYPES if mode == "auto" else ALL_SOURCE_TYPES
    if isinstance(source_types, str):
        source_types = [source_types]
    resolved: list[str] = []
    for item in source_types:
        key = str(item).strip().lower()
        for value in _SCOPE_ALIASES.get(key, (key,)):
            if value in ALL_SOURCE_TYPES and value not in resolved:
                resolved.append(value)
    return tuple(resolved) or AUTO_SOURCE_TYPES


# --- 候选查询 -------------------------------------------------------------


_ITEM_SQL = text(
    "select id, kind, content, confidence, importance, source_message_id,"
    "       source_run_id, source_turn, source_ref, updated_at"
    "  from conversation_memory_items"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and (content ilike any(:patterns) or content ilike :raw_like)"
    " order by updated_at desc"
    " limit :limit"
)

_ITEM_RECENT_SQL = text(
    "select id, kind, content, confidence, importance, source_message_id,"
    "       source_run_id, source_turn, source_ref, updated_at"
    "  from conversation_memory_items"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    " order by source_turn desc nulls last, updated_at desc"
    " limit :limit"
)

_SEGMENT_SQL = text(
    "select segment_index, start_turn, end_turn, summary, summary_version"
    "  from conversation_summary_segments"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and (summary ilike any(:patterns) or summary ilike :raw_like)"
    " order by end_turn desc"
    " limit :limit"
)

_SEGMENT_RECENT_SQL = text(
    "select segment_index, start_turn, end_turn, summary, summary_version"
    "  from conversation_summary_segments"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    " order by end_turn desc"
    " limit :limit"
)

_SEGMENT_BY_INDEX_SQL = text(
    "select segment_index, start_turn, end_turn, summary, summary_version"
    "  from conversation_summary_segments"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and segment_index = any(:indexes)"
)

_TOPIC_SQL = text(
    "select topic_index, start_segment, end_segment, start_turn, end_turn,"
    "       summary, summary_version"
    "  from conversation_topic_summaries"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and needs_rebuild = false"
    "   and (summary ilike any(:patterns) or summary ilike :raw_like)"
    " order by end_turn desc"
    " limit :limit"
)

_TOPIC_RECENT_SQL = text(
    "select topic_index, start_segment, end_segment, start_turn, end_turn,"
    "       summary, summary_version"
    "  from conversation_topic_summaries"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and needs_rebuild = false"
    " order by end_turn desc"
    " limit :limit"
)


_ITEM_EARLY_SQL = text(
    "select id, kind, content, confidence, importance, source_message_id,"
    "       source_run_id, source_turn, source_ref, updated_at"
    "  from conversation_memory_items"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and (content ilike any(:patterns) or content ilike :raw_like)"
    " order by source_turn asc nulls last, updated_at asc"
    " limit :limit"
)

_SEGMENT_EARLY_SQL = text(
    "select segment_index, start_turn, end_turn, summary, summary_version"
    "  from conversation_summary_segments"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and (summary ilike any(:patterns) or summary ilike :raw_like)"
    " order by end_turn asc"
    " limit :limit"
)

_TOPIC_EARLY_SQL = text(
    "select topic_index, start_segment, end_segment, start_turn, end_turn,"
    "       summary, summary_version"
    "  from conversation_topic_summaries"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and needs_rebuild = false"
    "   and (summary ilike any(:patterns) or summary ilike :raw_like)"
    " order by end_turn asc"
    " limit :limit"
)


def _query_params(
    conversation_id: Any,
    tenant_id: Any,
    user_id: Any,
    spec: QuerySpec,
    limit: int,
) -> dict[str, Any]:
    return {
        "cid": str(conversation_id),
        "tid": str(tenant_id) if tenant_id else None,
        "uid": str(user_id) if user_id else None,
        "patterns": spec.patterns,
        "raw_like": f"%{spec.cleaned}%" if spec.cleaned else "%",
        "limit": max(1, int(limit)),
    }


def _rows(db: Session, statement: Any, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(row) for row in db.execute(statement, params).mappings().all()]


# --- 打分 -----------------------------------------------------------------


def _keyword_hits(content: str, spec: QuerySpec) -> tuple[float, float]:
    """返回 (覆盖率, 密度)。

    覆盖率取关键词命中比例；密度取命中词总长 / 内容长度，避免"命中一个词
    但内容有一万字"的记忆拿到高分。
    """
    body = str(content or "").lower()
    if not body or not spec.has_signal:
        return 0.0, 0.0
    tokens = list(spec.tokens)
    if not tokens:
        return 0.0, 0.0
    hit_length = 0
    hits = 0
    for token in tokens:
        if token and token in body:
            hits += 1
            hit_length += len(token)
    coverage = hits / max(1, len(tokens))
    density = min(1.0, hit_length / max(20, min(len(body), 600)))
    return coverage, density


def _entity_hits(content: str, spec: QuerySpec) -> float:
    if not spec.entities:
        return 0.0
    body = str(content or "").lower()
    hits = sum(1 for entity in spec.entities if entity.lower() in body)
    return hits / max(1, len(spec.entities))


def _recency_score(end_turn: int | None, latest_turn: int) -> float:
    if not end_turn or latest_turn <= 0:
        return 0.5
    age = max(0, latest_turn - int(end_turn))
    # 半衰期 40 轮：50 轮前的记忆仍有 0.42，不会因为旧就归零。
    return round(0.5 ** (age / 40.0), 4)


_SOURCE_QUALITY = {
    SOURCE_OVERVIEW: 1.0,
    SOURCE_TOPIC: 0.9,
    SOURCE_ITEM: 0.95,
    SOURCE_SEGMENT: 0.85,
    SOURCE_HISTORY: 0.7,
}


def score_memory(
    memory: RetrievedMemory,
    spec: QuerySpec,
    *,
    latest_turn: int,
    weights: RetrievalWeights,
) -> float:
    coverage, density = _keyword_hits(memory.content, spec)
    relevance = 0.7 * coverage + 0.3 * density
    entity = _entity_hits(memory.content, spec)
    importance = _clamp01(memory.importance, default=0.5)
    confidence = _clamp01(memory.confidence, default=0.5)
    end_turn = memory.metadata.get("end_turn") or memory.metadata.get("source_turn")
    recency = _recency_score(end_turn, latest_turn)
    if spec.time_bias == "early":
        # "很久之前讨论过什么"：时间权重必须翻转，否则早期记忆永远排不上。
        recency = round(1.0 - recency, 4)
    quality = _SOURCE_QUALITY.get(memory.source_type, 0.7)
    if memory.source_type == SOURCE_ITEM and not memory.source_refs:
        quality = 0.85
    score = (
        weights.relevance * relevance
        + weights.entity * entity
        + weights.importance * importance
        + weights.confidence * confidence
        + weights.recency * recency
        + weights.source_quality * quality
    )
    memory.relevance_score = round(score, 4)
    memory.metadata["relevance"] = round(relevance, 4)
    memory.metadata["entity_match"] = round(entity, 4)
    memory.metadata["coverage"] = round(coverage, 4)
    return memory.relevance_score


def _clamp01(value: Any, *, default: float) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, number))


# --- 各来源候选 -----------------------------------------------------------


def _item_memories(rows: Iterable[dict[str, Any]]) -> list[RetrievedMemory]:
    result: list[RetrievedMemory] = []
    for row in rows:
        refs: list[str] = []
        if row.get("source_message_id"):
            refs.append(f"message:{row['source_message_id']}")
        if row.get("source_run_id"):
            refs.append(f"run:{row['source_run_id']}")
        result.append(
            RetrievedMemory(
                memory_id=f"item:{row['id']}",
                source_type=SOURCE_ITEM,
                content=str(row.get("content") or ""),
                importance=_optional_float(row.get("importance")),
                confidence=_optional_float(row.get("confidence")),
                source_refs=refs,
                metadata={
                    "kind": row.get("kind"),
                    "source_turn": row.get("source_turn"),
                    "end_turn": row.get("source_turn"),
                    "source_ref": row.get("source_ref"),
                    "source_message_id": row.get("source_message_id"),
                    "source_run_id": row.get("source_run_id"),
                },
            )
        )
    return result


def _topic_memories(rows: Iterable[dict[str, Any]]) -> list[RetrievedMemory]:
    result: list[RetrievedMemory] = []
    for row in rows:
        result.append(
            RetrievedMemory(
                memory_id=f"topic:{row['topic_index']}",
                source_type=SOURCE_TOPIC,
                content=str(row.get("summary") or ""),
                metadata={
                    "topic_index": int(row["topic_index"]),
                    "start_segment": int(row["start_segment"]),
                    "end_segment": int(row["end_segment"]),
                    "start_turn": int(row["start_turn"]),
                    "end_turn": int(row["end_turn"]),
                },
            )
        )
    return result


def _segment_memories(rows: Iterable[dict[str, Any]]) -> list[RetrievedMemory]:
    result: list[RetrievedMemory] = []
    for row in rows:
        result.append(
            RetrievedMemory(
                memory_id=f"segment:{row['segment_index']}",
                source_type=SOURCE_SEGMENT,
                content=str(row.get("summary") or ""),
                metadata={
                    "segment_index": int(row["segment_index"]),
                    "start_turn": int(row["start_turn"]),
                    "end_turn": int(row["end_turn"]),
                },
            )
        )
    return result


def _optional_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


# --- 主入口 ---------------------------------------------------------------


def retrieve_memories(
    db: Session | None,
    *,
    conversation_id: Any,
    query: Any,
    tenant_id: Any = None,
    user_id: Any = None,
    source_types: Any = None,
    top_k: int = 20,
    mode: str = "auto",
    overview: str | None = None,
    latest_turn: int = 0,
    weights: RetrievalWeights | None = None,
    max_candidates_per_source: int = 80,
    expand_topics: bool = True,
    expand_sources: bool = True,
    history_loader: Callable[[], Iterable[dict[str, Any]]] | None = None,
) -> RetrievalResult:
    """统一检索入口。同步实现，调用方负责放进线程或已有事务。

    ``db`` 为 None 时只处理 overview / history 这类不查库的来源。
    RLS 之外再显式带 ``tenant_id/user_id``，不假设只靠 ``conversation_id``。
    """
    started = time.perf_counter()
    spec = build_query(query)
    resolved = resolve_source_types(source_types, mode=mode)
    weights = (weights or RetrievalWeights()).normalized()
    limit = max(1, int(top_k))
    per_source = max(10, int(max_candidates_per_source))

    candidates: list[RetrievedMemory] = []
    source_counts: dict[str, int] = {}
    fallback_sources: set[str] = set()
    fallback_used = False
    errors: list[str] = []

    def _load(
        source_type: str,
        matched_sql: Any,
        recent_sql: Any,
        early_sql: Any = None,
        row_key: str = "",
    ) -> list[dict[str, Any]]:
        nonlocal fallback_used
        if db is None:
            return []
        params = _query_params(conversation_id, tenant_id, user_id, spec, per_source)
        rows = _rows(db, matched_sql, params)
        # 关键词零命中时退回"最近窗口"，保证自动注入不会因为一次措辞变化
        # 而完全空手；这批候选仍要过统一评分，不相关会被低分淘汰。
        # 只有真的取到兜底行才算 fallback，空表不算。
        if not rows:
            rows = _rows(db, recent_sql, params)
            if rows:
                fallback_used = True
                fallback_sources.add(source_type)
        elif early_sql is not None and len(rows) >= per_source:
            # 命中数打满上限说明"按 end_turn 倒序取前 N"已经截断：长会话里
            # 最早的记忆永远进不了候选池，"很久之前讨论过什么"就必然失败。
            # 这里额外补一批最早窗口，再交给统一评分决定谁进最终结果。
            early = _rows(db, early_sql, params)
            if early:
                seen = {row.get(row_key) for row in rows if row_key}
                rows = rows + [
                    row
                    for row in early
                    if not row_key or row.get(row_key) not in seen
                ]
        return rows

    try:
        if SOURCE_ITEM in resolved:
            rows = _load(
                SOURCE_ITEM,
                _ITEM_SQL,
                _ITEM_RECENT_SQL,
                _ITEM_EARLY_SQL,
                "id",
            )
            source_counts[SOURCE_ITEM] = len(rows)
            candidates.extend(_item_memories(rows))
        if SOURCE_SEGMENT in resolved:
            rows = _load(
                SOURCE_SEGMENT,
                _SEGMENT_SQL,
                _SEGMENT_RECENT_SQL,
                _SEGMENT_EARLY_SQL,
                "segment_index",
            )
            source_counts[SOURCE_SEGMENT] = len(rows)
            candidates.extend(_segment_memories(rows))
        if SOURCE_TOPIC in resolved:
            rows = _load(
                SOURCE_TOPIC,
                _TOPIC_SQL,
                _TOPIC_RECENT_SQL,
                _TOPIC_EARLY_SQL,
                "topic_index",
            )
            source_counts[SOURCE_TOPIC] = len(rows)
            candidates.extend(_topic_memories(rows))
    except Exception as exc:  # 检索失败不能拖垮整轮
        logger.exception("memory retrieval query failed")
        errors.append(type(exc).__name__)
        db = None

    if SOURCE_OVERVIEW in resolved and overview:
        candidates.append(
            RetrievedMemory(
                memory_id="overview",
                source_type=SOURCE_OVERVIEW,
                content=str(overview),
                metadata={"end_turn": int(latest_turn or 0)},
            )
        )
        source_counts[SOURCE_OVERVIEW] = 1

    if SOURCE_HISTORY in resolved and history_loader is not None:
        try:
            history_rows = list(history_loader() or [])
        except Exception as exc:
            logger.exception("history retrieval failed")
            errors.append(type(exc).__name__)
            history_rows = []
        for row in history_rows:
            turn = int(row.get("turn") or 0)
            question = str(row.get("question") or "")
            answer = str(row.get("answer") or "")
            content = f"{question}\n{answer}".strip()
            if not content:
                continue
            candidates.append(
                RetrievedMemory(
                    memory_id=f"turn:{turn}",
                    source_type=SOURCE_HISTORY,
                    content=content,
                    source_refs=(
                        [f"message:{row['message_id']}"]
                        if row.get("message_id")
                        else []
                    ),
                    metadata={"turn": turn, "end_turn": turn},
                )
            )
        source_counts[SOURCE_HISTORY] = len(history_rows)

    if not latest_turn:
        latest_turn = max(
            (
                int(memory.metadata.get("end_turn") or 0)
                for memory in candidates
            ),
            default=0,
        )

    for memory in candidates:
        score_memory(
            memory, spec, latest_turn=latest_turn, weights=weights
        )

    # 结构化条目 → 同源消息的其它条目（只补相关的前 2 条）。
    if expand_sources and SOURCE_ITEM in resolved and db is not None:
        candidates.extend(
            _expand_item_sources(
                db,
                conversation_id=conversation_id,
                tenant_id=tenant_id,
                user_id=user_id,
                items=[
                    memory
                    for memory in candidates
                    if memory.source_type == SOURCE_ITEM
                    and memory.metadata.get("relevance", 0) > 0
                ],
                spec=spec,
                latest_turn=latest_turn,
                weights=weights,
            )
        )

    # L2 → L1：主题命中后只补与 query 相关的那几段，不整主题展开。
    if (
        expand_topics
        and SOURCE_TOPIC in resolved
        and SOURCE_SEGMENT not in resolved
        and db is not None
    ):
        candidates.extend(
            _expand_topic_segments(
                db,
                conversation_id=conversation_id,
                tenant_id=tenant_id,
                user_id=user_id,
                topics=[m for m in candidates if m.source_type == SOURCE_TOPIC],
                spec=spec,
                latest_turn=latest_turn,
                weights=weights,
            )
        )

    total_candidates = len(candidates)
    merged = _merge_and_rank(candidates)
    # 实体零命中：query 明确点名了标的/代码（如 NVDA），但整库没有任何一条
    # 记忆提到它——说明这段历史确实没聊过，不能拿无关条目硬凑。
    entity_miss = False
    if spec.entities:
        matched_entity = any(
            item.metadata.get("entity_match", 0) > 0
            for item in merged
            if item.source_type != SOURCE_OVERVIEW
        )
        if not matched_entity:
            entity_miss = True
            # 不相关条目不能硬凑；但 importance 极高的全局条目（风控约束、
            # 用户硬性口径）跨话题仍然有用，保留极少量作背景。
            background = sorted(
                (
                    item
                    for item in merged
                    if item.source_type != SOURCE_OVERVIEW
                    and (item.importance or 0.0) >= 0.85
                ),
                key=lambda item: (item.importance or 0.0, item.relevance_score),
                reverse=True,
            )[:2]
            for item in background:
                item.metadata["global_background"] = True
            merged = [
                item for item in merged if item.source_type == SOURCE_OVERVIEW
            ] + background
            merged.sort(key=lambda item: item.relevance_score, reverse=True)
    # 相关性硬门槛：只要 query 有信号且存在真正相关的候选，就不再让
    # "最近窗口"兜底条目（relevance=0）挤占名额——高 importance 也不放行。
    # 总览是常驻背景，单独保留。
    if spec.has_signal and not entity_miss:
        relevant = [
            item for item in merged if item.metadata.get("relevance", 0) > 0
        ]
        if relevant:
            merged = [
                item
                for item in merged
                if item.metadata.get("relevance", 0) > 0
                or item.source_type == SOURCE_OVERVIEW
            ]
    selected = merged[:limit]
    stats = {
        "query": spec.raw[:200],
        "mode": mode,
        "source_types": list(resolved),
        "keywords": list(spec.tokens),
        "entities": list(spec.entities),
        "total_candidates": total_candidates,
        "selected_count": len(selected),
        "source_candidate_counts": source_counts,
        "source_hit_counts": _hit_counts(selected),
        "retrieval_latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "token_usage": sum(estimate_tokens(m.content) for m in selected),
        "empty_result": not selected,
        "fallback_used": fallback_used,
        "fallback_sources": sorted(fallback_sources),
        "entity_miss": entity_miss,
        "errors": errors,
    }
    return RetrievalResult(
        memories=selected,
        total_candidates=total_candidates,
        selected_count=len(selected),
        retrieval_stats=stats,
    )


async def aretrieve_memories(*args: Any, **kwargs: Any) -> RetrievalResult:
    """异步包装：给 async 工具用，避免在事件循环里跑同步 SQL。"""
    import asyncio

    return await asyncio.to_thread(retrieve_memories, *args, **kwargs)


def _hit_counts(memories: Sequence[RetrievedMemory]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for memory in memories:
        counts[memory.source_type] = counts.get(memory.source_type, 0) + 1
    return counts


_ITEM_BY_MESSAGE_SQL = text(
    "select id, kind, content, confidence, importance, source_message_id,"
    "       source_run_id, source_turn, source_ref, updated_at"
    "  from conversation_memory_items"
    " where conversation_id = :cid"
    "   and tenant_id = :tid and user_id = :uid"
    "   and status = 'ACTIVE'"
    "   and source_message_id = any(:message_ids)"
    " limit :limit"
)


def _expand_item_sources(
    db: Session,
    *,
    conversation_id: Any,
    tenant_id: Any,
    user_id: Any,
    items: list[RetrievedMemory],
    spec: QuerySpec,
    latest_turn: int,
    weights: RetrievalWeights,
) -> list[RetrievedMemory]:
    """命中的结构化条目 → 同一条来源消息的其它条目。

    一条消息往往同时抽出"事实/结论/口径"，只命中其中一条时补上同源兄弟，
    依据更完整；仍然要过相关性评分，不相关就丢弃（防止整条消息全量拖入）。
    """
    message_ids: list[str] = []
    existing = {memory.memory_id for memory in items}
    for memory in items[:5]:
        message_id = memory.metadata.get("source_message_id")
        if message_id and message_id not in message_ids:
            message_ids.append(str(message_id))
    if not message_ids:
        return []
    try:
        rows = _rows(
            db,
            _ITEM_BY_MESSAGE_SQL,
            {
                "cid": str(conversation_id),
                "tid": str(tenant_id) if tenant_id else None,
                "uid": str(user_id) if user_id else None,
                "message_ids": message_ids,
                "limit": 20,
            },
        )
    except Exception:
        logger.exception("item source expansion failed")
        return []
    expanded: list[RetrievedMemory] = []
    for memory in _item_memories(rows):
        if memory.memory_id in existing:
            continue
        score_memory(memory, spec, latest_turn=latest_turn, weights=weights)
        if memory.metadata.get("relevance", 0) <= 0:
            continue
        memory.metadata["expanded_from"] = "source_message"
        expanded.append(memory)
    expanded.sort(key=lambda item: item.relevance_score, reverse=True)
    return expanded[:2]


def _expand_topic_segments(
    db: Session,
    *,
    conversation_id: Any,
    tenant_id: Any,
    user_id: Any,
    topics: list[RetrievedMemory],
    spec: QuerySpec,
    latest_turn: int,
    weights: RetrievalWeights,
) -> list[RetrievedMemory]:
    """主题命中后挑 1-2 段相关的 L1，不加载整主题。"""
    if not topics:
        return []
    indexes: list[int] = []
    for topic in topics[:3]:
        start = int(topic.metadata.get("start_segment") or 0)
        end = int(topic.metadata.get("end_segment") or start)
        if start <= 0 or end < start:
            continue
        for index in range(start, min(end, start + 9) + 1):
            if index not in indexes:
                indexes.append(index)
    if not indexes:
        return []
    try:
        rows = _rows(
            db,
            _SEGMENT_BY_INDEX_SQL,
            {
                "cid": str(conversation_id),
                "tid": str(tenant_id) if tenant_id else None,
                "uid": str(user_id) if user_id else None,
                "indexes": indexes[:40],
            },
        )
    except Exception:
        logger.exception("topic->segment expansion failed")
        return []
    expanded: list[RetrievedMemory] = []
    for memory in _segment_memories(rows):
        score_memory(memory, spec, latest_turn=latest_turn, weights=weights)
        # 完全不相关的段不进候选，避免主题一命中就把整段历史拖进来。
        if memory.metadata.get("relevance", 0) <= 0:
            continue
        memory.metadata["expanded_from"] = SOURCE_TOPIC
        expanded.append(memory)
    expanded.sort(key=lambda item: item.relevance_score, reverse=True)
    return expanded[:2]


_NORMALIZE_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def _normalize_content(text_value: str) -> str:
    return _NORMALIZE_RE.sub("", str(text_value or "").lower())[:400]


def _merge_and_rank(
    candidates: Iterable[RetrievedMemory],
) -> list[RetrievedMemory]:
    """按 id 去重、按内容去近重复，再按统一分数排序。"""
    by_id: dict[str, RetrievedMemory] = {}
    for memory in candidates:
        existing = by_id.get(memory.memory_id)
        if existing is None or memory.relevance_score > existing.relevance_score:
            if existing is not None:
                memory.metadata.setdefault(
                    "related", []
                ).extend(existing.metadata.get("related") or [])
            by_id[memory.memory_id] = memory

    by_content: dict[str, RetrievedMemory] = {}
    for memory in by_id.values():
        key = _normalize_content(memory.content)
        if not key:
            continue
        existing = by_content.get(key)
        if existing is None or memory.relevance_score > existing.relevance_score:
            if existing is not None:
                memory.metadata.setdefault("related", []).append(
                    existing.memory_id
                )
                memory.metadata.setdefault("related_sources", []).append(
                    existing.source_type
                )
            by_content[key] = memory

    ranked = sorted(
        by_content.values(),
        key=lambda item: (item.relevance_score, item.memory_id),
        reverse=True,
    )
    return ranked

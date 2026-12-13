"""记忆抽取：一轮对话 → 若干条值得长期保留的事实。

这里不再做任何字符串规则过滤。原来那套「含'我'且有'偏好'词才算有价值」
的判断有两个毛病：一是漏（用户用陈述句表达偏好就全丢），二是错（"你刚才说的
第二点"被当成可抽取内容）。要判断"这段话有没有长期价值"，是语义判断，
交给模型。

抽取范围也从「只抽用户」扩到「用户 + 助手」：只存用户的话，
"你上次说毛利率不适合当因子，为什么"这类问题就永远无法核验。

抽取失败一律返回空列表——宁可不写，也不写脏数据。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Iterable, Mapping

logger = logging.getLogger(__name__)

VALID_KINDS = ("profile", "viewpoint", "fact", "episode")
VALID_SOURCES = (
    "user_explicit",
    "user_inferred",
    "agent_generated",
    "external_source",
)
VIEWPOINT_DIMENSIONS = ("fundamental", "valuation", "buy_intent", "horizon", "risk")
_SENTIMENTS = ("bullish", "bearish", "neutral")

EXTRACT_SYSTEM_PROMPT = """你是投资记忆抽取器。从这一轮对话中抽取值得长期保留的信息。

【用户说的】全部抽取：偏好、判断、自述事实、研究结论。

【助手说的】只抽满足「跨会话仍然有效」的：
  ✅ 分析框架、判断逻辑、结论、选定的数据口径
  ❌ 具体数字（会过期，应现查）、工具调用过程、客套、重复用户的话

每条标注 source：
  user_explicit    用户明确表达的
  agent_generated  助手产出、跨会话仍然有效的

content 必须带主语，写清是谁的观点：
  ✅「用户认为消费电子估值偏高」
  ✅「助手提出毛利率不适合单独作为因子」
  ❌「消费电子估值偏高」

可用的 kind：
- profile：用户稳定的投资偏好/约束（关注行业、期限、风险偏好、分析习惯）。
  这一条只允许 user_explicit，助手说的话不能写进用户画像。
- viewpoint：对某个标的或主题的判断（方向、维度、时间范围）
- fact：将来仍有参考价值的事实（自述持仓、约束条件）；行情与财报数字不要抽
- episode：一次研究的结论与待跟踪项

viewpoint 必须给出 dimension，取值：fundamental（基本面）/ valuation（估值）/
buy_intent（买不买）/ horizon（周期）/ risk（风险）。

每条都要给 topic：它是"这件事叫什么"的锚点，决定新的一条能否取代旧的。
  个股写代码（NVDA / 300866.SZ），主题写短名词（光模块 / 消费电子），
  用户自己的筛选口径写「筛选条件」这类固定叫法。
  profile 的 topic 固定写「投资画像」，并给 dimension，取值：
  risk（风险偏好）/ horizon（持有周期）/ style（风格：价值/成长/红利）/
  sector（行业偏好）/ other。同一 dimension 的后说取代先说——
  用户改口"现在更看重科技成长"时，要能和之前的"高股息"落在同一个桶里。

不值得保存的返回空数组：概念解释、寒暄、纯数据查询。

写之前先问一句：这条下次会话还能不能现查？
  行情、财报数字、当日涨跌、当天新闻——都能现查，不写。
  用户的条件、判断、偏好，以及这一轮得出的结论——不写就消失了，要写。

优先级：用户的话优先占位，总数不超过 5 条；用户已占满则助手不抽。

只输出 JSON 数组，不要解释。元素格式：
{"kind":"viewpoint","content":"一句话事实描述","source":"user_explicit","importance":0.0-1.0,
 "reason":"为什么值得记（半句，写清依据）",
 "metadata":{"topic":"NVDA","dimension":"valuation","sentiment":"bullish|bearish|neutral",
 "ticker":"NVDA","time_horizon":"2Y","period":"2026Q3","theme":"AI算力"}}
没有对应字段就省略。用户一句话里如果包含多个不同维度的判断（例如「长期看好 + 当前
估值太高」），必须按维度拆成多条分别输出，不要合并，也不要只保留其中一条。
"""

_METADATA_KEYS = {
    "topic", "ticker", "entity", "theme", "dimension", "sentiment",
    "time_horizon", "period", "report_period", "source_url",
}
PROFILE_DIMENSIONS = ("risk", "horizon", "style", "sector", "other")
PROFILE_TOPIC = "投资画像"
_DEFAULT_IMPORTANCE = {"profile": 0.7, "viewpoint": 0.8, "fact": 0.6, "episode": 0.55}
_MAX_CONTENT_CHARS = 300
_AGENT_PREFIXES = ("助手", "Agent", "模型")


def _strip_code_fence(text: str) -> str:
    value = text.strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    return value.strip()


def parse_extraction(raw: str, *, max_items: int = 5) -> list[dict[str, Any]]:
    """把模型输出收成合法候选；任何解析问题都退化成空列表。"""
    if not raw or not raw.strip():
        return []
    body = _strip_code_fence(raw)
    start, end = body.find("["), body.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        items = json.loads(body[start : end + 1])
    except json.JSONDecodeError:
        logger.warning("memory extract: JSON 解析失败 %r", raw[:120])
        return []
    if not isinstance(items, list):
        return []

    out: list[dict[str, Any]] = []
    for item in items:
        cleaned = _clean_item(item)
        if cleaned is not None:
            out.append(cleaned)
        if len(out) >= max_items:
            break
    return out


def _clean_item(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, Mapping):
        return None
    kind = str(item.get("kind") or "").strip().lower()
    if kind not in VALID_KINDS:
        return None

    content = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
    if len(content) < 4:
        return None

    source = str(item.get("source") or "user_explicit").strip().lower()
    if source not in VALID_SOURCES:
        source = "user_explicit"

    # 助手观点必须自带主语。不补的话，检索出来会被模型当成用户自己的判断，
    # 这正是"AI 观点污染用户画像"的入口。
    if source == "agent_generated" and not content.startswith(_AGENT_PREFIXES):
        content = f"助手提出：{content}"
    # 用户画像只能来自用户自述，助手产出直接丢
    if kind == "profile" and source != "user_explicit":
        return None

    if len(content) > _MAX_CONTENT_CHARS:
        content = content[: _MAX_CONTENT_CHARS] + "…"

    try:
        importance = float(item.get("importance"))
    except (TypeError, ValueError):
        importance = _DEFAULT_IMPORTANCE.get(kind, 0.5)
    importance = max(0.0, min(1.0, importance))

    raw_meta = item.get("metadata")
    metadata: dict[str, Any] = {}
    if isinstance(raw_meta, Mapping):
        for key, value in raw_meta.items():
            if key not in _METADATA_KEYS or value in (None, "", []):
                continue
            metadata[key] = value
    if kind == "viewpoint":
        dimension = str(metadata.get("dimension") or "").strip().lower()
        metadata["dimension"] = (
            dimension if dimension in VIEWPOINT_DIMENSIONS else "fundamental"
        )
        sentiment = str(metadata.get("sentiment") or "").strip().lower()
        if sentiment not in _SENTIMENTS:
            metadata.pop("sentiment", None)
    elif kind == "profile":
        # 画像在整个记忆里只有一个桶，靠 dimension 分维度。
        # 这是键归一（同代码类自动大写），不是语义判断：模型忘了给 topic，
        # 也不能让它变成"每次都追加一条新的偏好"，否则旧偏好永远不失效。
        metadata["topic"] = PROFILE_TOPIC
        dimension = str(metadata.get("dimension") or "").strip().lower()
        metadata["dimension"] = dimension if dimension in PROFILE_DIMENSIONS else "other"

    return {
        "kind": kind,
        "content": content,
        "importance": round(importance, 3),
        # 判定的依据：dreaming 对照原文时靠它判断这条是否还成立
        "reason": re.sub(r"\s+", " ", str(item.get("reason") or "")).strip()[:120],
        "metadata": metadata,
        "source": source,
    }


def build_messages(
    question: str,
    answer: str,
    *,
    max_answer_chars: int = 2000,
) -> list[dict[str, str]]:
    """抽取器的输入契约：只给用户原话与最终答案，不带 AgentScope 消息对象。"""
    user_block = (question or "").strip()[:2000]
    answer_block = (answer or "").strip()[:max_answer_chars]
    return [
        {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"【用户本轮原话】\n{user_block}\n\n"
                f"【助手本轮回答】\n{answer_block}"
            ),
        },
    ]


async def extract_memories(
    llm: Any,
    question: str,
    answer: str,
    *,
    max_items: int = 5,
    timeout: float = 25.0,
    complete: Any | None = None,
) -> list[dict[str, Any]]:
    """调用模型做结构化抽取；失败返回空列表。

    不做任何前置规则过滤——"这一轮有没有值得记的东西"是语义判断，
    由模型在同一个调用里回答（返回空数组即无需写入）。
    """
    if not (question or "").strip() and not (answer or "").strip():
        return []
    if max_items <= 0:
        return []

    caller = complete or getattr(llm, "complete", None)
    if caller is None:
        return []
    messages = build_messages(question, answer)
    try:
        result = await asyncio.to_thread(
            caller,
            messages,
            purpose="memory_extract",
            max_tokens=800,
            temperature=0.0,
            timeout=timeout,
            max_attempts=1,
        )
    except TypeError:
        # 兼容只接受 messages 的注入实现
        try:
            result = await asyncio.to_thread(caller, messages)
        except Exception as exc:  # noqa: BLE001
            logger.warning("memory extract 调用失败: %s", exc)
            return []
    except Exception as exc:  # noqa: BLE001
        logger.warning("memory extract 调用失败: %s", exc)
        return []

    content = getattr(result, "content", result)
    return parse_extraction(str(content or ""), max_items=max_items)


def summarize_candidates(candidates: Iterable[Mapping[str, Any]]) -> str:
    """日志用：``viewpoint:NVDA`` 这种短标签，不打印正文。"""
    parts = []
    for item in candidates:
        entity = (item.get("metadata") or {}).get("ticker") or ""
        source = str(item.get("source") or "")
        label = f"{item.get('kind')}:{entity}" if entity else str(item.get("kind"))
        if source:
            label = f"{label}/{source}"
        parts.append(label)
    return ",".join(parts)
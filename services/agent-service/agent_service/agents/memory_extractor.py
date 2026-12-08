"""记忆抽取：先规则过滤，再异步 LLM 结构化抽取。

这一步替代原来的「问答原文直接落库」。分两阶段是刻意的：

1. **规则过滤**：绝大多数轮次根本没有记忆价值（概念解释、追问、闲聊），
   先用廉价的字符串规则挡掉，避免每轮都烧一次模型调用。
2. **LLM 抽取**：只对通过过滤的对话做结构化抽取，产出
   ``{kind, content, metadata, importance}``，明确区分用户表达与模型观点。

抽取失败一律返回空列表——宁可不写，也不写脏数据。记忆写入发生在回答之后，
不占用户等待时间。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Iterable, Mapping

logger = logging.getLogger(__name__)

VALID_KINDS = ("profile", "viewpoint", "fact", "episode")
VIEWPOINT_DIMENSIONS = ("fundamental", "valuation", "buy_intent", "horizon", "risk")
_SENTIMENTS = ("bullish", "bearish", "neutral")

# 追问、指代、要求复述：不产生新信息
_SKIP_PATTERNS = re.compile(
    r"刚才|刚刚|上面|上一条|前一条|你说|你说的|第二点|第三点|什么意思|啥意思|"
    r"再说一遍|重复一下|继续|接着说|翻译一下|总结一下|展开说说"
)
# 纯知识问句的开头
_KNOWLEDGE_STARTS = (
    "什么是", "啥是", "什么叫", "是什么", "怎么算", "如何计算", "怎么计算",
    "怎么理解", "如何理解", "有什么区别", "有何区别", "解释一下", "介绍一下",
    "什么原理", "原理是",
)
_FIRST_PERSON = ("我", "自己", "咱")
_PREFERENCE_MARKERS = (
    "偏好", "习惯", "喜欢", "不喜欢", "关注", "看好", "看空", "看多", "觉得",
    "认为", "打算", "计划", "以后", "之后", "长期", "短线", "中线", "仓位",
    "风险承受", "优先", "只做", "一般不", "通常", "策略是", "标准是", "原则",
)
_MEMORY_REQUESTS = ("记住", "记一下", "别忘", "帮我记")
# 「以后 / 之后」这类长期指令本身就是给未来立规矩，不必带「我」
_LONG_TERM_DIRECTIVES = ("以后", "之后", "从现在起", "接下来都", "一律", "长期来看我")

_MIN_QUESTION_CHARS = 6
_TICKER_6 = re.compile(r"(?<!\d)(\d{6})(?!\d)")
_VIEWPOINT_HINTS = ("看法", "观点", "怎么想", "看好", "看空", "判断", "怎么看", "如何看", "怎么样")
_PROFILE_HINTS = ("偏好", "习惯", "风格", "原则", "标准", "承受", "仓位")

EXTRACT_SYSTEM_PROMPT = """你是投资记忆抽取器。判断这一轮对话里**用户**表达了哪些值得长期记住的信息。

只抽用户说的，不抽助手说的。助手给出的分析、结论、数据都不算用户记忆。

可用的 kind：
- profile：用户稳定的投资偏好/约束（关注行业、期限、风险偏好、分析习惯）
- viewpoint：用户对某个标的或主题的判断（方向、维度、时间范围）
- fact：用户提到的、将来仍有参考价值的事实（自述持仓、约束条件）；行情与财报数字不要抽
- episode：用户做过的一次研究的结论与待跟踪项

viewpoint 必须给出 dimension，取值：fundamental（基本面）/ valuation（估值）/ buy_intent（买不买）/ horizon（周期）/ risk（风险）。

不值得保存的内容返回空数组：概念解释、寒暄、追问、纯数据查询、助手观点。

只输出 JSON 数组，不要解释。元素格式：
{"kind":"viewpoint","content":"一句话事实描述","importance":0.0-1.0,
 "metadata":{"ticker":"NVDA","dimension":"valuation","sentiment":"bullish|bearish|neutral",
 "time_horizon":"2Y","period":"2026Q3","theme":"AI算力"}}
没有对应字段就省略；最多 3 条。content 必须自带主语和标的名称（写「用户认为英伟达当前估值偏高」，不要写「觉得估值太高」），因为它会被单独检索出来注入，脱离上下文。
用户一句话里如果包含多个不同维度的判断（例如「长期看好 + 当前估值太高」），必须按维度拆成多条分别输出，不要合并成一条，也不要只保留其中一条。
"""

_METADATA_KEYS = {
    "ticker", "entity", "theme", "dimension", "sentiment",
    "time_horizon", "period", "report_period", "source_url",
}
_DEFAULT_IMPORTANCE = {"profile": 0.7, "viewpoint": 0.8, "fact": 0.6, "episode": 0.55}
_MAX_CONTENT_CHARS = 300


def worth_extracting(question: str) -> bool:
    """规则阶段：这一轮是否有潜在记忆价值。"""
    text = (question or "").strip()
    if len(text) < _MIN_QUESTION_CHARS:
        return False
    if _SKIP_PATTERNS.search(text):
        return False

    has_first_person = any(marker in text for marker in _FIRST_PERSON)
    has_directive = any(marker in text for marker in _LONG_TERM_DIRECTIVES)
    has_preference = any(marker in text for marker in _PREFERENCE_MARKERS)
    asks_to_remember = any(marker in text for marker in _MEMORY_REQUESTS)

    if asks_to_remember:
        return True
    if text.startswith(_KNOWLEDGE_STARTS) and not has_first_person:
        return False
    return (has_first_person or has_directive) and has_preference


def query_hints(question: str) -> dict[str, Any]:
    """检索侧的结构化提示：类型与六位代码。

    只从问题里拿**确定性高**的信号（A 股六位代码），拿不准就不加过滤，
    避免一次误判把该召回的记忆全挡掉。
    """
    text = (question or "").strip()
    hints: dict[str, Any] = {}
    match = _TICKER_6.search(text)
    if match:
        hints["ticker"] = match.group(1)
    if any(word in text for word in _VIEWPOINT_HINTS):
        hints["kinds"] = ["viewpoint"]
    elif any(word in text for word in _PROFILE_HINTS):
        hints["kinds"] = ["profile"]
    return hints


def _strip_code_fence(text: str) -> str:
    value = text.strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    return value.strip()


def parse_extraction(raw: str, *, max_items: int = 3) -> list[dict[str, Any]]:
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
    if content.startswith(("助手", "Assistant", "Agent", "模型")):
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

    return {
        "kind": kind,
        "content": content,
        "importance": round(importance, 3),
        "metadata": metadata,
        "source": "user_explicit",
    }


def build_messages(question: str, answer: str, *, max_answer_chars: int = 1500) -> list[dict[str, str]]:
    """抽取器的输入契约：只给用户原话与最终答案，不带 AgentScope 消息对象。"""
    user_block = (question or "").strip()[:2000]
    answer_block = (answer or "").strip()[:max_answer_chars]
    return [
        {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"【用户本轮原话】\n{user_block}\n\n【助手回答（仅供参考，不要抽取）】\n{answer_block}",
        },
    ]


async def extract_memories(
    llm: Any,
    question: str,
    answer: str,
    *,
    max_items: int = 3,
    timeout: float = 25.0,
    complete: Any | None = None,
) -> list[dict[str, Any]]:
    """调用模型做结构化抽取；失败返回空列表。

    ``complete`` 可注入（测试用），默认走 ``LlmClient.complete``（同步，放线程里跑）。
    """
    if not worth_extracting(question):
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
            max_tokens=600,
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
        parts.append(f"{item.get('kind')}:{entity}" if entity else str(item.get("kind")))
    return ",".join(parts)

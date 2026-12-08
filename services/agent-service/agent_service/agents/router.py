"""三档路由：这个问题的答案该用哪种形态去取。

分档不是按"简单/复杂"，而是按**一次能不能取全**：

- ``answer_only``：不需要任何外部数据，问题本身就是概念、机制、常识。
- ``single_hop``：一次工具调用能取全（单标的单指标、单条公告、一次检索）。
- ``agent_loop``：取不全——要多标的对比、要计算、要产出文件、要顺着因果往下追。

判定原则：**不确定就往上走**。两个方向的代价不对称——该 loop 却直答是幻觉，
该直答却 loop 只是多花二十秒。所以规则命中即短路；直答需要**正向证据**
（问定义、问算法、问区别，或纯寒暄），规则全不命中时落到 agent_loop，
而不是默认直答。直答之后还有一道数值兜底（见 ``contains_numeric_claim``）。

注意指标词（"市盈率"）只说明**话题**，不说明**要不要数**。"市盈率TTM是什么"
和"三未信安市盈率多少"必须分开，靠的是实体、时间、量化、动作四类信号。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent_service.agents.tool_hint import (
    fallback_candidates,
    hint_for,
    matched_metrics,
)

ANSWER_ONLY = "answer_only"
SINGLE_HOP = "single_hop"
AGENT_LOOP = "agent_loop"

KINDS = (ANSWER_ONLY, SINGLE_HOP, AGENT_LOOP)


@dataclass(frozen=True)
class Route:
    kind: str
    reason: str
    metrics: tuple[str, ...] = ()
    hints: tuple[str, ...] = ()

    @property
    def is_fast(self) -> bool:
        return self.kind in {ANSWER_ONLY, SINGLE_HOP}


# 要交付物
_PRODUCT_WORDS = (
    "excel",
    "xlsx",
    "csv",
    "表格",
    "ppt",
    "幻灯片",
    "报告",
    "底稿",
    "图表",
    "画个图",
    "生成文档",
    "写份",
    "写一份",
    "整理成",
)

# 要算。"dcf""折现"不在此列：「DCF 和相对估值的区别」是概念题，
# 只有"帮我做/测算/回测"这类动作才说明要真算一遍。
_CALC_WORDS = (
    "回测",
    "测算",
    "估值模型",
    "年化",
    "区间收益",
    "复利",
    "敏感性",
    "拆解到",
    "计算",
    "算一下",
    "假设",
    "情景",
)

# 多标的
_COMPARE_WORDS = ("对比", "比较", "优于", "孰优", "哪个好", "哪个更", "分别", "两者", "和谁")
# 多跳因果
_MULTIHOP_WORDS = (
    "为什么",
    "为何",
    "影响路径",
    "传导",
    "怎么拆",
    "如何拆",
    "意味着",
    "推演",
    "后面会怎样",
    "会怎么走",
    "逻辑是什么",
    "底层逻辑",
    "瓶颈",
    "谁受益",
)

# 四类"要数"信号中的三类（实体识别单独做）
_TIME_SIGNALS = ("今天", "今日", "昨天", "本周", "上周", "最新", "现在", "当前", "实时", "盘中")
_QUANT_SIGNALS = ("多少", "几倍", "几个", "几个点", "是多少", "有多高", "高不高", "低不低")
_ACTION_SIGNALS = (
    "查一下",
    "查查",
    "帮我查",
    "给我查",
    "看看",
    "拉一下",
    "拉个",
    "有没有",
    "列出",
    "整理一下",
)
# 无指标词但明显要"查一遍"的问题
_SEARCH_SIGNALS = (
    "有哪些",
    "都有什么",
    "哪些型号",
    "型号",
    "名单",
    "盘点",
    "哪些公司",
    "哪几家",
    "多少种",
)

_ENTITY_QUERY = (
    "怎么样",
    "如何看",
    "基本面",
    "主营业务",
    "做什么",
    "什么公司",
    "值不值得",
    "能不能买",
    "什么情况",
    "最近如何",
)

# 明确的"知识问题"：问定义、问算法、问区别。这类问题直答是安全的。
# 反过来"没有取数信号"不等于知识问题——「最近半导体行业怎么看」两者都不命中，
# 但它要外部信息，必须往上走。
_KNOWLEDGE_SIGNALS = (
    "是什么",
    "什么是",
    "是什么意思",
    "指什么",
    "含义",
    "定义",
    "怎么理解",
    "如何理解",
    "怎么算",
    "如何计算",
    "计算公式",
    "公式",
    "区别",
    "差别",
    "差异",
    "原理",
    "机制",
    "概念",
    "术语",
    "介绍一下",
    "解释一下",
    "是什么意思",
    "怎么用",
    "如何用",
)

# 寒暄：短、无实体、无指标。不值得为它起一次 loop。
_SMALLTALK = (
    "你好",
    "您好",
    "hi",
    "hello",
    "在吗",
    "谢谢",
    "感谢",
    "收到",
    "早上好",
    "晚上好",
)

_TICKER_STOP = {
    "PE", "PB", "PS", "ROE", "ROA", "EPS", "ETF", "AI", "IPO", "CPI", "PPI",
    "GDP", "DCF", "NAV", "TTM", "YOY", "QOQ", "CEO", "CFO", "MCP", "API",
}

_A_SHARE_CODE = re.compile(r"(?<!\d)(60|68|00|30|43|83|87)\d{4}(?!\d)")
_HK_CODE = re.compile(r"(?<!\d)0\d{4}(?!\d)")
_TICKER = re.compile(r"(?<![A-Za-z])[A-Z]{1,5}(?![A-Za-z])")
_CN_NAME = re.compile(
    r"[\u4e00-\u9fa5]{2,6}(?:股份|集团|科技|银行|药业|能源|控股|资本|证券|电子|"
    r"医药|新材|材料|半导体|光电|通信|汽车|地产|电力|环保|传媒|软件|数据|智能)"
)
_CN_TWO_CHAR_FIRM = re.compile(r"[\u4e00-\u9fa5]{2}(?=的(?:股价|市盈率|公告|财报|股东|芯片|产品))")
# 「三未信安怎么样」「国盾量子如何」——公司名后面直接跟评价性谓词，
# 不带"股份/科技"后缀，靠上面的后缀词识别不到。
_NAME_BEFORE_QUERY = re.compile(
    r"[\u4e00-\u9fa5]{2,5}(?=怎么样|如何看|如何|的基本面|值不值得|能不能买)"
)


def _entities(text: str) -> set[str]:
    """粗粒度实体识别：代码 / 全大写 ticker / 中文公司名后缀。"""

    found: set[str] = set()
    for pattern in (_A_SHARE_CODE, _HK_CODE):
        found.update(m.group(0) for m in pattern.finditer(text))
    for match in _TICKER.finditer(text):
        token = match.group(0)
        if token not in _TICKER_STOP:
            found.add(token)
    found.update(m.group(0) for m in _CN_NAME.finditer(text))
    found.update(m.group(0) for m in _CN_TWO_CHAR_FIRM.finditer(text))
    found.update(m.group(0) for m in _NAME_BEFORE_QUERY.finditer(text))
    return found


def _is_smalltalk(text: str) -> bool:
    """短句寒暄：去标点后不超过 8 个字，且整体是一句问候/应答。"""

    stripped = re.sub(r"[\s，。！？,.!?~～]+", "", text or "").lower()
    if not stripped or len(stripped) > 8:
        return False
    return any(stripped.startswith(word) or stripped == word for word in _SMALLTALK)


def _hit(text: str, words: tuple[str, ...]) -> str | None:
    for word in words:
        if word in text:
            return word
    return None


def primary_entity(question: str) -> str:
    """抽一个最可能被工具接受的标的：代码优先，其次是中文公司名，最后 ticker。

    抽不到返回空串——调用方要按"没抽到"处理，不能拿整句问题当代码塞。
    """

    text = question or ""
    for pattern in (_A_SHARE_CODE, _HK_CODE):
        match = pattern.search(text)
        if match:
            return match.group(0)
    match = _CN_NAME.search(text)
    if match:
        return match.group(0)
    match = _NAME_BEFORE_QUERY.search(text)
    if match:
        return match.group(0)
    match = _CN_TWO_CHAR_FIRM.search(text)
    if match:
        return match.group(0)
    for match in _TICKER.finditer(text):
        token = match.group(0)
        if token not in _TICKER_STOP:
            return token
    return ""


def classify(question: str, *, allowed_tools: list[str] | None = None) -> Route:
    """规则路由。不调模型，无 IO，可重复调用。"""

    text = (question or "").strip()
    low = text.lower()
    if not text:
        return Route(ANSWER_ONLY, "empty_question")

    hit = _hit(low, _PRODUCT_WORDS)
    if hit:
        return Route(AGENT_LOOP, f"needs_product:{hit}")

    hit = _hit(low, _CALC_WORDS)
    if hit:
        return Route(AGENT_LOOP, f"needs_computation:{hit}")

    # 「对比」本身就是多步信号：要两份数据、要横向摆在一起判断，
    # 一次取数取不全。不依赖实体计数——实体识别对不带后缀的公司名不可靠。
    if _hit(low, _COMPARE_WORDS):
        return Route(AGENT_LOOP, f"compare:{_hit(low, _COMPARE_WORDS)}")

    hit = _hit(low, _MULTIHOP_WORDS)
    if hit:
        return Route(AGENT_LOOP, f"multihop:{hit}")

    metrics = matched_metrics(text)
    entity_count = len(_entities(text))
    time_hit = _hit(low, _TIME_SIGNALS)
    quant_hit = _hit(low, _QUANT_SIGNALS)
    action_hit = _hit(low, _ACTION_SIGNALS)
    search_hit = _hit(low, _SEARCH_SIGNALS)

    wants_data = bool(entity_count or time_hit or quant_hit or action_hit or search_hit)
    hints = hint_for(text, allowed_tools or []) if allowed_tools else []

    if metrics and wants_data:
        return Route(
            SINGLE_HOP,
            f"metric:{','.join(spec.key for spec in metrics)}"
            + (f";entity:{entity_count}" if entity_count else "")
            + (f";time:{time_hit}" if time_hit else "")
            + (f";quant:{quant_hit}" if quant_hit else "")
            + (f";action:{action_hit}" if action_hit else ""),
            tuple(spec.key for spec in metrics),
            tuple(hints),
        )

    if metrics:
        # 只有指标词、没有任何取数信号，是在问概念（"市盈率是怎么算的"）。
        return Route(ANSWER_ONLY, f"concept:{','.join(spec.key for spec in metrics)}")

    hit = _hit(low, _ENTITY_QUERY)
    if hit and entity_count >= 1:
        return Route(SINGLE_HOP, f"entity_query:{hit}", (), tuple(hints))

    if search_hit:
        candidates = tuple(fallback_candidates(allowed_tools or []))
        return Route(SINGLE_HOP, f"needs_lookup:{search_hit}", (), candidates)

    if action_hit and entity_count >= 1:
        return Route(SINGLE_HOP, f"action:{action_hit}", (), tuple(hints))

    # 明确的"在讲概念"才算直答。判据是正向的：问定义、问算法、问区别。
    # 仅凭"没有取数信号"就判直答是另一回事——「最近半导体行业怎么看」
    # 也没有指标词，但它要外部信息，直答只能靠记忆编。
    hit = _hit(low, _KNOWLEDGE_SIGNALS)
    if hit:
        return Route(ANSWER_ONLY, f"concept_word:{hit}")

    if _is_smalltalk(text):
        return Route(ANSWER_ONLY, "smalltalk")

    # 兜底：规则不认识 → 往上走。
    # 两个方向的代价不对称——该 loop 却直答是幻觉，该直答却 loop 只是多花二十秒。
    return Route(AGENT_LOOP, "uncertain:no_rule_match")


# ---------- 直答兜底 ----------
# answer_only 承诺"不编数字"。模型仍可能顺手写出 'PE 20 倍'、'营收 79.87 亿'，
# 这类断言没有证据支撑，一旦出现就整条降级重跑，不给它辩解的机会。
_NUMERIC_CLAIM = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|亿|万|元|港元|美元|倍|个百分点|bp|BP)"
    r"|\d{2,}(?:\.\d+)?\s*(?:元|股)"
)


def contains_numeric_claim(answer: str) -> bool:
    """正文里是否出现了带单位的数值断言。"""

    return _NUMERIC_CLAIM.search(answer or "") is not None

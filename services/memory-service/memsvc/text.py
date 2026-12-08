# -*- coding: utf-8 -*-
"""关键词侧的分词与清洗。

中文没有空格，PostgreSQL 自带的 ``simple`` / ``english`` 配置切不开中文，
``zhparser`` / ``pg_bigm`` 在当前库里未必可用。这里的取舍是：

- 英文词、股票代码、数字串直接作为词元（投研场景的高价值精确匹配）；
- 中文按双字切片，去掉「我/的/了/是」这类高频双字；
- 词元数量封顶，避免一条长问题拼出几十个 ILIKE 条件。

切片只是「够用的关键词召回」，不是分词器；它的目标是把 NVDA / 688981 / 先进封装
这类专有名词捞回来，语义部分交给向量侧。
"""
from __future__ import annotations

import re

# 中文双字停用表：只保留真正会污染召回的，不追求完整切词词典。
_CJK_STOP_BIGRAMS = {
    "我的", "我们", "你是", "的是", "了吗", "什么", "怎么", "这个", "那个",
    "一个", "可以", "没有", "就是", "不是", "还是", "以及", "因为", "所以",
    "现在", "然后", "如果", "但是", "已经", "应该", "觉得", "认为", "一下",
    "这些", "那些", "时候", "目前", "最近", "比较", "非常", "有点", "一点",
    "之前", "以后", "现在", "请问", "帮我", "麻烦", "谢谢",
}

_ASCII_TERM = re.compile(r"[A-Za-z][A-Za-z0-9\.\-_]{1,19}")
_NUMERIC_TERM = re.compile(r"\d{5,6}")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]{2,}")

# 含助词/代词的二字切片几乎不可能是专有名词，直接丢掉，
# 否则「中芯国际的先进封装」会被切成 际的/的先 挤掉真正的关键词。
_CJK_STOP_CHARS = set("的了是吗呢吧啊我你他她它在和与就都也很还个这那些么")

MAX_TERMS = 8


def keyword_terms(query: str, *, max_terms: int = MAX_TERMS) -> list[str]:
    """把一句中文问题拆成可用于 ILIKE 的词元，顺序保持出现先后。"""
    text = (query or "").strip()
    if not text:
        return []

    terms: list[str] = []
    seen: set[str] = set()

    def push(term: str) -> None:
        key = term.lower()
        if key in seen:
            return
        seen.add(key)
        terms.append(term)

    for match in _NUMERIC_TERM.finditer(text):
        push(match.group(0))
    for match in _ASCII_TERM.finditer(text):
        token = match.group(0)
        # 纯数字的代码已经被上面的正则收走，这里只保留带字母的
        if token.strip(".-_") and any(ch.isalpha() for ch in token):
            push(token)

    for run in _CJK_RUN.findall(text):
        for i in range(len(run) - 1):
            bigram = run[i : i + 2]
            if bigram in _CJK_STOP_BIGRAMS:
                continue
            if _CJK_STOP_CHARS & set(bigram):
                continue
            push(bigram)
            if len(terms) >= max_terms * 3:
                break

    return terms[:max_terms]


def like_patterns(terms: list[str]) -> list[str]:
    """词元转 ILIKE 模式，转义 % 与 _ 避免用户输入被当成通配符。"""
    out: list[str] = []
    for term in terms:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        out.append(f"%{escaped}%")
    return out

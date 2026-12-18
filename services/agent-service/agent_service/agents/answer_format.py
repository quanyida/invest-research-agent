from __future__ import annotations

import re

SECTION_LABELS = ('结论', '依据', '关键数据', '待确认')
LEGACY_SECTION_LABELS = ('结论', '关键数字', '正文', '边界')


def _section_pattern(label: str) -> re.Pattern[str]:
    return re.compile(
        rf'(?m)^[ \t]*(?:#{{1,6}}[ \t]*)?(?:\*\*)?{re.escape(label)}(?:\*\*)?'
        rf'[ \t]*(?:[:：][ \t]*(?:\*\*)?|$)'
    )


SECTION_PATTERNS = tuple(_section_pattern(label) for label in SECTION_LABELS)
LEGACY_SECTION_PATTERNS = tuple(_section_pattern(label) for label in LEGACY_SECTION_LABELS)
FORMAT_CONTRACT = '结论：/依据：/关键数据：/待确认：'

SECTION_RULES = '''【输出】
- 用 Markdown 写：小标题用 `## `，要点用 `- `，关键数字和判断用 **加粗**，段落之间空一行；需要对比时可使用 Markdown 表格。
- 结构自己定：短问题直接几段话，需要分段时才加小标题，不要硬凑固定小节。
- 指标/事实类问题 400 字以内；公司研究、行业研究、业绩点评 1200 字以内。
- 不写没有内容支撑的过渡句和总结；区分调用失败和检索未命中，不要凑长度。
- 答完就停：不要用“如需…”“需要我…吗”这类邀请追问的句子收尾。'''


def section_spans(
    text: str,
    patterns: tuple[re.Pattern[str], ...] = SECTION_PATTERNS,
) -> list[tuple[int, int, int]] | None:
    value = text or ''
    found: list[tuple[int, re.Match[str]]] = []
    for index, pattern in enumerate(patterns):
        match = pattern.search(value)
        if match is None:
            return None
        found.append((index, match))
    found.sort(key=lambda item: item[1].start())
    spans: list[tuple[int, int, int]] = []
    for position, (index, match) in enumerate(found):
        end = found[position + 1][1].start() if position + 1 < len(found) else len(value)
        spans.append((index, match.end(), end))
    return spans


def has_all_sections(
    text: str,
    patterns: tuple[re.Pattern[str], ...] = SECTION_PATTERNS,
) -> bool:
    return section_spans(text, patterns) is not None


def section_body(
    text: str,
    index: int,
    patterns: tuple[re.Pattern[str], ...] = SECTION_PATTERNS,
) -> str | None:
    spans = section_spans(text, patterns)
    if spans is None:
        return None
    value = text or ''
    for found_index, start, end in spans:
        if found_index == index:
            return value[start:end]
    return None


def answer_is_complete(text: str) -> bool:
    value = (text or "").strip()
    return bool(value) and not value.endswith(("，", "、", "：", "[", "（", "("))

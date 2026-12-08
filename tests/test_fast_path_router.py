"""快路路由与直答兜底的纯函数测试。

这些用例覆盖的是"分档判错"的直接后果：该取数却被当概念回答 → 幻觉；
该直答却被送进 loop → 白等二十秒。所以每条断言都对应一个真实的误判风险。
"""
from __future__ import annotations

import pytest

from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.router import (
    AGENT_LOOP,
    ANSWER_ONLY,
    SINGLE_HOP,
    classify,
    contains_numeric_claim,
    primary_entity,
)
from agent_service.agents.tool_hint import fallback_candidates, hint_for


@pytest.mark.parametrize(
    ("question", "kind"),
    [
        # 概念/机制：不该碰工具
        ("市盈率TTM是什么", ANSWER_ONLY),
        ("ROE是怎么算的", ANSWER_ONLY),
        ("什么是可转债强赎", ANSWER_ONLY),
        ("DCF 和相对估值有什么区别", ANSWER_ONLY),
        # 单点取数：一次能取全
        ("三未信安688489今天收盘多少", SINGLE_HOP),
        ("帮我查一下三未信安的股东", SINGLE_HOP),
        ("国盾量子最近如何", SINGLE_HOP),
        ("华为的芯片有哪些型号", SINGLE_HOP),
        # 多步：一次取不全
        ("对比三未信安和国盾量子", AGENT_LOOP),
        ("帮我做一份估值模型", AGENT_LOOP),
        ("写一份三季报点评", AGENT_LOOP),
        ("为什么CPO会受益", AGENT_LOOP),
    ],
)
def test_route_kinds(question: str, kind: str) -> None:
    assert classify(question).kind == kind


def test_metric_word_alone_is_not_a_data_request() -> None:
    """「市盈率」只是话题，不是取数指令——这条分不清就会把概念题送进 loop。"""

    assert classify("市盈率是什么").kind == ANSWER_ONLY
    assert classify("三未信安市盈率是多少").kind == SINGLE_HOP


def test_compare_does_not_depend_on_entity_count() -> None:
    """两家公司名都不带后缀，实体计数会漏；对比词本身就是多步信号。"""

    route = classify("对比三未信安和国盾量子")
    assert route.kind == AGENT_LOOP
    assert route.reason.startswith("compare")


@pytest.mark.parametrize(
    "question",
    [
        # 没有指标词，但都是"要外部信息才能答"的问题：直答只能靠记忆编。
        "最近半导体行业怎么看",
        "光伏产能出清走到哪一步了",
        "分析下艾艾精工",
    ],
)
def test_unknown_question_goes_up_not_direct(question: str) -> None:
    """规则全不命中时不允许默认直答——这是与"不确定就往上走"对齐的关键。"""

    route = classify(question)
    assert route.kind == AGENT_LOOP
    assert route.reason == "uncertain:no_rule_match"


@pytest.mark.parametrize(
    "question",
    ["你好", "您好，谢谢！", "在吗", "hello"],
)
def test_smalltalk_stays_direct(question: str) -> None:
    """寒暄不值得起一次 loop。"""

    assert classify(question).kind == ANSWER_ONLY


def test_knowledge_question_needs_positive_signal() -> None:
    """直答要正向证据（问定义/算法/区别），不是"没命中取数信号"。"""

    assert classify("什么是可转债强赎").reason.startswith("concept")
    assert classify("净利率和毛利率有什么区别").kind == ANSWER_ONLY


def test_primary_entity_prefers_code() -> None:
    assert primary_entity("三未信安688489今天收盘多少") == "688489"
    assert primary_entity("三未信安怎么样") == "三未信安"
    assert primary_entity("今天大盘怎么走") == ""


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("营收 79.87 亿元", True),
        ("毛利率 42%", True),
        ("市盈率约 20 倍", True),
        ("市盈率就是价格除以每股收益", False),
        ("通常三到五倍杠杆都算高风险", False),
    ],
)
def test_numeric_claim_detection(answer: str, expected: bool) -> None:
    assert contains_numeric_claim(answer) is expected


def test_guard_keeps_knowledge_answer() -> None:
    """零证据直答不该被 no_evidence 兜底清空——这就是线上那个 99 字降级文案的根因。"""

    result = guard_answer("市盈率是价格与每股收益的比值。", [], knowledge_only=True)
    assert result.answer.startswith("市盈率是")
    assert result.verify.mode == "knowledge"
    assert result.verify.passed is True


def test_guard_default_still_blocks_empty_evidence() -> None:
    """默认行为不变：research 与旧路径仍按无证据兜底。"""

    result = guard_answer("市盈率是价格与每股收益的比值。", [])
    assert "未取到" in result.answer
    assert result.verify.passed is False


def test_guard_strips_fake_citation_in_knowledge_mode() -> None:
    result = guard_answer("概念解释见上 [E1-9]。", [], knowledge_only=True)
    assert "[E1-9]" not in result.answer
    assert result.degraded is True


def test_hint_matches_registry_fragments() -> None:
    tools = ["ifind_stock_quote", "ifind_stock_holders", "web_search"]
    assert "ifind_stock_quote" in hint_for("今天收盘多少", tools)
    assert "ifind_stock_holders" in hint_for("股东有没有减持", tools)


def test_fallback_prefers_search_tools() -> None:
    tools = ["ifind_stock_quote", "web_search", "news_search"]
    picked = fallback_candidates(tools, limit=2)
    assert all("stock" not in name for name in picked)
    assert set(picked) <= {"web_search", "news_search"}

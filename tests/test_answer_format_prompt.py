from pathlib import Path
from types import SimpleNamespace

from agent_service.agents.context import SYSTEM_PROMPT, build_agent_system_prompt
from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.verify import verify_answer

FACTS = [
    {"fact_id": "E1-1", "entity": "宁德时代", "period": "2025-09-30", "metric": "销售毛利率", "value": "25.3098", "unit": "%"},
    {"fact_id": "E1-6", "entity": "宁德时代", "period": "2025-09-30", "metric": "销售毛利率同比变化", "value": "-2.8752", "unit": "个百分点"},
]
EVIDENCES = [{"facts": FACTS}]

def test_prompt_has_no_four_section_template():
    for label in ("结论：", "依据：", "关键数据：", "待确认："):
        assert label not in SYSTEM_PROMPT
    assert "外部数据没取到时" in SYSTEM_PROMPT

def test_agent_prompt_is_compact_and_turn_free():
    ctx = SimpleNamespace(
        settings=SimpleNamespace(),
        turn=7,
        allowed_tools=["ifind.stock_financials", "mcp__web-search__web_search"],
        skill_context_block="",
        tool_context_block="- 股票财务 [mcp]：取财务指标",
    )
    prompt = build_agent_system_prompt(ctx)
    for label in ("结论：", "依据：", "关键数据：", "待确认："):
        assert label not in prompt
    assert "Markdown" in prompt
    # 轮次号不得进入提示词，避免模型把“第几轮”当事实
    assert "第 7 轮" not in prompt and "第7轮" not in prompt
    assert "轮次" not in prompt and "单轮" not in prompt
    # 工具目录由 Toolkit 在初始化 Agent 时提供，提示词里不出现工具名和描述
    assert "ifind.stock_financials" not in prompt
    assert "取财务指标" not in prompt
    assert "【工具】" not in prompt
    assert prompt == SYSTEM_PROMPT


def test_documented_chat_system_matches_runtime():
    path = Path(__file__).resolve().parents[1] / "投研Agent System提示词.md"
    document = path.read_text(encoding="utf-8")
    assert document.split("\n````markdown\n", 1)[1].split("\n````", 1)[0] == SYSTEM_PROMPT

def test_prompt_does_not_impose_answer_skeleton():
    for head in ("核心逻辑：", "业务与财务：", "驱动与催化：", "可比与估值：", "跟踪指标："):
        assert head not in SYSTEM_PROMPT
    for head in ("行业全景：", "商业模式：", "政策环境：", "产业链：", "空间测算：", "竞争格局：", "核心标的："):
        assert head not in SYSTEM_PROMPT

def test_agent_prompt_does_not_impose_section_template():
    ctx = SimpleNamespace(
        settings=SimpleNamespace(),
        turn=2,
        allowed_tools=["ifind.stock_financials"],
        skill_context_block="",
        tool_context_block="",
    )
    prompt = build_agent_system_prompt(ctx)
    for label in ("结论：", "依据：", "关键数据：", "待确认："):
        assert label not in prompt


def test_both_agents_ask_for_markdown():
    """两类 Agent 都要求 Markdown 写法，但都不套固定小节标签。"""

    from agent_service.agents.profiles import get_profile

    for run_type in ("chat", "research"):
        ctx = SimpleNamespace(
            settings=SimpleNamespace(),
            turn=1,
            allowed_tools=["ifind.stock_financials"],
            skill_context_block="",
            profile=get_profile(run_type),
            run=SimpleNamespace(run_type=run_type),
        )
        prompt = build_agent_system_prompt(ctx)

        assert "Markdown" in prompt
        assert "`## `" in prompt
        assert ("`- `" if run_type == "research" else "要点") in prompt
        assert "表格" in prompt
        for label in ("结论：", "依据：", "关键数据：", "待确认："):
            assert label not in prompt

def test_repair_preserves_markdown_without_imposing_four_sections():
    result = guard_answer("**初稿**[E9-1]。", EVIDENCES)
    assert result.answer == "**初稿**。"
    assert result.repaired and result.answer_quality == "unverified"
    assert "待确认：" not in result.answer


def test_legacy_answer_still_passes_verification():
    answer = (
        "结论：销售毛利率为 25.31% [E1-1]，同比下降 2.88 个百分点 [E1-6]。\n"
        "关键数字：25.3098% [E1-1]；-2.8752 个百分点 [E1-6]。\n"
        "正文：毛利率同比下降 [E1-6]。\n"
        "边界：口径与缺失：累计口径，单季数据未取到。分歧：未取到多机构观点。"
    )
    result = verify_answer(answer, EVIDENCES)
    assert result.passed, result.issues

def test_new_answer_format_passes_verification():
    answer = (
        "结论：销售毛利率为 25.31% [E1-1]，同比下降 2.88 个百分点 [E1-6]。\n"
        "依据：\n1. 本期毛利率为 25.31% [E1-1]。\n2. 同比变化为 -2.88 个百分点 [E1-6]。\n"
        "关键数据：销售毛利率 25.31% [E1-1]；同比 -2.88 个百分点 [E1-6]。\n"
        "待确认：本轮未发现明显缺口。"
    )
    result = verify_answer(answer, EVIDENCES)
    assert result.passed, result.issues

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent_service.agents.answer_format import SECTION_PATTERNS
from agent_service.agents.context import degraded_answer, no_evidence_answer
from packages.citations import build_citation_support
from agent_service.agents.verify import VerifyResult, repair_citations, verify_answer, verify_raw_answer

# 回答里"带单位的精确数值断言"。概念题/纯记忆回答都不该出现这类数值：
# 概念题由 fast_path 的 rewrite 处理；记忆题的合法数值只能来自本轮注入的记忆文本
# （例如用户自己定义的"海外收入占比超过 30%"）。其余带单位数值一律视为无来源编造。
_UNIT_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9.])(-?\d+(?:\.\d+)?)\s*(%|％|亿元|万元|元|亿股|万股|倍|股|个百分点|个基点|bp|BP)"
)
# 允许的数值来源：注入文本里的数字（含单位），比较时忽略空白与全角百分号。
_SOURCE_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9.])-?\d+(?:\.\d+)?\s*(?:%|％|亿元|万元|元|亿股|万股|倍|股|个百分点|个基点|bp|BP)"
)


def _normalize_number(token: str) -> str:
    return re.sub(r"\s+", "", token).replace("％", "%")


def audit_memory_numbers(text: str, memory_text: str) -> tuple[str, list[str]]:
    """剥离"只靠记忆作答"的回答里无法从注入记忆溯源精确数值。

    memory_only 场景没有工具证据，模型容易拿一句用户条件（如"海外收入占比超 30%"）
    自由发挥，编出一串个股财务数值。这里以本轮实际注入的记忆文本为白名单：
    一个带单位数值只有它的"数字+单位"原文出现在注入文本里才算可溯源，否则移除。

    Returns:
        (清理后的文本, 被剥离的数值 token 列表)
    """
    if not text:
        return text, []
    allowed = {_normalize_number(m.group(0)) for m in _SOURCE_NUMBER_RE.finditer(memory_text or "")}
    removed: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if _normalize_number(token) in allowed:
            return token
        removed.append(token.strip())
        return ""

    cleaned = _UNIT_NUMBER_RE.sub(_repl, text)
    # 清理剥离数值后留下的空强调/多余空格，保持 Markdown 可读。
    cleaned = re.sub(r"\*\*\s*\*\*", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned, removed


@dataclass
class GuardResult:
    answer: str
    verify: VerifyResult
    repaired: bool = False
    degraded: bool = False

def _clean(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    for prefix in ("assistant:", "助手:", "AI:"):
        if value.startswith(prefix):
            value = value[len(prefix) :].strip()
    return value

def extract_answer(text: str) -> str:
    value = _clean(text)
    match = SECTION_PATTERNS[0].search(value)
    if match is not None:
        value = value[match.start():]
    return value.strip()

def guard_answer(
    raw_answer: str,
    evidences: list[dict[str, Any]],
    reason: str = "",
    *,
    verify_numbers: bool = True,
    memory_only: bool = False,
    knowledge_only: bool = False,
    memory_text: str = "",
) -> GuardResult:
    text = extract_answer(raw_answer)
    if not evidences:
        # 两类"本来就不该有工具证据"的回答不该被兜底清空：
        #   memory_only   —— 答案来自已召回的用户长期记忆；
        #   knowledge_only —— 快路的零取数直答（概念、机制、常识）。
        # 两者都只剥掉无依据的 [E..] 引用，不判"无证据"。
        if (memory_only or knowledge_only) and text:
            raw_text, raw_result = verify_raw_answer(text, evidences)
            if knowledge_only and not memory_only:
                raw_result.mode = "knowledge"
            # memory_only：靠记忆作答时没有工具数据支撑，精确数值只能来自本轮
            # 注入的记忆文本（如用户自定的"占比超 30%"）。模型拿一句用户条件
            # 自由发挥编出的个股财务数值一律剥离，并记录 issue 供诊断。
            # 注意：这里只清数值、不改候选公司——在不取数时是否该给名单、给谁，
            # 属于回答策略问题，不应由守卫硬编码（判据对"信息不足"本就留有余地）。
            stripped_numbers: list[str] = []
            if memory_only:
                cleaned, stripped_numbers = audit_memory_numbers(raw_text, memory_text)
                if stripped_numbers:
                    raw_result.passed = False
                    raw_result.issues = list(
                        dict.fromkeys(
                            raw_result.issues
                            + [f"无来源数值已移除：{', '.join(stripped_numbers[:10])}"]
                        )
                    )
                    raw_result.unverified = list(raw_result.unverified) + [
                        {"fact_id": token, "reason": "不在本轮注入记忆中"}
                        for token in stripped_numbers[:20]
                    ]
                    raw_text = cleaned
            if raw_text.strip():
                return GuardResult(
                    answer=raw_text,
                    verify=raw_result,
                    degraded=raw_result.removed_citations > 0 or bool(stripped_numbers),
                )
        return GuardResult(
            answer=no_evidence_answer([reason or "NO_EVIDENCE"]),
            verify=VerifyResult(
                passed=False,
                issues=["no_evidence"],
                mode="raw" if not verify_numbers else "fact",
            ),
            degraded=True,
        )
    if not text:
        return GuardResult(
            answer=degraded_answer(evidences, reason or "模型未输出可解析答案"),
            verify=VerifyResult(
                passed=False,
                issues=["empty_answer"],
                mode="raw" if not verify_numbers else "fact",
            ),
            degraded=True,
        )
    if not verify_numbers:
        text, result = verify_raw_answer(text, evidences)
        return GuardResult(
            answer=text,
            verify=result,
            degraded=result.removed_citations > 0,
        )
    text, repaired_count = repair_citations(text, evidences)
    result = verify_answer(text, evidences)
    return GuardResult(
        answer=text,
        verify=result,
        repaired=repaired_count > 0,
        degraded=False,
    )

def revision_message(draft: str, issues: list[str]) -> str:
    issue_text = "\n".join(f"- {item}" for item in issues[:12]) or "- 未通过事实校验"
    return (
        "上一版答案未通过事实校验。请只修正下列问题，不要重新取数，不要添加新数字，"
        "不要解释修订过程。\n\n"
        f"校验问题：\n{issue_text}\n\n"
        f"上一版答案：\n{draft[:6000]}\n\n"
        "请输出修正后的最终答案，用 Markdown 自由组织，结构由你根据问题的性质决定；"
        "允许加粗、斜体、标题、列表、引用块和行内代码，禁止代码块、表格、图片和 []() 超链接。"
        "删除无法由 observation 中 fact 支持的数字或句子；每个保留的数字后必须紧跟 [E轮次-序号]。"
        "数据口径、缺失和分歧直接写清，不要把校验问题本身写进答案。"
    )


def digest_answer(evidences: list[dict[str, Any]], reason: str) -> str:
    return degraded_answer(evidences, reason)

def verify_payload(
    result: VerifyResult,
    answer: str | None = None,
    evidences: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload = {
        "passed": result.passed,
        "mode": result.mode,
        "issues": result.issues[:20],
        "unverified": result.unverified[:20],
        "cited_fact_ids": result.cited_fact_ids[:100],
        "number_count": result.number_count,
        "removed_citations": result.removed_citations,
        "removed_citation_ids": result.removed_citation_ids[:20],
        "normalized_citations": result.normalized_citations,
    }
    if answer is not None and evidences is not None:
        payload["citation_support"] = build_citation_support(answer, evidences)
    return payload

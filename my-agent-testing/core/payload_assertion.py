"""Payload 断言：验证「窗口限制」和「记忆是否被注入给 LLM」。

真实链路的现实：
- 服务端 llm_calls 表只存 token 数，不存 prompt 原文；
- SSE 里没有 payload 事件；
- 所以「注入」只能靠间接证据合成，不能像单测那样精确比对 messages。

本模块因此做两级：
- raw 级（精确）：调用方直接给完整 messages 列表 → 逐条比对文本
- meta 级（间接，真实链路默认）：history_turns 长度 + memory_hits + 记忆工具调用 + DB 活跃记忆

meta 级结论会带 evidence 字段，明确标注「direct / indirect / weak」，
避免把间接证据当成精确结论。
"""

from __future__ import annotations

import json
from typing import Any

from . import SETTINGS, TurnTrace
from .db_assertion import MemoryDB


def _messages_text(payload: dict) -> str:
    """把 messages 结构压成一段可搜索的文本。"""
    msgs = payload.get("messages") or payload.get("prompt") or []
    if isinstance(msgs, str):
        return msgs
    parts: list[str] = []
    for m in msgs:
        if isinstance(m, dict):
            parts.append(str(m.get("content") or ""))
        elif isinstance(m, list):  # OpenAI content parts
            for part in m:
                if isinstance(part, dict):
                    parts.append(str(part.get("text") or ""))
    return "\n".join(parts)


def _history_message_count(payload: dict) -> int:
    msgs = payload.get("messages") or []
    if not isinstance(msgs, list):
        return 0
    return sum(1 for m in msgs if isinstance(m, dict) and m.get("role") in {"user", "assistant"})


def assert_payload_rules(
    trace_or_payload: TurnTrace | dict,
    rules: dict[str, Any],
    *,
    db: MemoryDB | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """对外的唯一入口。

    trace_or_payload：
      - TurnTrace（真实链路，走 meta 级间接判定）
      - dict（单元测试或未来接了 payload 落盘，走 raw 级精确判定）
    """
    if not rules:
        return {}
    if isinstance(trace_or_payload, TurnTrace):
        return _assert_from_trace(trace_or_payload, rules, db=db, user_id=user_id)
    return _assert_from_payload(trace_or_payload, rules)


# ---------------------------------------------------------------- raw 级


def _assert_from_payload(payload: dict, rules: dict[str, Any]) -> dict[str, Any]:
    problems: list[str] = []
    text = _messages_text(payload)

    if "max_context_turns" in rules:
        limit = int(rules["max_context_turns"])
        # 一轮 = 1 条 user + 1 条 assistant，system 不算
        observed = _history_message_count(payload) // 2
        if observed > limit:
            problems.append(f"上下文历史轮数 {observed} 超过上限 {limit}")

    for word in rules.get("must_contain_memory") or []:
        if str(word) not in text:
            problems.append(f"payload 里没出现记忆关键词「{word}」")

    for word in rules.get("must_not_contain") or []:
        if str(word) in text:
            problems.append(f"payload 里不该出现「{word}」")

    if problems:
        raise AssertionError(
            "Payload 断言失败（raw）：\n"
            + "\n".join(f"  - {p}" for p in problems)
            + f"\npayload 摘要: {text[:600] or '<空>'}"
        )
    return {"evidence": "direct", "checked": sorted(rules)}


# ---------------------------------------------------------------- meta 级


def _assert_from_trace(
    trace: TurnTrace,
    rules: dict[str, Any],
    *,
    db: MemoryDB | None,
    user_id: str | None,
) -> dict[str, Any]:
    problems: list[str] = []
    evidence = "indirect"

    # 1) 窗口限制：history_turns 是服务端真实装进上下文的轮次编号
    if "max_context_turns" in rules:
        limit = int(rules["max_context_turns"])
        observed = len(trace.history_turns)
        if observed == 0 and trace.turn > 1:
            # 防空通过：服务端没上报时 observed 也是 0，绝不能当成「窗口合规」
            evidence = "weak"
            problems.append(
                f"无法验证窗口：turn {trace.turn} 的 meta 里没有 history_turns"
                f"（meta keys={sorted(trace.meta)[:12]}）。这条断言现在等于没验"
            )
        elif observed > limit:
            problems.append(f"注入上下文的历史轮数 {observed} 超过上限 {limit}（history_turns={trace.history_turns}）")

    # 2) 记忆注入：三条路径任一成立即可——调了记忆工具、memory_hits>0、
    #    或注入层自报了体积。v2 的 L4 就是"不用先查也能拿到跨会话结论"，
    #    只认工具调用会把设计正确的行为判成没召回。
    injected = trace.memory_injected
    if not injected:
        evidence = "weak"
        if rules.get("must_contain_memory"):
            hint = "" if trace.memory_hits_known else "（agent_loop 分支本就不上报 memory_hits，只能看工具调用）"
            problems.append(
                "无法证明记忆被注入：本轮既没有调用记忆工具，也没有上报 memory_hits"
                f"{hint}（tools={trace.tools}, memory_hits={trace.memory_hits}, "
                f"memory_recall_chars={trace.memory_recall_chars}）"
            )

    # 3) 关键词：先看 DB 里有没有这条活跃记忆，再看读链路是否真的碰过记忆
    words = [str(w) for w in (rules.get("must_contain_memory") or [])]
    if words and db is not None and user_id:
        rows = db.fetch(user_id)
        active_text = "\n".join(r.content for r in rows if r.active)
        for word in words:
            if word not in active_text:
                problems.append(f"DB 活跃记忆里没有「{word}」，说明写入侧就没成，注入更无从谈起")

    if rules.get("must_call_memory_tool") and not trace.memory_tools:
        problems.append(f"本轮应调用记忆工具，实际 tools={trace.tools}")

    # 设计意图层面的判据：记忆必须在这一轮被真正用上，走工具还是走注入不限。
    if rules.get("must_recall_memory") and not injected:
        problems.append(
            "本轮应召回记忆，但既没调记忆工具、没上报 memory_hits、"
            f"注入层也没有内容（memory_recall_chars={trace.memory_recall_chars}, tools={trace.tools}）"
        )

    if problems:
        raise AssertionError(
            "Payload 断言失败（meta，间接证据）：\n"
            + "\n".join(f"  - {p}" for p in problems)
            + "\n"
            + json.dumps(
                {
                    "history_turns": trace.history_turns,
                    "window": trace.context.get("window"),
                    "memory_hits": trace.memory_hits,
                    "memory_hits_reported": trace.memory_hits_known,
                    "memory_tools": trace.memory_tools,
                    "tools": trace.tools,
                    "history_complete": trace.history_complete,
                    "meta_keys": sorted(trace.meta),
                },
                ensure_ascii=False,
                indent=2,
            )
            + f"\n回答: {trace.answer[:500] or '<空>'}"
        )

    return {
        "evidence": evidence,
        "checked": sorted(rules),
        "history_turns": trace.history_turns,
        "memory_hits": trace.memory_hits,
        "memory_recall_chars": trace.memory_recall_chars,
        "memory_tools": trace.memory_tools,
    }


def default_rules() -> dict[str, Any]:
    return {"max_context_turns": SETTINGS.max_context_turns}

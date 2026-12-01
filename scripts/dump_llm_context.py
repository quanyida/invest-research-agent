"""导出某次真实 run 发给 LLM 的上下文，用于排查与文档归档。

用法：
    python scripts/dump_llm_context.py --conversation-id <id> --turn 6 --out docs/xxx.md

数据来源：
    1. agent 库 conversation_memories.agent_state —— 该会话真实持久化的状态（近 3 轮原文、摘要、游标）
    2. agent 库 chat_runs —— 该轮真实问题与 turn 编号
    3. agent 库 run_results.meta —— 生产侧 ContextProbeMiddleware 探针记录（message_count / prompt_chars）

组装方式：直接调用生产代码 build_agent_system_prompt(ctx)，历史消息取持久化状态中
本轮问答之前的部分，再按 AgentScope 的顺序拼：system → 摘要(若有) → 历史 → 本轮问题。

注意：system 段由「当前代码」重建，代码若改过（例如下线预检索），重放与当时实际发出的
内容会有差异，差值见 --notes 的探针对账。

注意：脚本只产出「元信息 + 消息清单 + 全文 + 探针对账」。归档文档里手写的
「分层解读 / 三个问题 / 结构化记忆为空的原因」几节不在脚本内，重跑会覆盖掉，需另行补回。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services" / "agent-service"))
sys.path.insert(0, str(ROOT / "services" / "api-service"))

import psycopg  # noqa: E402

from agent_service.agents.context import build_agent_system_prompt  # noqa: E402
from agent_service.core.config import get_settings  # noqa: E402


def _dsn(settings) -> str:
    return str(settings.agent_database_url).replace("postgresql+psycopg://", "postgresql://")


def _load(conn, conversation_id: str, turn: int):
    row = conn.execute(
        "select tenant_id, user_id from chat_runs where conversation_id = %s and turn = %s "
        "order by created_at desc limit 1",
        (conversation_id, turn),
    ).fetchone()
    if row is None:
        raise SystemExit(f"找不到会话 {conversation_id} 第 {turn} 轮")
    tenant_id, user_id = row
    for key, value in (("app.tenant_id", tenant_id), ("app.user_id", user_id)):
        conn.execute("select set_config(%s, %s, false)", (key, str(value)))
    conn.commit()

    state_row = conn.execute(
        "select agent_state from conversation_memories where conversation_id = %s",
        (conversation_id,),
    ).fetchone()
    if state_row is None:
        raise SystemExit("该会话没有持久化 agent_state")
    state = state_row[0]["state"]

    run = conn.execute(
        "select id, question, message_id, created_at from chat_runs "
        "where conversation_id = %s and turn = %s order by created_at desc limit 1",
        (conversation_id, turn),
    ).fetchone()
    meta = conn.execute(
        "select meta, answer from run_results where conversation_id = %s and turn = %s",
        (conversation_id, turn),
    ).fetchone()
    return state, run, meta


def _text(message: dict) -> str:
    return "".join(
        str(block.get("text") or "")
        for block in message.get("content") or []
        if block.get("type") == "text"
    )


def _fence(text: str, lang: str = "text") -> str:
    return f"````{lang}\n{text}\n````"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--conversation-id", required=True)
    parser.add_argument("--turn", type=int, required=True)
    parser.add_argument("--out", default="")
    parser.add_argument(
        "--notes",
        action="store_true",
        help="额外输出元信息表与生产探针对账（默认只输出原文）",
    )
    args = parser.parse_args()

    os.chdir(ROOT)
    settings = get_settings()

    with psycopg.connect(_dsn(settings)) as conn:
        state, run, meta_row = _load(conn, args.conversation_id, args.turn)

    context = list(state.get("context") or [])
    summary = str(state.get("summary") or "")
    middle = state.get("middle_context") or {}
    meta = (meta_row[0] if meta_row else {}) or {}
    probe = meta.get("agent_state_prompt_probe") or {}
    allowed = (meta.get("plan") or {}).get("allowed") or []
    question = str(run[1] or "")

    # 该轮问答对是 context 末尾两条；取其之前作为本轮输入的历史
    history = context[:-2] if len(context) >= 2 else context

    ctx = SimpleNamespace(
        turn=args.turn,
        settings=settings,
        allowed_tools=[str(name) for name in allowed],
        memory_items_block="",
    )
    system_prompt = build_agent_system_prompt(ctx)

    messages: list[tuple[str, str]] = [("system", system_prompt)]
    if summary:
        messages.append(("user", summary))
    for message in history:
        messages.append((str(message.get("role") or "user"), _text(message)))
    messages.append(("user", question))

    total_chars = sum(len(text) for _, text in messages)
    probe_chars = int(probe.get("prompt_chars") or 0)
    probe_count = int(probe.get("message_count") or 0)

    out: list[str] = []
    out.append(
        f"# 会话 {args.conversation_id} 第 {args.turn} 轮：实际发给模型的上下文原文"
    )
    out.append("")

    for index, (role, text) in enumerate(messages, start=1):
        out.append("---")
        out.append("")
        out.append(f"**[{index}] {role}**")
        out.append("")
        out.append(_fence(text))
        out.append("")

    if args.notes:
        out.extend(
            _notes_block(
                conversation_id=args.conversation_id,
                turn=args.turn,
                run=run,
                settings=settings,
                summary=summary,
                middle=middle,
                history=history,
                messages=messages,
                probe=probe,
                meta=meta,
                total_chars=total_chars,
            )
        )

    body = "\n".join(out)
    if args.out:
        target = ROOT / args.out
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        print(f"写入 {target}")
    else:
        print(body)


def _notes_block(
    *,
    conversation_id,
    turn,
    run,
    settings,
    summary,
    middle,
    history,
    messages,
    probe,
    meta,
    total_chars,
) -> list[str]:
    """可选的核对段落；默认关闭，归档只看原文。"""
    probe_chars = int(probe.get("prompt_chars") or 0)
    probe_count = int(probe.get("message_count") or 0)
    out: list[str] = []
    out.append("---")
    out.append("")
    out.append("| 项 | 值 |")
    out.append("| --- | --- |")
    out.append(f"| 会话 ID | `{conversation_id}` |")
    out.append(f"| 轮次 / run | 第 {turn} 轮 / `{run[0]}` |")
    out.append(f"| 运行时间 | {run[3]} |")
    out.append(f"| 模型模式 | {'raw 透传' if settings.ifind_raw_passthrough else 'fact 抽取'} |")
    out.append(
        f"| 摘要长度（持久化） | {len(summary)} 字（游标 "
        f"summary_through={middle.get('agent_state_summary_through_turn')}）|"
    )
    out.append(f"| 历史消息条数（本轮之前） | {len(history)} 条 |")
    out.append(f"| 生产探针 message_count | {probe_count} |")
    out.append(f"| 生产探针 prompt_chars | {probe_chars} |")
    out.append(f"| 本次重放消息条数 | {len(messages)} |")
    out.append(f"| 本次重放总字数 | {total_chars} |")
    out.append(f"| 与探针差值 | {total_chars - probe_chars:+d} 字 |")
    out.append("")
    out.append("## 与生产探针的对账")
    out.append("")
    out.append(
        f"- 生产侧 `ContextProbeMiddleware` 记录：首调用 **{probe_count} 条消息 / {probe_chars} 字**。"
    )
    out.append(
        f"- 本次重放：**{len(messages)} 条 / {total_chars} 字**，差 **{probe_count - len(messages)} 条 / "
        f"{probe_chars - total_chars:+d} 字**。"
    )
    out.append(
        "- 差的那一条是 AgentScope 自己注入的 HintBlock 消息（`_agent.py:_inject_runtime_state`），"
        "落库时 `compact_agent_state` 丢弃 `hint` 类型 block，所以持久化状态里看不到，每轮重新注入一次。"
    )
    if summary:
        out.append(f"- 摘要层本轮存在，{len(summary)} 字，位置在第 2 条（system 之后、历史之前）。")
    else:
        out.append(
            "- 摘要层本轮为空：`agent_state.summary` 长度 0，`summary_through` 游标 0，"
            "累计轮次未达 `MEMORY_SUMMARY_TRIGGER_TURNS=10`。"
        )
    mem_meta = meta.get("memory_items") or {}
    out.append(
        f"- 结构化记忆层：`memory_items.status={mem_meta.get('status')}`、"
        f"`active_count={mem_meta.get('active_count')}`、`injected_count={mem_meta.get('injected_count')}`。"
    )
    out.append("")

    body = "\n".join(out)
    if args.out:
        target = ROOT / args.out
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        print(f"写入 {target}")
    else:
        print(body)


if __name__ == "__main__":
    main()

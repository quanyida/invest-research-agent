"""把某次真实 run 的请求体还原成 OpenAI 风格的 JSON。

用法：
    python scripts/dump_llm_request.py --conversation-id <id> --turn 6 --out docs/xxx.json

做法：
    1. 从 agent 库取该会话持久化的 agent_state（近 3 轮原文、摘要）
    2. 用当前生产的 build_agent_system_prompt 重建 system
    3. 用 AgentScope 真实的 OpenAIChatFormatter.format() 把 Msg 列表转成 messages
       —— 与线上实际发出的结构一致：content 是 block 数组、每条带 name 字段
    4. 连同模型参数一起写成 JSON

注意：
    - system 段由「当前代码」重建，代码改过（例如下线预检索）会与当年实际请求有差异。
    - 线上真实请求还多一条 AgentScope 自己注入的 HintBlock（role=user，内容是当前时间等
      运行时状态），其文本由 SDK 依据 agent state 生成，无法从历史数据还原，故此处不含。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services" / "agent-service"))
sys.path.insert(0, str(ROOT / "services" / "api-service"))

import psycopg  # noqa: E402
from agentscope.formatter import OpenAIChatFormatter  # noqa: E402
from agentscope.message import Msg  # noqa: E402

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
    meta_row = conn.execute(
        "select meta from run_results where conversation_id = %s and turn = %s",
        (conversation_id, turn),
    ).fetchone()
    return state, run, (meta_row[0] if meta_row else {}) or {}


def _text(message: dict) -> str:
    return "".join(
        str(block.get("text") or "")
        for block in message.get("content") or []
        if block.get("type") == "text"
    )


def _msg_from_state(message: dict) -> Msg:
    role = str(message.get("role") or "user")
    name = str(message.get("name") or role)
    return Msg(
        name=name,
        role=role,
        content=[{"type": "text", "text": _text(message)}],
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--conversation-id", required=True)
    parser.add_argument("--turn", type=int, required=True)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    os.chdir(ROOT)
    settings = get_settings()

    with psycopg.connect(_dsn(settings)) as conn:
        state, run, meta = _load(conn, args.conversation_id, args.turn)

    context = list(state.get("context") or [])
    summary = str(state.get("summary") or "")
    allowed = (meta.get("plan") or {}).get("allowed") or []
    question = str(run[1] or "")

    history = context[:-2] if len(context) >= 2 else context

    ctx = type("Ctx", (), {})()
    ctx.turn = args.turn
    ctx.settings = settings
    ctx.allowed_tools = [str(name) for name in allowed]
    ctx.memory_items_block = ""
    system_prompt = build_agent_system_prompt(ctx)

    msgs: list[Msg] = [
        Msg(name="system", role="system", content=[{"type": "text", "text": system_prompt}])
    ]
    if summary:
        msgs.append(Msg(name="user", role="user", content=[{"type": "text", "text": summary}]))
    msgs.extend(_msg_from_state(message) for message in history)
    msgs.append(Msg(name="user", role="user", content=[{"type": "text", "text": question}]))

    import asyncio

    messages = asyncio.run(OpenAIChatFormatter().format(msgs))

    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": settings.llm_temperature,
        "max_tokens": settings.llm_max_tokens,
        "stream": True,
    }

    body = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        target = ROOT / args.out
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        print(f"写入 {target}（{len(messages)} 条消息，{len(body)} 字符）")
    else:
        print(body)


if __name__ == "__main__":
    main()

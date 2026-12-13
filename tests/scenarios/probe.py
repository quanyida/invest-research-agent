# -*- coding: utf-8 -*-
"""探针提问：按真实的上下文窗口和历史接口跑一轮，记录模型自己调了哪些记忆工具。

只跑 1 轮（探针那轮），约 3 次 LLM：决策 + 工具回填 + 收尾。

用法::

    python tests/scenarios/probe.py --scenario s01 --user test-s01

产物：``tests/scenarios/.state/{scenario}_{user}.result.json``
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "services" / "agent-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

STATE_DIR = HERE / ".state"


def _load_state(scenario: str, user: str) -> tuple[dict, Path]:
    for candidate in sorted(STATE_DIR.glob(f"{scenario}*_{user}.json")):
        if candidate.name.endswith(".result.json"):
            continue
        return json.loads(candidate.read_text(encoding="utf-8")), candidate
    raise SystemExit(f"找不到 state：{STATE_DIR}/{scenario}*_{user}.json，先跑 load.py")


def _blocks(agent) -> list:
    messages = list(getattr(getattr(agent, "state", None), "context", None) or [])
    out = []
    for message in messages:
        content = getattr(message, "content", None)
        if not isinstance(content, (list, tuple)):
            continue
        for block in content:
            out.append(block)
    return out


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="s01")
    parser.add_argument("--user", default="test-s01")
    args = parser.parse_args()

    state, state_path = _load_state(args.scenario, args.user)

    from agentscope.agent import Agent
    from agentscope.message import Msg, UserMsg

    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.agents.context import build_agent_system_prompt
    from agent_service.agents.memory_service import memory_writer_from_settings
    from agent_service.agents.profiles import CHAT_PROFILE

    import _fake_api  # noqa: PLC0415 - 同目录脚本

    server = _fake_api.serve(state["messages"], port=8000)

    runner = AgentScopeRunner()
    settings = runner.settings
    turn = int(state["probe_turn"])
    request_id = str(uuid.uuid4())

    run = SimpleNamespace(
        tenant_id=uuid.UUID(state["tenant_id"]),
        user_id=uuid.UUID(state["user_id"]),
        conversation_id=uuid.UUID(state["conversation_id"]),
        request_id=uuid.UUID(request_id),
        question=state["probe"],
        run_type="chat",
        history=[],
    )
    ctx = SimpleNamespace(
        settings=settings,
        run=run,
        profile=CHAT_PROFILE,
        turn=turn,
        allowed_tools=[],
        skill_paths=[],
        tool_registry=None,
        tool_context_block="",
        skill_context_block="",
    )

    try:
        history_msgs, history_info = await runner._load_history_context(run)  # noqa: SLF001
        print(f"窗口内历史：{len(history_msgs)} 条  turns={history_info.get('recent_turns')}")

        writer = memory_writer_from_settings(
            settings,
            user_id=state["user_id"],
            tenant_id=state["tenant_id"],
            conversation_id_provider=lambda: state["conversation_id"],
            turn_provider=lambda: turn,
            request_id_provider=lambda: request_id,
        )

        agent = Agent(
            name="invest_chat_agent",
            system_prompt=build_agent_system_prompt(ctx),
            model=runner._model(),  # noqa: SLF001
            toolkit=runner._toolkit(ctx),  # noqa: SLF001
            context_config=runner._context_config(),  # noqa: SLF001
            react_config=runner._react_config(ctx),  # noqa: SLF001
            middlewares=[writer] if writer else [],
        )
        if history_msgs:
            await agent.observe(history_msgs)

        started = time.monotonic()
        final = None
        async for item in agent.reply_stream(
            UserMsg(name="user", content=state["probe"], metadata={"turn": turn}),
            yield_final_msg=True,
        ):
            if isinstance(item, Msg) and getattr(item, "role", "") == "assistant":
                text = item.get_text_content() or ""
                if text:
                    final = item
        elapsed = round(time.monotonic() - started, 1)

        calls: list[str] = []
        results: list[dict] = []
        dump: list[dict] = []
        for message in list(getattr(getattr(agent, "state", None), "context", None) or []):
            content = getattr(message, "content", None)
            if not isinstance(content, (list, tuple)):
                continue
            for block in content:
                btype = getattr(block, "type", "")
                name = getattr(block, "name", None)
                if btype == "tool_call" and name:
                    calls.append(str(name))
                if btype == "tool_result":
                    out = getattr(block, "output", None)
                    if isinstance(out, str):
                        text = out
                    elif isinstance(out, (list, tuple)):
                        text = "\n".join(str(getattr(b, "text", "") or "") for b in out)
                    else:
                        text = str(out or "")
                    results.append({"tool": str(name), "output": text})
                dump.append({
                    "type": btype,
                    "name": name,
                    "text": (getattr(block, "get_text_content", lambda: "")() or "")[:8000]
                    if hasattr(block, "get_text_content") else "",
                })

        answer = (final.get_text_content() or "") if final else ""
        payload = {
            "scenario_id": state["scenario_id"],
            "user": state["user"],
            "probe": state["probe"],
            "probe_turn": turn,
            "request_id": request_id,
            "elapsed_seconds": elapsed,
            "max_steps": os.getenv("MAX_STEPS"),
            "history_window_messages": len(history_msgs),
            "history_turns": history_info.get("recent_turns"),
            "tool_calls": calls,
            "tool_results": results,
            "context_dump": dump,
            "answer": answer,
            "expect": state.get("expect", {}),
        }
        out = state_path.with_name(state_path.stem + ".result.json")
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        print(f"耗时 {elapsed}s  工具调用 {calls}")
        print("答案：", answer[:400].replace("\n", " "))
        print(f"→ {out}")
    finally:
        server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
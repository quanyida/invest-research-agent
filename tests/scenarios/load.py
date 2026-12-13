# -*- coding: utf-8 -*-
"""剧本灌入：把剧本的对话写进会话库，并触发记忆写入（0 次生成，只有抽取用 LLM）。

剧本里的 assistant 回答是预写的真人文本，所以这里**不跑 agent**——
跑 agent 会让模型重新生成回答，既烧 token 又偏离冻结的剧本。

用法::

    python tests/scenarios/load.py --scenario s01_cross_turn_reference.json --user test-s01

产物：``tests/scenarios/.state/{scenario}_{user}.json``（消息全量 + 探针问题 + id 映射）
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "agent-service"))
sys.path.insert(0, str(ROOT))

HERE = Path(__file__).resolve().parent
STATE_DIR = HERE / ".state"
NS = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")
BASE_TIME = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))


def ids_for(scenario_id: str, user: str) -> dict:
    def mk(tag: str) -> str:
        return str(uuid.uuid5(NS, f"{scenario_id}:{user}:{tag}"))

    return {
        "tenant_id": mk("tenant"),
        "user_id": mk("user"),
        "conversation_id": mk("conv"),
    }


def load_scenario(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def build_messages(scenario: dict, ids: dict) -> list[dict]:
    """把 turns 转成消息行；最后一条是探针，不落库。"""
    out: list[dict] = []
    for i, turn in enumerate(scenario["turns"], start=1):
        is_probe = i == len(scenario["turns"])
        rid = str(uuid.uuid5(NS, f"{scenario['id']}:{ids['user_id']}:req:{i}"))
        mid = str(uuid.uuid5(NS, f"{scenario['id']}:{ids['user_id']}:mid:{i}"))
        if is_probe:
            break
        out.append({
            "message_id": mid,
            "role": turn["role"],
            "content": turn["content"],
            "status": "done",
            "turn": (i + 1) // 2,
            "created_at": (BASE_TIME + dt.timedelta(minutes=5 * i)).isoformat(),
            "request_id": rid,
        })
    return out


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="s01_cross_turn_reference.json")
    parser.add_argument("--user", default="test-s01")
    parser.add_argument("--dry-run", action="store_true", help="只算 id 与消息，不写入")
    args = parser.parse_args()

    path = HERE / args.scenario
    scenario = load_scenario(path)
    ids = ids_for(scenario["id"], args.user)
    messages = build_messages(scenario, ids)
    probe = scenario["turns"][-1]["content"]
    probe_turn = scenario.get("probe_turn") or (len(scenario["turns"]) + 1) // 2

    print(f"[{scenario['id']}] {scenario['name']}  messages={len(messages)}  "
          f"probe_turn={probe_turn}  conv={ids['conversation_id']}")
    print(f"probe: {probe}")

    STATE_DIR.mkdir(exist_ok=True)
    state_path = STATE_DIR / f"{scenario['id']}_{args.user}.json"

    if args.dry_run:
        state_path.write_text(json.dumps({
            "scenario_id": scenario["id"],
            "scenario_file": args.scenario,
            "user": args.user,
            **ids,
            "messages": messages,
            "probe": probe,
            "probe_turn": probe_turn,
            "written": False,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"dry-run: 已落 {state_path}（未写入记忆服务）")
        return

    from agent_service.agents.memory_service import memory_writer_from_settings
    from agent_service.core.config import get_settings

    import _fake_api  # noqa: PLC0415 - 同目录脚本

    # V3 抽取/Dreaming 会按 request_id 回读 API 原文，所以假服务必须起来。
    live_messages: list[dict] = []
    server = _fake_api.serve(live_messages, port=8000)
    settings = get_settings()
    cursor: dict = {"turn": 0, "request_id": None}
    plan = list(messages)

    written = 0
    try:
        for i in range(0, len(plan), 2):
            pair = plan[i:i + 2]
            if len(pair) < 2:
                break
            user_msg, asst_msg = pair[0], pair[1]
            cursor["turn"] = user_msg["turn"]
            cursor["request_id"] = user_msg["request_id"]
            # 先让 API 侧原文可读，再向 Memory Service 提交 L1 轮次
            live_messages.extend(pair)

            writer = memory_writer_from_settings(
                settings,
                user_id=ids["user_id"],
                tenant_id=ids["tenant_id"],
                conversation_id_provider=lambda c=cursor: ids["conversation_id"],
                turn_provider=lambda c=cursor: c["turn"],
                request_id_provider=lambda c=cursor: c["request_id"],
            )
            if writer is None:
                raise SystemExit(
                    "memory_writer_from_settings 返回 None：检查 MEMORY_SERVICE_URL"
                )

            receipt = await writer.write_turn(ids["user_id"], user_msg["content"], asst_msg["content"])
            job_id = (receipt or {}).get("extraction_job_id")
            if job_id:
                import httpx  # noqa: PLC0415
                deadline = asyncio.get_running_loop().time() + 180
                async with httpx.AsyncClient(timeout=5.0) as client:
                    while asyncio.get_running_loop().time() < deadline:
                        status = await client.get(
                            f"{settings.memory_service_url.rstrip('/')}/v3/jobs/{job_id}",
                            params={"user_id": ids["user_id"], "tenant_id": ids["tenant_id"]},
                        )
                        status.raise_for_status()
                        state = status.json().get("status")
                        if state == "done":
                            break
                        if state == "dead":
                            raise RuntimeError(f"memory_extract 作业进入 dead：{status.json().get('last_error')}")
                        await asyncio.sleep(0.5)
                    else:
                        raise TimeoutError(f"等待 memory_extract 超时 job_id={job_id}")
            written += 1
            print(f"  turn {cursor['turn']:>2} 写入完成  q={user_msg['content'][:24]}")
    finally:
        server.shutdown()

    state_path.write_text(json.dumps({
        "scenario_id": scenario["id"],
        "scenario_file": args.scenario,
        "user": args.user,
        **ids,
        "messages": messages,
        "probe": probe,
        "probe_turn": probe_turn,
        "expect": scenario.get("expect", {}),
        "written": True,
        "turns_written": written,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已灌入 {written} 轮 → {state_path}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    asyncio.run(main())
"""验证 agent 侧两条新接线：L1 轮次写入 + L4 注入文本拉取。

不启整个 agent-service，只把两个真实函数拿真实服务跑一遍：
    .venv\\Scripts\\python.exe scripts\\check_memory_wiring.py
"""
import asyncio
import os
import sys
import uuid

import httpx

ROOT = r"F:\个人知识库\projects\投研Agent"

# 根 .env 里是 API/Agent 两个库的连接串与模型 key，手工灌进环境，不依赖 python-dotenv
ENV_PATH = os.path.join(ROOT, ".env")
if os.path.exists(ENV_PATH):
    for line in open(ENV_PATH, "r", encoding="utf-8", errors="ignore"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value

sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "services", "agent-service"))

from agent_service.agents.context_sources import fetch_memory_context  # noqa: E402
from agent_service.agents.memory_service import MemoryServiceMiddleware  # noqa: E402

BASE = "http://127.0.0.1:8765"
USER = "u-v2-test"


async def main() -> None:
    client = httpx.AsyncClient(trust_env=False, timeout=10.0)
    text = await fetch_memory_context(client, base_url=BASE, user_id=USER, budget=840)
    print("FETCH_MEMORY_CONTEXT:", len(text), "chars")
    print(text)
    await client.aclose()

    turn_id = str(uuid.uuid4())
    mw = MemoryServiceMiddleware(
        base_url=BASE,
        user_id_provider=lambda: USER,
        tenant_id_provider=lambda: "t-v2-test",
        conversation_id_provider=lambda: "c-v2-test",
        request_id_provider=lambda: turn_id,
        turn_provider=lambda: 2,
        write_mode="off",
        await_write=True,
        timeout=10.0,
    )
    await mw._write_turn(
        USER, "第二轮测试：光模块还有机会吗", "看 CPO 和 800G 出货节奏，别只看概念。",
    )
    print("WRITE_TURN ok request_id=", turn_id)

    hits = await mw._search(USER, "筛票条件")
    print("SEARCH via middleware:", len(hits), "hits; first=", hits[0][:80] if hits else "")
    await mw.aclose()


asyncio.run(main())

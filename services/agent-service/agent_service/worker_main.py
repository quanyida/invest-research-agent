"""Agent Worker 进程入口：只消费 agent_db 队列并执行 Chat / Research。"""
from __future__ import annotations

import asyncio
import logging
import signal

from agent_service.core.config import get_settings
from agent_service.tools.loader import ToolLoader
from agent_service.worker.runner import RunWorker

async def _run() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    ToolLoader().load()
    worker = RunWorker(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass
    await worker.start()
    try:
        await stop.wait()
    finally:
        await worker.stop()

def main() -> None:
    asyncio.run(_run())

if __name__ == "__main__":
    main()
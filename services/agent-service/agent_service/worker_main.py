"""Agent Worker 进程入口：只消费 agent_db 队列并执行 Chat / Research。"""
from __future__ import annotations

import asyncio
import logging
import signal

from agent_service.core.config import get_settings
from agent_service.agents.summary_service import summary_loop
from agent_service.application.run_completed import outbox_loop
from agent_service.worker.background import BackgroundWorkerSupervisor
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
    background = BackgroundWorkerSupervisor()
    background.register("run-completed-outbox", lambda stopping: outbox_loop(settings, stopping))
    if settings.conversation_summary_enabled and settings.llm_api_key:
        background.register("conversation-summary", lambda stopping: summary_loop(settings, stopping))
    await background.start()
    try:
        await worker.start()
        await stop.wait()
    finally:
        # Share the deployment grace window. A Run committed after the dispatcher
        # stops is still durable and will be dispatched by any surviving replica.
        await asyncio.gather(
            worker.stop(),
            background.stop(settings.worker_shutdown_grace_seconds),
        )

def main() -> None:
    asyncio.run(_run())

if __name__ == "__main__":
    main()
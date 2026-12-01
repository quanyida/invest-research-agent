"""Agent Service API 入口（:8001）。

只提供内部 HTTP API 与 SSE Gateway；任务执行由独立的 Agent Worker 进程完成
（``python -m agent_service.worker_main``）。API 进程不启动 Worker，因此可以
和 Worker 分开部署、分开重启。
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from agent_service.api.internal import router as internal_router
from agent_service.core.config import get_settings
from agent_service.infrastructure.database.session import agent_session_scope
from agent_service.core.health import build_health_router
from agent_service.mcp.manager import get_mcp_manager
from agent_service.sse.listener import stop_listener

logging.basicConfig(
    level=getattr(logging, get_settings().log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    manager = get_mcp_manager()
    try:
        try:
            await manager.start()
        except Exception:  # noqa: BLE001 - MCP 不可用不能阻止内部 API 启动
            logging.getLogger(__name__).exception("mcp manager start failed")
        yield
    finally:
        # LISTEN 线程是 daemon，这里显式收尾，避免测试/热重载残留连接。
        stop_listener()
        try:
            await manager.stop()
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("mcp manager stop failed")

app = FastAPI(
    title="投研 Agent Service",
    version="1.0.0",
    docs_url="/docs" if get_settings().is_dev else None,
    lifespan=lifespan,
)
app.include_router(
    build_health_router(agent_session_scope, "投研Agent Service")
)
app.include_router(internal_router)
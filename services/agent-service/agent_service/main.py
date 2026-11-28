"""Agent Service API 入口（:8001）。

只提供内部 HTTP API 与 SSE Gateway；任务执行由独立的 Agent Worker 进程完成
（``python -m agent_service.worker_main``）。API 进程不启动 Worker，因此可以
和 Worker 分开部署、分开重启。
"""
from __future__ import annotations

import logging

from fastapi import FastAPI

from agent_service.api.internal import router as internal_router
from agent_service.core.config import get_settings
from agent_service.infrastructure.database.session import agent_session_scope
from agent_service.core.health import build_health_router

logging.basicConfig(
    level=getattr(logging, get_settings().log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

app = FastAPI(
    title="投研 Agent Service",
    version="1.0.0",
    docs_url="/docs" if get_settings().is_dev else None,
)
app.include_router(
    build_health_router(agent_session_scope, "投研Agent Service")
)
app.include_router(internal_router)
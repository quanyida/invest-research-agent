"""Agent Service 入口（:8001）。

对 API Service 提供内网 HTTP API 与 SSE；同时启动 RunWorker 消费队列。
只绑定内网地址（``127.0.0.1:8001``），不对外暴露。

阶段 5 会把 Worker 拆成独立进程；本阶段先保持单进程启动，行为与拆进程等价：
API Service 不再启动 Worker，也不再直接碰 ``chat_runs`` / ``session_events``。
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.agent.internal_api import router as internal_router
from app.agent.run_worker import RunWorker
from app.db import agent_session_scope
from app.shared.health import build_health_router
from app.config import get_settings

logging.basicConfig(
    level=getattr(logging, get_settings().log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

@asynccontextmanager
async def lifespan(_: FastAPI):
    worker = RunWorker(get_settings())
    await worker.start()
    try:
        yield
    finally:
        await worker.stop()

app = FastAPI(
    title="投研 Agent Service",
    version="1.0.0",
    docs_url="/docs" if get_settings().is_dev else None,
    lifespan=lifespan,
)
app.include_router(build_health_router(agent_session_scope, "投研Agent Service"))
app.include_router(internal_router)
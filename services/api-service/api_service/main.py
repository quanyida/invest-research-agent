"""API Service 入口（:8000）。只处理用户侧业务，不执行 Agent。"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from api_service.api.routes.auth import me as auth_me, router as auth_router
from api_service.api.routes.catalog import router as catalog_router
from api_service.api.routes.chat import router as chat_router
from api_service.api.routes.conversations import router as conversations_router
from api_service.api.routes.internal_history import router as internal_history_router
from api_service.api.routes.internal_profile import router as internal_profile_router
from api_service.api.routes.profile import router as profile_router
from api_service.api.routes.usage import router as usage_router
from api_service.application.services.result_reconciliation import reconcile_pending_results
from api_service.core.config import get_settings
from api_service.infrastructure.database.session import api_session_scope
from api_service.core.health import build_health_router
from packages.env import ROOT

logger = logging.getLogger(__name__)

logging.basicConfig(
    level=getattr(logging, get_settings().log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

async def _reconcile_loop() -> None:
    """API 启动时的结果补偿：Agent 已完成但本服务还没来得及回填的消息。"""
    interval = max(1.0, float(get_settings().result_reconcile_interval_seconds))
    while True:
        try:
            count = await asyncio.to_thread(reconcile_pending_results, 50)
            if count:
                logger.info("reconciled %s pending run result(s)", count)
        except Exception:
            # 数据库或 Agent 暂时不可用都不能拖垮 API 进程。
            logger.exception("result reconciliation failed")
        await asyncio.sleep(interval)

@asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(_reconcile_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

app = FastAPI(
    title="投研 Agent",
    version="1.0.0",
    docs_url="/docs" if get_settings().is_dev else None,
    lifespan=lifespan,
)


@app.middleware("http")
async def _no_store_api(request: Request, call_next):
    """所有用户侧 API（含证据数据）都不走浏览器/代理缓存，每次取最新接口。"""
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(build_health_router(api_session_scope, "投研Agent API"))
app.include_router(auth_router)
app.include_router(conversations_router)
app.include_router(catalog_router)
app.include_router(chat_router)
app.include_router(internal_history_router)
app.include_router(internal_profile_router)
app.include_router(profile_router)
app.include_router(usage_router)

STATIC_DIR = ROOT / "static"

class _NoCacheStaticFiles(StaticFiles):
    """静态资源完全不走缓存：每次请求都从服务端重新返回最新内容。

    本地体验时前端改动频繁，浏览器缓存（含协商缓存）会让用户看到旧版
    JS/CSS，导致证据面板展示与最新代码不一致。这里统一设为 no-store。
    """
    async def get_response(self, path: str, scope: dict):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response

def _ui_page(name: str) -> FileResponse:
    """UI 页面不缓存，确保 html 里引用的静态资源版本号总是最新。"""
    return FileResponse(STATIC_DIR / name, headers={"Cache-Control": "no-store"})

if STATIC_DIR.exists():
    app.mount("/assets", _NoCacheStaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict):
        payload = detail
    else:
        payload = {"code": "ERROR", "message": str(detail)}
    return JSONResponse(status_code=exc.status_code, content=payload, headers=exc.headers)

@app.get("/")
def root() -> RedirectResponse:
    return RedirectResponse(url="/ui/")

@app.get("/api/v1/me")
def api_me(request: Request) -> dict:
    return auth_me(request)

@app.get("/ui/login")
def login_page() -> FileResponse:
    return _ui_page("login.html")

@app.get("/ui/")
def chat_page() -> FileResponse:
    return _ui_page("index.html")

@app.get("/ui/usage")
def usage_page() -> FileResponse:
    return _ui_page("usage.html")


@app.get("/ui/profile")
def profile_page() -> FileResponse:
    return _ui_page("profile.html")
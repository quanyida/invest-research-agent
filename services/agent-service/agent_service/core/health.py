"""Agent Service 健康检查：证明 agent_db 与执行侧依赖配置就绪。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from agent_service.core.config import get_settings

def build_health_router(scope, service_name: str) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/healthz")
    def healthz() -> dict:
        return {"ok": True, "service": service_name}

    @router.get("/readyz")
    def readyz() -> dict:
        try:
            with scope() as db:
                db.execute(text("select 1"))
        except Exception as exc:
            checks = {"postgres": f"error: {type(exc).__name__}"}
            raise HTTPException(
                status_code=503,
                detail={"code": "NOT_READY", "message": "database unavailable", "checks": checks},
            )
        settings = get_settings()
        return {
            "ok": True,
            "checks": {
                "postgres": "ok",
                "redis": "configured" if settings.redis_url else "disabled",
                "nacos": (
                    "configured"
                    if settings.nacos_enabled and settings.nacos_server_addr
                    else "disabled"
                ),
                "llm": "configured" if settings.llm_api_key else "missing_key",
            },
        }

    return router
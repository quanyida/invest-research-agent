"""API Service 健康检查：/readyz 只证明 api_db 可连接。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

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
        return {"ok": True, "checks": {"postgres": "ok"}}

    return router
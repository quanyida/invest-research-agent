from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings



def build_health_router(scope, service_name: str) -> APIRouter:
    """Build /healthz and /readyz for one service.

    ``scope`` is that service's own session scope (``api_session_scope`` or
    ``agent_session_scope``), so /readyz only proves the DB this process owns.
    """
    router = APIRouter(tags=["health"])

    @router.get("/healthz")
    def healthz() -> dict:
        return {"ok": True, "service": service_name}

    @router.get("/readyz")
    def readyz() -> dict:
        settings = get_settings()
        checks: dict[str, str] = {}
        try:
            with scope() as db:  # type: ignore[operator]
                db.execute(text("select 1"))
            checks["postgres"] = "ok"
        except Exception as exc:
            checks["postgres"] = f"error: {type(exc).__name__}"
            raise HTTPException(
                status_code=503,
                detail={"code": "NOT_READY", "message": "database unavailable", "checks": checks},
            )
        checks["redis"] = "configured" if settings.redis_url else "disabled"
        checks["ifind"] = "configured" if settings.ifind_mcp_token else "missing_token"
        checks["llm"] = "configured" if settings.llm_api_key else "missing_key"
        return {"ok": True, "checks": checks}

    return router
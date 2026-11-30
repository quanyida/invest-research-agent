from __future__ import annotations

from fastapi import HTTPException, Request

from api_service.core.config import get_settings
from api_service.infrastructure.database.session import api_session_scope as session_scope
from api_service.core.security import COOKIE_NAME, Principal, resolve_session, touch_session


def require_principal(request: Request) -> Principal:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "请先登录"})
    with session_scope() as db:
        principal = resolve_session(db, token)
        if principal is None:
            raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "登录已过期"})
        if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            touch_session(db, token)
    return principal


def check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != get_settings().app_base_url:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "跨站请求被拒绝"})
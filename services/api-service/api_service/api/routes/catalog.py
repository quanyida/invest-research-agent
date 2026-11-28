from __future__ import annotations

from fastapi import APIRouter, Request

from api_service.api.dependencies import require_principal
from api_service.core.config import get_settings
from packages.tool_meta.registry import public_tools

router = APIRouter(prefix="/api/v1", tags=["catalog"])


@router.get("/tools")
def list_tools(request: Request) -> dict:
    require_principal(request)
    return {"items": public_tools(web_ready=get_settings().web_search_ready)}
from __future__ import annotations

import logging

from fastapi import APIRouter, Request

from api_service.api.dependencies import require_principal
from api_service.core.config import get_settings
from packages.nacos_client import NacosClient

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["catalog"])

def _client() -> NacosClient:
    settings = get_settings()
    return NacosClient(
        settings.nacos_server_addr,
        context_path=settings.nacos_context_path,
        namespace=settings.nacos_namespace,
        username=settings.nacos_username,
        password=settings.nacos_password,
        access_token=settings.nacos_access_token,
        timeout=settings.nacos_timeout_seconds,
    )

@router.get("/tools")
def list_tools(request: Request) -> dict:
    """Public capability catalog.

    The API only returns display fields. MCP URLs, headers and credentials are
    never exposed here; execution stays inside the Agent service.
    """

    require_principal(request)
    settings = get_settings()
    if not settings.nacos_enabled:
        return {"items": []}
    try:
        items = _client().search_resources(resource_types="skill,mcp")
    except Exception as exc:  # noqa: BLE001 - catalog failure must not break the UI
        logger.warning("nacos_catalog_unavailable type=%s", type(exc).__name__)
        return {"items": []}

    rows: list[dict] = []
    for item in items:
        kind = str(item.get("resourceType") or "").lower()
        name = str(item.get("resourceName") or item.get("name") or "").strip()
        if kind not in {"skill", "mcp"} or not name:
            continue
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        rows.append(
            {
                "name": name,
                "kind": kind,
                "version": str(item.get("resourceVersion") or item.get("version") or ""),
                "description": str(item.get("description") or metadata.get("description") or ""),
                "tags": list(item.get("tags") or []),
                "capabilities": list(item.get("capabilities") or []),
            }
        )
    return {"items": rows}
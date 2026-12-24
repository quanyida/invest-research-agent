from fastapi import APIRouter, Request

from api_service.api.dependencies import require_principal
from packages.local_tools import tool_catalog

router = APIRouter(prefix="/api/v1", tags=["catalog"])


@router.get("/tools")
def list_tools(request: Request) -> dict:
    """Expose display metadata only, never connection details."""
    require_principal(request)
    return {"items": list(tool_catalog())}

from fastapi import APIRouter, Request

from api_service.api.dependencies import require_principal
from packages.local_skills import local_skills

router = APIRouter(prefix="/api/v1", tags=["catalog"])


@router.get("/tools")
def list_tools(request: Request) -> dict:
    """Expose display metadata only, never connection details."""
    require_principal(request)
    return {"items": [
        {"name": path.name, "kind": "skill", "version": str(doc["version"]),
         "description": str(doc["description"]), "tags": [], "capabilities": list(ops)}
        for path, doc, ops in local_skills()
    ]}

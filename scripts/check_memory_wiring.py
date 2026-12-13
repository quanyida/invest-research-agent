"""Memory V3 read-path smoke check.

Set MEMORY_SERVICE_URL, CHECK_USER_ID and CHECK_TENANT_ID. Optionally set
API_SERVICE_URL, AGENT_INTERNAL_TOKEN and CHECK_REQUEST_ID to verify L1 source read.
"""
from __future__ import annotations

import asyncio
import os

import httpx


async def main() -> None:
    base = os.getenv("MEMORY_SERVICE_URL", "http://127.0.0.1:8765").rstrip("/")
    user_id = os.getenv("CHECK_USER_ID", "").strip()
    tenant_id = os.getenv("CHECK_TENANT_ID", "").strip()
    if not user_id or not tenant_id:
        raise SystemExit("请设置 CHECK_USER_ID 和 CHECK_TENANT_ID（必须是项目中的真实 UUID）")

    async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
        health = await client.get(f"{base}/health")
        health.raise_for_status()
        print("HEALTH:", health.json())

        context = await client.post(f"{base}/v3/context", json={
            "user_id": user_id, "tenant_id": tenant_id,
            "query": "用户的投资风格、风险偏好和最近关注的股票",
            "task_type": "chat", "budget": 1800,
        })
        context.raise_for_status()
        payload = context.json()
        print("L4 CONTEXT:", payload.get("counts"), "chars=", len(payload.get("text") or ""))
        print(payload.get("text") or "<empty>")

        search = await client.post(f"{base}/v3/search", json={
            "user_id": user_id, "tenant_id": tenant_id,
            "query": "NVDA 投资观点",
            "task_type": "chat", "budget": 1800,
        })
        search.raise_for_status()
        print("L2 SEARCH:", search.json().get("count"), "hits")

    request_id = os.getenv("CHECK_REQUEST_ID", "").strip()
    api_base = os.getenv("API_SERVICE_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.getenv("AGENT_INTERNAL_TOKEN", "").strip()
    if request_id and token:
        async with httpx.AsyncClient(timeout=20.0, trust_env=False) as client:
            response = await client.post(f"{api_base}/internal/v1/messages/by-ids",
                json={"request_ids": [request_id], "limit": 100}, headers={
                    "x-internal-token": token, "x-tenant-id": tenant_id, "x-user-id": user_id})
            response.raise_for_status()
            print("L1 SOURCE READ:", response.json().get("count"), "messages")


if __name__ == "__main__":
    asyncio.run(main())

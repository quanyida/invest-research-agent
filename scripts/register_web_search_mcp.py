"""把 web-search MCP 注册到 Nacos AI Registry。

默认读取本地 MCP 地址 ``http://127.0.0.1:8770/mcp``。
重复执行时同版本会跳过；发布新版本用 ``--version``。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentscope.mcp import HttpMCPConfig, MCPClient  # noqa: E402
from packages.env import load_dotenv  # noqa: E402
from packages.nacos_client import NacosClient, NacosError  # noqa: E402

NAME = "web-search"
DESCRIPTION = "通用网页与新闻搜索（Tavily / 博查 / Google News RSS 兜底）"


async def _discover_tools(url: str, token: str) -> list[dict]:
    headers = {"Authorization": token} if token else None
    client = MCPClient(
        name=NAME,
        is_stateful=False,
        mcp_config=HttpMCPConfig(url=url, headers=headers, timeout=30.0),
        execution_timeout=30.0,
    )
    await client.connect()
    try:
        discovered = await client.list_tools()
    finally:
        await client.close()

    tools: list[dict] = []
    for tool in discovered:
        raw = getattr(tool, "_tool", None)
        upstream = getattr(raw, "name", None) or getattr(tool, "name", "")
        if not upstream:
            continue
        tools.append(
            {
                "name": str(upstream),
                "description": str(
                    getattr(raw, "description", None)
                    or getattr(tool, "description", "")
                    or ""
                ),
                "inputSchema": getattr(raw, "inputSchema", None)
                or getattr(tool, "input_schema", None)
                or {"type": "object", "properties": {}},
                "annotations": {"readOnlyHint": True},
            }
        )
    return tools


def _spec(name: str, url: str, description: str, version: str, token: str) -> dict:
    endpoint = {
        "type": "DIRECT",
        "protocol": "mcp-streamable",
        "endpointType": "DIRECT",
        "endpointData": url,
    }
    if token:
        endpoint["headers"] = [
            {"name": "Authorization", "value": token, "isSecret": True}
        ]
    return {
        "name": name,
        "protocol": "mcp-streamable",
        "frontProtocol": "mcp-streamable",
        "description": description,
        "versionDetail": {"version": version, "is_latest": True},
        "remoteServerConfig": {"frontEndpointConfigList": [endpoint]},
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="1.0.1")
    parser.add_argument(
        "--url",
        default=os.getenv("WEB_SEARCH_MCP_URL", "http://127.0.0.1:8770/mcp"),
    )
    parser.add_argument(
        "--token",
        default=os.getenv("WEB_SEARCH_MCP_TOKEN", ""),
        help="MCP 端点鉴权头；无鉴权留空",
    )
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    client = NacosClient(
        os.getenv("NACOS_SERVER_ADDR", "127.0.0.1:8848"),
        context_path=os.getenv("NACOS_CONTEXT_PATH", "/nacos"),
        namespace=os.getenv("NACOS_NAMESPACE", ""),
        username=os.getenv("NACOS_USERNAME", ""),
        password=os.getenv("NACOS_PASSWORD", ""),
        access_token=os.getenv("NACOS_ACCESS_TOKEN", ""),
        timeout=10.0,
    )
    client.login()
    namespace = client.namespace or "public"
    headers = {"Authorization": f"Bearer {client.access_token}"} if client.access_token else {}

    try:
        detail = client.mcp_detail(NAME)
    except (NacosError, httpx.HTTPStatusError):
        detail = None
    if detail and str(detail.get("version") or "") == args.version:
        print(f"skip   {NAME} v{args.version} (already registered)")
        return 0

    tools = asyncio.run(_discover_tools(args.url, args.token))
    if not tools:
        print(f"fail   {NAME} no tools discovered from {args.url}")
        return 1

    payload = {
        "namespaceId": namespace,
        "mcpName": NAME,
        "serverSpecification": json.dumps(
            _spec(NAME, args.url, DESCRIPTION, args.version, args.token),
            ensure_ascii=False,
        ),
        "toolSpecification": json.dumps(
            {"tools": tools, "toolsMeta": {}}, ensure_ascii=False
        ),
        "createDraft": "false",
    }
    response = httpx.post(
        f"{client.base_url}/v3/client/ai/mcp",
        data=payload,
        headers=headers,
        timeout=20.0,
    )
    if response.status_code >= 300:
        print(f"fail   {NAME} http={response.status_code} {response.text[:200]}")
        return 1
    print(f"ok     {NAME} v{args.version} -> {args.url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
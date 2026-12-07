"""为已注册的 iFinD MCP 补充工具级 readOnlyHint 并发布新版本。

Nacos 的 MCP 详情本身支持 ``toolSpec``。脚本先连接真实 MCP 拉取工具
schema，再把 ``annotations.readOnlyHint=true`` 写入 toolSpec，最后发布
一个新版本。工具清单不写死，后续 iFinD 新增工具会一并带上。

重复执行同一版本会跳过；升级用 ``--version``。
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
from scripts.register_ifind_mcp import SERVERS  # noqa: E402

async def _tools(name: str, detail: dict) -> list[dict]:
    remote = detail.get("remoteServerConfig")
    remote = remote if isinstance(remote, dict) else {}
    endpoints = remote.get("frontEndpointConfigList") or []
    endpoint = next(
        (item for item in endpoints if isinstance(item, dict) and item.get("endpointData")),
        None,
    )
    if endpoint is None:
        raise RuntimeError(f"{name}: no front endpoint")
    headers = {
        str(item.get("name")): str(item.get("value"))
        for item in (endpoint.get("headers") or [])
        if isinstance(item, dict) and item.get("name") and item.get("value") is not None
    }
    client = MCPClient(
        name=name,
        is_stateful=False,
        mcp_config=HttpMCPConfig(
            url=str(endpoint["endpointData"]),
            headers=headers or None,
            timeout=30.0,
        ),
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

def _server_spec(detail: dict, version: str) -> dict:
    return {
        "name": detail.get("name"),
        "protocol": detail.get("protocol") or "mcp-streamable",
        "frontProtocol": detail.get("frontProtocol") or "mcp-streamable",
        "description": detail.get("description") or "",
        "versionDetail": {"version": version, "is_latest": True},
        "remoteServerConfig": detail.get("remoteServerConfig") or {},
        "enabled": bool(detail.get("enabled", True)),
    }

async def _run(args: argparse.Namespace) -> int:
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

    selected = {part.strip() for part in args.only.split(",") if part.strip()}
    names = [name for _, (name, _, _) in SERVERS.items() if not selected or name in selected]
    failed = 0
    for name in names:
        try:
            detail = client.mcp_detail(name)
        except (NacosError, httpx.HTTPStatusError) as exc:
            print(f"fail   {name} detail {type(exc).__name__}")
            failed += 1
            continue
        if str(detail.get("version") or "") == args.version:
            print(f"skip   {name} v{args.version} (already registered)")
            continue
        try:
            tools = await _tools(name, detail)
        except Exception as exc:  # noqa: BLE001 - 单个 MCP 失败不拖垮其他服务
            print(f"fail   {name} tools {type(exc).__name__}: {str(exc)[:120]}")
            failed += 1
            continue
        if not tools:
            print(f"fail   {name} no tools")
            failed += 1
            continue
        payload = {
            "namespaceId": namespace,
            "mcpName": name,
            "serverSpecification": json.dumps(
                _server_spec(detail, args.version), ensure_ascii=False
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
            timeout=30.0,
        )
        if response.status_code >= 300:
            print(f"fail   {name} http={response.status_code} {response.text[:200]}")
            failed += 1
            continue
        print(f"ok     {name} v{args.version} tools={len(tools)}")
    return 1 if failed else 0

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="1.0.2")
    parser.add_argument("--only", default="", help="逗号分隔的 MCP 名称")
    return asyncio.run(_run(parser.parse_args()))

if __name__ == "__main__":
    raise SystemExit(main())
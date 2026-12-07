"""把同花顺 iFinD 的远端 MCP 服务登记到 Nacos AI Registry。

只读取本地 Skill 配置里的 token，不向 stdout 输出任何凭证。重复执行时，
已存在相同版本的 MCP 会被跳过；轮换 token 时用 ``--version`` 发布新版本。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packages.env import load_dotenv  # noqa: E402
from packages.nacos_client import NacosClient, NacosError  # noqa: E402

BASE = "https://api-mcp.51ifind.com:8643/ds-mcp-servers"
SERVERS: dict[str, tuple[str, str, str]] = {
    "stock": (
        "ifind-stock",
        f"{BASE}/hexin-ifind-ds-stock-mcp",
        "同花顺 iFinD 股票行情、财务报表与公司资料",
    ),
    "fund": (
        "ifind-fund",
        f"{BASE}/hexin-ifind-ds-fund-mcp",
        "同花顺 iFinD 基金净值、持仓与业绩数据",
    ),
    "edb": (
        "ifind-edb",
        f"{BASE}/hexin-ifind-ds-edb-mcp",
        "同花顺 iFinD 宏观经济指标（EDB）",
    ),
    "news": (
        "ifind-news",
        f"{BASE}/hexin-ifind-ds-news-mcp",
        "同花顺 iFinD 新闻资讯、公告与舆情",
    ),
    "bond": (
        "ifind-bond",
        f"{BASE}/hexin-ifind-ds-bond-mcp",
        "同花顺 iFinD 债券行情、条款与估值",
    ),
    "global_stock": (
        "ifind-global-stock",
        f"{BASE}/hexin-ifind-ds-global-stock-mcp",
        "同花顺 iFinD 港股、美股等全球股票数据",
    ),
    "index": (
        "ifind-index",
        f"{BASE}/hexin-ifind-ds-index-mcp",
        "同花顺 iFinD 指数行情、成分与估值",
    ),
    "future": (
        "ifind-future",
        f"{BASE}/hexin-ifind-ds-futures-mcp",
        "同花顺 iFinD 期货行情与合约数据",
    ),
    "enterprise": (
        "ifind-enterprise",
        f"{BASE}/kuaicha-enterprise-mcp",
        "同花顺快查企业工商、股权与经营数据",
    ),
    "law": (
        "ifind-law",
        f"{BASE}/hexin-law-mcp",
        "同花顺法律法规、司法案例与合规数据",
    ),
}

def _token() -> str:
    path = ROOT / "skills" / "ifind-finance-data" / "config" / "mcp_config.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    token = str(data.get("auth_token") or "").strip()
    if not token:
        raise SystemExit(f"auth_token missing in {path}")
    return token

def _spec(name: str, url: str, description: str, version: str, token: str) -> dict:
    return {
        "name": name,
        "protocol": "mcp-streamable",
        "frontProtocol": "mcp-streamable",
        "description": description,
        "versionDetail": {"version": version, "is_latest": True},
        "remoteServerConfig": {
            "frontEndpointConfigList": [
                {
                    "type": "DIRECT",
                    "protocol": "mcp-streamable",
                    "endpointType": "DIRECT",
                    "endpointData": url,
                    "headers": [
                        {"name": "Authorization", "value": token, "isSecret": True}
                    ],
                }
            ]
        },
    }

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--only", default="", help="逗号分隔的服务 key")
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    token = _token()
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
    selected = {part.strip() for part in args.only.split(",") if part.strip()}
    headers = {"Authorization": f"Bearer {client.access_token}"} if client.access_token else {}

    failed = 0
    for key, (name, url, description) in SERVERS.items():
        if selected and key not in selected:
            continue
        try:
            detail = client.mcp_detail(name)
        except (NacosError, httpx.HTTPStatusError):
            detail = None
        if detail and str(detail.get("version") or "") == args.version:
            print(f"skip   {name} v{args.version} (already registered)")
            continue
        payload = {
            "namespaceId": namespace,
            "mcpName": name,
            "serverSpecification": json.dumps(
                _spec(name, url, description, args.version, token), ensure_ascii=False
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
            failed += 1
            print(f"fail   {name} http={response.status_code} {response.text[:200]}")
            continue
        print(f"ok     {name} v{args.version}")
    return 1 if failed else 0

if __name__ == "__main__":
    raise SystemExit(main())
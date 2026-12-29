import asyncio
import json
from types import SimpleNamespace

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pandas as pd

from app.data import AKShareProvider
from app.server import build_app


def test_native_mcp_http_discovery_and_query(tmp_path):
    def respond(symbol: str = "600519"):
        return pd.DataFrame([{"证券": symbol, "值": 12}])

    app = build_app(tmp_path, provider=AKShareProvider(SimpleNamespace(stock_research_report_em=respond)))

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8093") as http:
                assert (await http.get("/health")).json()["interfaces"] >= 392
                async with streamable_http_client("http://127.0.0.1:8093/mcp", http_client=http) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        tools = {t.name for t in (await session.list_tools()).tools}
                        assert tools == {"search_interfaces", "describe_interface", "get_data", "search_research_reports",
                                         "search_disclosures", "download_document", "grep_document", "read_document"}
                        result = await session.call_tool("get_data", {"name": "stock_research_report_em",
                                                                     "params": {"symbol": "600519"}})
                        assert not result.is_error
                        payload = result.structured_content or json.loads(result.content[0].text)
                        assert payload["data"]["rows"][0]["证券"] == "600519"
                        error = await session.call_tool("get_data", {"name": "nonexistent", "params": {}})
                        assert error.is_error and "UNKNOWN_INTERFACE" in error.content[0].text
    asyncio.run(run())
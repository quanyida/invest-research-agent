import asyncio
import json
from types import SimpleNamespace

import httpx2 as httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pandas as pd

from app.data import AKShareProvider
from app.server import build_app
from app.business.contracts import FAMILIES


def test_native_mcp_http_business_contract(tmp_path):
    def respond(symbol: str = "SH600519"):
        return pd.DataFrame([{"SECURITY_CODE":symbol[2:],"REPORT_DATE":"2026-09-30","TOTAL_OPERATE_INCOME":12}])
    app=build_app(tmp_path,provider=AKShareProvider(SimpleNamespace(stock_profit_sheet_by_report_em=respond)))

    async def run():
        transport=httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport,base_url="http://127.0.0.1:8093") as http:
                health=(await http.get("/health")).json()
                assert health["interfaces"]==392 and health["business_tools"]==41
                async with streamable_http_client("http://127.0.0.1:8093/mcp",http_client=http) as streams:
                    async with ClientSession(streams[0],streams[1]) as session:
                        await session.initialize()
                        tools={t.name:t for t in (await session.list_tools()).tools}
                        assert set(tools)==set(FAMILIES)|{"search_documents","download_document","grep_document","read_document"}
                        assert len(tools)==41
                        tool=tools["get_financial_statements"]
                        assert "request" in tool.input_schema["properties"]
                        query={"view":"company_history","symbol":"001270","statement":"income",
                               "start_date":"20260930","fields":["total_operating_revenue"]}
                        result=await session.call_tool("get_financial_statements",{"request":query})
                        assert not result.is_error,result.content
                        payload=result.structured_content or json.loads(result.content[0].text)
                        assert payload["result"]["records"][0]["values"]["TOTAL_OPERATE_INCOME"]==12
                        assert payload["parts"][0]["envelope"]["meta"]["parameters"]=={"symbol":"SZ001270"}
                        assert payload["result"]["records"][0]["source_ref"]=="source_1"
                        assert "evidence_id" not in payload["result"]["records"][0]
                        bad=await session.call_tool("get_financial_statements",{"request":{**query,"name":"stock_value_em"}})
                        assert bad.is_error
                        old=await session.call_tool("get_data",{"name":"stock_value_em","params":{}})
                        assert old.is_error
    asyncio.run(run())

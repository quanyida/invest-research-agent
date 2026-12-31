"""Real AKShare -> native MCP -> persistent document smoke. No fixed fake data."""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.server import build_app


async def smoke(root):
    app = build_app(root, timeout=60)
    transport = httpx2.ASGITransport(app=app)
    base_url = "http://127.0.0.1:8093"
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=transport, base_url=base_url, timeout=75) as http:
            async with streamable_http_client(base_url + "/mcp", http_client=http) as streams:
                async with ClientSession(*streams) as mcp:
                    await mcp.initialize()

                    async def call(name, /, **arguments):
                        result = await mcp.call_tool(name, arguments)
                        if result.is_error:
                            raise RuntimeError(name + ": " + result.content[0].text)
                        return result.structured_content or json.loads(result.content[0].text)

                    entry = await call("describe_interface", name="stock_research_report_em")
                    assert entry["name"] == "stock_research_report_em"
                    found = await call("search_documents", symbol="688155",kind="research_report",published_from="20260101",published_to="20261231",limit=5)
                    assert found["data"]["type"] == "document_reference"
                    refs = found["data"]["references"]
                    assert len(refs) >= 1
                    print("DISCOVERY_OK", len(refs), flush=True)
                    doc = await call("download_document", reference_id=refs[0]["reference_id"])
                    assert doc["parse_status"] == "parsed", doc["parse_status"]
                    repeated = await call("download_document", reference_id=refs[0]["reference_id"])
                    assert repeated["document_id"] == doc["document_id"] and repeated["cache_hit"]
                    print("DOWNLOAD_DEDUP_OK", doc["file_sha256"], flush=True)
                    hits = await call("grep_document", document_id=doc["document_id"], query="公司")
                    matching = hits.get("matches") or hits.get("hits") or []
                    assert matching, sorted(hits)
                    index = matching[0].get("section") or matching[0].get("section_index") or matching[0].get("page")
                    assert isinstance(index, int) and index > 0
                    result = await call("read_document", document_id=doc["document_id"], start=index, end=index)
                    section = result["data"]["sections"][0]
                    assert section["page"] >= 1 and "公司" in section["text"]
                    assert result["source"]["source_url"]
                    print("PAGE_QUOTE_OK", section["page"], len(section["text"]), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="investment-platform-smoke-") as root:
        asyncio.run(smoke(Path(root)))
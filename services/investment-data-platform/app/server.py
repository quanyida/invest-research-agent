"""Loopback-only stateless MCP entry point for the data platform."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
import os
from pathlib import Path
import time
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.responses import JSONResponse

from app.data import AKShareProvider, Cache, Catalog, DataError, DataService
from app.documents import DocumentError, DocumentService

Pos = Annotated[int, Field(ge=1)]
Offset = Annotated[int, Field(ge=0, le=10_000_000)]
Limit = Annotated[int, Field(ge=1, le=100)]
Rows = Annotated[int, Field(ge=1, le=500)]
Query = Annotated[str, Field(min_length=1, max_length=250)]
MAX_JOBS = 4
LOG = logging.getLogger(__name__)

DISCOVERY = {
    "stock_research_report_em": ("报告PDF链接", "报告名称", "股票代码", "股票简称", "日期"),
    "stock_zh_a_disclosure_report_cninfo": ("公告链接", "公告标题", "代码", "简称", "公告时间"),
    "stock_zh_a_disclosure_relation_cninfo": ("公告链接", "公告标题", "代码", "简称", "公告时间"),
}


class BoundedCalls:
    def __init__(self, timeout):
        self.executor = ThreadPoolExecutor(max_workers=MAX_JOBS, thread_name_prefix="data-platform")
        self.slots = asyncio.BoundedSemaphore(MAX_JOBS)
        self.timeout = timeout

    async def call(self, fn, *args, **kwargs):
        try:
            await asyncio.wait_for(self.slots.acquire(), min(2, self.timeout))
        except TimeoutError:
            raise ToolError("BUSY: too many concurrent provider requests") from None
        loop = asyncio.get_running_loop()
        start = time.monotonic()
        job = loop.run_in_executor(self.executor, lambda: fn(*args, **kwargs))
        def done(future):
            self.slots.release()
            if not future.cancelled():
                future.exception()
        job.add_done_callback(done)
        try:
            return await asyncio.wait_for(asyncio.shield(job), self.timeout)
        except TimeoutError:
            raise ToolError("TIMEOUT: provider or file operation did not complete in time") from None
        except (DataError, DocumentError) as exc:
            raise ToolError(f"{exc.code}: {exc.detail}") from None
        finally:
            LOG.info("tool=%s duration_ms=%d", fn.__name__, round((time.monotonic() - start) * 1000))


def build_app(root: Path, *, catalog=None, provider=None, document_service=None, timeout=30):
    catalog = catalog or Catalog(Path(__file__).parent / "providers" / "catalog.json")
    data = DataService(catalog, provider or AKShareProvider(), Cache(root))
    docs = document_service or DocumentService(root / "documents")
    jobs = BoundedCalls(timeout)
    mcp = MCPServer("investment-data-platform")
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=True)

    def locate(result, interface):
        fields = DISCOVERY.get(interface)
        if not fields:
            return result
        url, title, code, company, released = fields
        refs = []
        for row in result["data"].get("rows", []):
            if not isinstance(row, dict) or not row.get(url):
                continue
            try:
                refs.append(docs.register({"url": row[url], "title": row.get(title), "symbol": row.get(code),
                                           "company_name": row.get(company), "report_date": row.get(released),
                                           "source": "eastmoney" if interface == "stock_research_report_em" else "cninfo",
                                           "interface": interface}))
            except DocumentError as exc:
                LOG.warning("reference_rejected interface=%s error_code=%s", interface, exc.code)
                result["quality"]["warnings"].append("DOCUMENT_REFERENCE_REJECTED")
        raw_data = {key: value for key, value in result["data"].items() if key != "type"}
        # Keep the workflow-critical IDs ahead of the potentially wide original rows.
        result["data"] = {"type": "document_reference", "references": refs, **raw_data}
        return result

    def query_data(name, params, offset, max_rows, cache_mode):
        return locate(data.get_data(name, params, offset, max_rows, cache_mode), name)

    @mcp.tool(annotations=read_only)
    async def search_interfaces(query: Annotated[str, Field(max_length=250)] = "", limit: Limit = 20) -> dict:
        """Search the complete pinned AKShare stock catalog by interface or keyword."""
        return catalog.search(query, limit)

    @mcp.tool(annotations=read_only)
    async def describe_interface(name: Query) -> dict:
        """Describe one exact interface: source, documented parameters, defaults and return fields."""
        try:
            return catalog.get(name)
        except DataError as exc:
            raise ToolError(f"{exc.code}: {exc.detail}") from None

    @mcp.tool(annotations=read_only)
    async def get_data(name: Query, params: dict[str, Any], offset: Offset = 0,
                       max_rows: Rows = 40, cache_mode: str = "normal") -> dict:
        """Call a single allowlisted official interface; describe its parameters first. Page without truncating the cache."""
        return await jobs.call(query_data, name, params, offset, max_rows, cache_mode)

    @mcp.tool(annotations=read_only)
    async def search_research_reports(symbol: Query) -> dict:
        """Find Eastmoney individual-stock research reports. Returns reference_id values for download."""
        return await jobs.call(query_data, "stock_research_report_em", {"symbol": symbol}, 0, 40, "normal")

    @mcp.tool(annotations=read_only)
    async def search_disclosures(params: dict[str, Any]) -> dict:
        """Find CNInfo disclosure files. Use stock_zh_a_disclosure_report_cninfo's documented params."""
        return await jobs.call(query_data, "stock_zh_a_disclosure_report_cninfo", params, 0, 40, "normal")

    @mcp.tool(annotations=read_only)
    async def download_document(reference_id: Query) -> dict:
        """Download a registered trusted reference_id. Returns document_id and parse status; never accepts arbitrary URLs."""
        return await jobs.call(docs.download, reference_id)

    @mcp.tool(annotations=read_only)
    async def grep_document(document_id: Query, query: Query, limit: Annotated[int, Field(ge=1, le=50)] = 20) -> dict:
        """Search parsed text by keyword; use the matched locators with read_document."""
        return await jobs.call(docs.grep, document_id, query, limit)

    @mcp.tool(annotations=read_only)
    async def read_document(document_id: Query, start: Pos = 1, end: Pos | None = None, char_offset: Offset = 0) -> dict:
        """Read a bounded range of located document sections, preserving original page or sheet and row."""
        output = await jobs.call(docs.read, document_id, start, end, char_offset=char_offset)
        source = {key: output.get(key) for key in ("title", "source", "source_url", "url", "source_id", "file_sha256", "file_version")}
        if source["source_url"] is None:
            source["source_url"] = source["url"]
        return {"meta": {"request_id": document_id, "interface": "read_document"},
                "data": {"type": "document_excerpt", **output}, "source": source,
                "quality": {"status": "valid" if output.get("sections") else "empty", "warnings": []}}

    app = mcp.streamable_http_app(stateless_http=True, json_response=True, max_request_body_size=32768)

    async def health(_request):
        return JSONResponse({"status": "ok", "catalog_sha": catalog.commit, "interfaces": len(catalog.entries)})
    app.add_route("/health", health, methods=["GET"])
    return app


def create_app():
    logging.basicConfig(level=logging.INFO)
    for logger in ("httpx", "httpx2", "httpcore", "httpcore2"):
        logging.getLogger(logger).setLevel(logging.WARNING)
    root = Path(os.getenv("DATA_PLATFORM_ROOT", "data"))
    timeout = float(os.getenv("DATA_PLATFORM_TIMEOUT", "30"))
    if not 0 < timeout <= 120:
        raise ValueError("DATA_PLATFORM_TIMEOUT must be in (0, 120]")
    return build_app(root, timeout=timeout)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_app(), host="127.0.0.1", port=int(os.getenv("DATA_PLATFORM_PORT", "8093")), workers=1)

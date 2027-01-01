"""Loopback-only stateless MCP entry point for the data platform."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
import os
from pathlib import Path
import time
from typing import Annotated, Any, Literal
from app.business.contracts import FAMILIES, native_request_type, family_description
from app.business.query import execute as execute_business
from app.business.documents import search_documents as query_documents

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

    def register_business(endpoint):
        # MCPServer 2.3.0 uses the actual callable annotation to generate
        # the Pydantic input schema. Every variant forbids extra properties.
        async def query(request, offset: Offset = 0, limit: Limit = 24, refresh: bool = False) -> dict:
            values=request.model_dump(exclude_unset=True)
            route=FAMILIES[endpoint].get(values.pop("view"))
            if route is None:
                raise ToolError("INVALID_ARGUMENTS: unknown business view")
            return await jobs.call(execute_business, data, endpoint, route.spec, values,
                                   offset=offset, limit=limit, refresh=refresh)
        query.__annotations__["request"]=native_request_type(endpoint)
        mcp.add_tool(query, name=endpoint, description=family_description(endpoint),
                     annotations=read_only)

    for endpoint in FAMILIES:
        register_business(endpoint)

    @mcp.tool(annotations=read_only)
    async def search_documents(symbol: Query, kind: Literal["research_report","announcement","investor_activity"],
                               published_from: Query, published_to: Query, market: Literal["A","HK"]="A",
                               category: str | None = None, keyword: str | None = None,
                               institution: str | None = None, offset: Offset = 0, limit: Limit = 5,
                               refresh: bool = False) -> dict:
        """Find trusted report or announcement references by issuer and publication date. Results are discovery only, not citation evidence; use the selected reference_id with download_document to inspect the original."""
        return await jobs.call(query_documents, data, docs, symbol, kind, published_from, published_to,
                               market=market, category=category, keyword=keyword, institution=institution,
                               offset=offset, limit=limit, refresh=refresh)

    @mcp.tool(annotations=read_only)
    async def download_document(reference_id: Query) -> dict:
        """Download a trusted reference_id; returns document_id and parse status, not citation evidence. When parsed, locate relevant text with grep_document or read a known position with read_document. Never accepts arbitrary URLs."""
        return await jobs.call(docs.download, reference_id)

    @mcp.tool(annotations=read_only)
    async def grep_document(document_id: Query, query: Query, limit: Annotated[int, Field(ge=1, le=50)] = 20) -> dict:
        """Locate relevant parsed document positions by keyword. Matches/snippets are NOT citation evidence. Before using document content in an answer, call read_document with the relevant next_actions arguments to obtain original text and a registered Evidence ID. Choose relevant positions; no match is not proof of absence."""
        return await jobs.call(docs.grep, document_id, query, limit)

    @mcp.tool(annotations=read_only)
    async def read_document(document_id: Query, start: Pos = 1, end: Pos | None = None, char_offset: Offset = 0) -> dict:
        """Read original document text to obtain citation evidence. Use grep_document next_actions or a known position; start/end are inclusive document positions (PDF pages, XLSX nonblank-row sequence, not sheet row numbers). Cite only Evidence IDs actually returned by the Agent evidence layer; never invent a document/page citation."""
        output = await jobs.call(docs.read, document_id, start, end, char_offset=char_offset)
        source = {key: output.get(key) for key in ("title", "source", "source_url", "url", "source_id", "file_sha256", "file_version")}
        if source["source_url"] is None:
            source["source_url"] = source["url"]
        return {"meta": {"request_id": document_id, "interface": "read_document"},
                "data": {"type": "document_excerpt", **output}, "source": source,
                "quality": {"status": "valid" if output.get("sections") else "empty", "warnings": []}}

    app = mcp.streamable_http_app(stateless_http=True, json_response=True, max_request_body_size=32768)

    async def health(_request):
        return JSONResponse({"status": "ok", "catalog_sha": catalog.commit, "interfaces": len(catalog.entries), "business_tools": len(FAMILIES)+4})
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

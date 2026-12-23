import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from agentscope.message import ToolResultState

from agent_service.agents.budget import Budget
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.skills import sec_edgar
from agent_service.skills.http import functions
from packages.local_skills import local_skills, parse_operations

ROOT = Path(__file__).resolve().parents[1]
ACCESSION = "0001628280-25-003063"
URL = "https://www.sec.gov/Archives/edgar/data/1318605/000162828025003063/tsla-20241231.htm"
FIXTURE_HTML = """
<h2 id="management">Item 7. Management's Discussion</h2>
<p>Our total revenues consist of automotive sales and related services.</p>
<div style="display:none"><p>total revenues private hidden text</p></div>
<script>total revenues script content</script><ix:hidden><p>total revenues hidden xbrl</p></ix:hidden>
<table id="income">
<tr><th></th><th>Year ended December 31, 2024</th><th>2023</th></tr>
<tr id="revenue-row"><td>Total revenues</td><td>97,690</td><td>96,773</td></tr>
</table>
"""
ARGS = {"ticker_or_cik": "TSLA", "form": "10-K", "fiscal_year": 2024, "query": "total revenues"}


def hist(doc="tsla-20241231.htm"):
    return {"form": ["10-K", "10-K/A", "10-Q"], "reportDate": ["2024-12-31", "2024-12-31", "2024-09-30"],
            "filingDate": ["2025-01-29", "2025-02-18", "2024-10-22"],
            "accessionNumber": [ACCESSION, "0001628280-25-003064", "0001628280-24-003062"],
            "primaryDocument": [doc, "amendment.htm", "quarter.htm"]}


def handler(request, *, document=FIXTURE_HTML, doc="tsla-20241231.htm", redirect=False):
    assert request.method == "GET"
    assert not request.url.query
    if str(request.url) == "https://www.sec.gov/files/company_tickers.json":
        return httpx.Response(200, json={"0": {"cik_str": 1318605, "ticker": "TSLA"}})
    if str(request.url) == "https://data.sec.gov/submissions/CIK0001318605.json":
        return httpx.Response(200, json={"cik": "0001318605", "name": "Tesla, Inc.",
                                         "filings": {"recent": hist(doc), "files": []}})
    if str(request.url) == URL:
        if redirect:
            return httpx.Response(302, headers={"Location": "https://example.invalid/secret"})
        return httpx.Response(200, text=document, headers={"content-type": "text/html; charset=utf-8"})
    raise AssertionError(f"unexpected request: {request.url}")


@pytest.fixture(autouse=True)
def no_sleep_or_stale_cache(monkeypatch):
    monkeypatch.setattr(sec_edgar, "_tickers_cache", None)
    monkeypatch.setattr(sec_edgar, "_next_request", 0.0)
    async def done(*args):
        return None
    monkeypatch.setattr(sec_edgar.asyncio, "sleep", done)


@pytest.mark.asyncio
async def test_official_paths_and_actual_row_with_exact_provenance():
    seen = []
    def record(request):
        seen.append(str(request.url))
        return handler(request)
    async with httpx.AsyncClient(transport=httpx.MockTransport(record)) as c:
        data = await sec_edgar.inspect_filing(c, **ARGS)
    assert seen == ["https://www.sec.gov/files/company_tickers.json",
                    "https://data.sec.gov/submissions/CIK0001318605.json", URL]
    assert data["filing"] == {"entity": "Tesla, Inc.", "ticker_or_cik": "TSLA", "cik": "0001318605",
                               "form": "10-K", "accession": ACCESSION, "report_period": "2024-12-31",
                               "filed_date": "2025-01-29", "url": URL}
    row = data["results"][0]["anchors"][0]
    assert row["kind"] == "table_row"
    assert row["url"] == URL + "#revenue-row"
    assert row["row_label"] == "Total revenues"
    assert row["section"] == "Item 7. Management's Discussion"
    assert "Year ended December 31, 2024" in row["table_header"]
    assert row["quote"] == "Total revenues | 97,690 | 96,773"
    assert all(x not in str(data) for x in ("private hidden text", "script content", "hidden xbrl"))


@pytest.mark.asyncio
async def test_resolution_explicit_empty_never_asserts_disclosure_absence():
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        wrong_filing_date = await sec_edgar.inspect_filing(
            c, ticker_or_cik="1318605", form="10-K", query="total revenues", report_period="2025-01-29")
        no_hit = await sec_edgar.inspect_filing(c, **(ARGS | {"query": "pomegratanium"}))
    assert wrong_filing_date == {"status": "filing_not_found", "results": []}
    assert no_hit["status"] == "no_matching_excerpt" and no_hit["results"] == []
    assert no_hit["filing"]["report_period"] == "2024-12-31"


@pytest.mark.parametrize("document", ["../../index.htm", "http://evil.test/edgar.htm", "a.htm?foo=1", "file.pdf"])
@pytest.mark.asyncio
async def test_never_follows_forged_submission_paths(document):
    def response(req):
        assert req.url.host == "data.sec.gov"
        return handler(req, doc=document)
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
        data = await sec_edgar.inspect_filing(c, **(ARGS | {"ticker_or_cik": "1318605"}))
    assert data["status"] == "filing_not_found"


@pytest.mark.asyncio
async def test_no_redirect_and_size_caps():
    def redirect(req):
        return handler(req, redirect=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(redirect), follow_redirects=False) as c:
        with pytest.raises(httpx.HTTPStatusError) as error:
            await sec_edgar.inspect_filing(c, **ARGS)
        assert error.value.response.status_code == 302
    class Chunked(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"123456"
            yield b"12345"
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, stream=Chunked(), headers={"content-type": "text/html"})
    )) as c:
        with pytest.raises(sec_edgar.FilingReadError, match="response_too_large"):
            await sec_edgar._fetch(c, sec_edgar.WWW, "/document.htm", 10, {"text/html"})


@pytest.mark.asyncio
async def test_archive_selector_distinguishes_filing_date_and_period():
    filename = "CIK0001318605-submissions-001.json"
    async def response(req):
        if req.url.path.endswith(filename):
            return httpx.Response(200, json=hist())
        if req.url.path.startswith("/submissions"):
            return httpx.Response(200, json={"cik": 1318605, "name": "Tesla, Inc.", "filings": {
                "recent": {k: [] for k in hist()}, "files": [
                    {"name": filename, "filingFrom": "2025-01-15", "filingTo": "2025-06-01"},
                    {"name": "../../forged.json", "filingFrom": "2025-01-15", "filingTo": "2025-06-01"},
                ]}})
        return handler(req)
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as c:
        assert (await sec_edgar.inspect_filing(c, **ARGS))["filing"]["url"] == URL


@pytest.mark.asyncio
async def test_skill_entrypoint_respects_discovery_provenance_audit_and_budget(monkeypatch):
    monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    assert "sec-filings" not in {path.name for path, _, _ in local_skills()}
    monkeypatch.setenv("SEC_EDGAR_USER_AGENT", "Isolated Test test@example.invalid")
    assert "sec-filings" in {path.name for path, _, _ in local_skills()}
    pkg = ROOT / "skills" / "sec-filings" / "http.json"
    ops = parse_operations(json.loads(pkg.read_text("utf8")))
    ctx = SimpleNamespace(operations=ops, allowed_tools=list(ops), allowed_permissions=("read",),
                          settings=SimpleNamespace(tool_timeout_seconds=10),
                          budget=Budget(timeout_seconds=60, max_tools=3), collector=EvidenceCollector(turn=1))
    async def lookup(**args):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await sec_edgar.inspect_filing(c, **args)
    monkeypatch.setattr(sec_edgar, "read", lookup)
    tool = next(functions(ctx))

    async def call(**kwargs):
        return [chunk async for chunk in await tool(**kwargs)][0]

    result = await call(**ARGS)
    assert result.state == ToolResultState.SUCCESS
    assert ACCESSION in result.content[0].text and "97,690" in result.content[0].text
    evidence = ctx.collector.public_evidences()
    assert len(evidence) == 1 and evidence[0]["source_url"] == URL
    assert evidence[0]["period_end"] == "2024-12-31"
    assert evidence[0]["source_published_at"] == "2025-01-29"
    empty = await call(**(ARGS | {"query": "pomegratanium"}))
    assert "no_matching_excerpt" in empty.content[0].text and len(ctx.collector.public_evidences()) == 1
    assert (await call(**(ARGS | {"report_period": "2024-12-31"}))).state == ToolResultState.ERROR
    assert "TOOL_LIMIT" in (await call(**ARGS)).content[0].text

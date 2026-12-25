import io
import time
from types import SimpleNamespace

import httpx
import pytest
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.message import ToolResultState
from agentscope.model import OpenAIChatModel
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.run_context import build_run_context
from agent_service.skills import filing_pdf as pdf

URL = "https://static.cninfo.com.cn/finalpage/2022-03-30/1212731480.PDF"


def context(permissions=("read",), max_tools=8):
    return build_run_context(
        SimpleNamespace(run_type="chat"),
        SimpleNamespace(tool_allowed_permissions=permissions, tool_max_calls_per_run=max_tools),
    )


def make_pdf(*rows):
    writer = PdfWriter()
    for line in rows:
        p = writer.add_blank_page(width=612, height=792)
        p[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }),
            }),
        })
        contents = DecodedStreamObject()
        contents.set_data(f"BT /F1 12 Tf 30 740 Td ({line}) Tj ET".encode("ascii"))
        p.replace_contents(contents)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_cninfo_announcements_resolve_without_fetching_html():
    detail = ("http://www.cninfo.com.cn/new/disclosure/detail?stockCode=900948"
              "&announcementId=1212731480&orgId=gssh0900948&announcementTime=2022-03-30")
    assert pdf._official_url(detail) == URL
    for bad in (detail + "&announcementId=1", detail.replace("2022-03-30", "2022-02-30")):
        with pytest.raises(pdf.FilingError, match="INVALID_FILING_URL"):
            pdf._official_url(bad)


def test_historical_official_url_upgraded_and_fragment_not_sent():
    assert pdf._official_url(URL.replace("https:", "http:") + "#page=86") == URL


@pytest.mark.parametrize("url", [
    "file:///tmp/annual.pdf", "https://static.cninfo.com.cn.example.org/finalpage/report.pdf",
    "https://static.cninfo.com.cn@127.0.0.1/finalpage/report.pdf",
    "https://static.cninfo.com.cn:443/finalpage/report.pdf",
    "https://static.cninfo.com.cn/finalpage/../report.pdf",
    "https://static.cninfo.com.cn/finalpage/report.pdf?x=1",
    "https://static.cninfo.com.cn/other/report.pdf",
])
def test_only_expected_disclosure_locations(url):
    with pytest.raises(pdf.FilingError, match="INVALID_FILING_URL"):
        pdf._official_url(url)


def test_parser_locates_page_preserves_row_and_supports_page_lookup():
    data = make_pdf("Report cover", "2021 net cash flows from investing -1,075,750,034.18")
    result = pdf._read(data, "netcashflowsfrominvesting", None, time.monotonic() + 10)
    assert result == (2, False, True, [(2, "2021 net cash flows from investing -1,075,750,034.18")])
    assert pdf._read(data, "", 1, time.monotonic() + 10)[3] == [(1, "Report cover")]
    with pytest.raises(pdf.FilingError, match="FILING_PAGE_OUT_OF_RANGE"):
        pdf._read(data, "", 3, time.monotonic() + 10)


@pytest.mark.asyncio
async def test_registered_separately_from_system_and_read_only():
    assert pdf.functions(context(permissions=())) == []
    ctx = context()
    tools = pdf.functions(ctx)
    # Test the same Toolkit/model schema preparation as the worker, without web search.
    ctx.operations.clear()
    ctx.allowed_tools = [pdf.TOOL_NAME]
    agent = Agent(
        name="test", system_prompt="BASE",
        model=OpenAIChatModel(credential=OpenAICredential(api_key="test"), model="test"),
        toolkit=AgentScopeRunner._toolkit(None, ctx, tools),
    )
    wire = await agent._prepare_model_input()
    assert {s["function"]["name"] for s in wire["tools"]} == {pdf.TOOL_NAME}
    assert wire["messages"][0].get_text_content() == "BASE"
    assert tools[0].is_read_only


@pytest.mark.asyncio
async def test_pdf_tool_records_citations_for_real_excerpts_not_misses(monkeypatch):
    calls = []
    async def fetch(url, timeout):
        calls.append(url)
        assert url == URL
        return make_pdf("Cover", "Net cash flow 42", "Net cash flow 19")
    monkeypatch.setattr(pdf, "_fetch", fetch)
    ctx = context(max_tools=2)
    tool, = pdf.functions(ctx)
    result = await tool.call(url=URL, keyword="net cash flow")
    assert result.state == ToolResultState.SUCCESS
    assert "[E1-1]" in result.content[0].text and "[E1-2]" in result.content[0].text
    assert [r["source_url"] for r in ctx.collector.public_evidences()] == [
        URL + "#page=2", URL + "#page=3",
    ]
    miss = await tool.call(url=URL, keyword="other")
    assert miss.state == ToolResultState.SUCCESS
    assert "[E1-" not in miss.content[0].text
    assert (await tool.call(url=URL, page=2)).state == ToolResultState.ERROR
    assert len(ctx.collector.public_evidences()) == 2
    assert calls == [URL]


@pytest.mark.asyncio
async def test_no_text_has_no_evidence(monkeypatch):
    async def fetch(*args):
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        buf = io.BytesIO()
        writer.write(buf)
        return buf.getvalue()
    monkeypatch.setattr(pdf, "_fetch", fetch)
    ctx = context()
    result = await pdf.functions(ctx)[0].call(url=URL, page=1)
    assert result.state == ToolResultState.ERROR
    assert "FILING_NO_TEXT_LAYER" in result.content[0].text
    assert not ctx.collector.public_evidences()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,headers,body,error", [
    (302, {"location": "https://example.org/test.pdf"}, b"", httpx.HTTPStatusError),
    (200, {"content-type": "text/html"}, b"<html>", pdf.FilingError),
    (200, {"content-type": "application/pdf"}, b"not PDF", pdf.FilingError),
    (200, {"content-type": "application/pdf", "content-length": "101"}, b"", pdf.FilingError),
    (200, {"content-type": "application/pdf"}, b"%PDF-" + b"x"*100, pdf.FilingError),
])
async def test_bounded_fetch(monkeypatch, status, headers, body, error):
    client = httpx.AsyncClient
    seen = []
    async def reply(request):
        seen.append(str(request.url))
        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield body
        return httpx.Response(status, headers=headers, stream=Body())
    monkeypatch.setattr(pdf, "MAX_BYTES", 100)
    monkeypatch.setattr(pdf.httpx, "AsyncClient",
                        lambda **kw: client(transport=httpx.MockTransport(reply), **kw))
    with pytest.raises(error):
        await pdf._fetch(URL, 5)
    assert seen == [URL]

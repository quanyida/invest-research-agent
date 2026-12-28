import io
import json
import socket
import time
from types import SimpleNamespace

import pytest
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches

from agent_service.tools.loader import ToolLoader
from agent_service.agents.run_context import build_run_context
from agent_service.file_workspace import downloader as net
from agent_service.file_workspace.parsers import extract, identify
from agent_service.file_workspace.workspace import Workspace
from agent_service.tools.tool.file_workspace import adapter as tools
from agent_service.skills import filing_pdf
from tests.test_filing_pdf import URL as OFFICIAL, make_pdf

URL = "https://example.org/dataset"


def deadline():
    return time.monotonic() + 15


def file_bytes(doc):
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()


def provider(data, mime="text/markdown", calls=None):
    def fetch(url, until, **kwargs):
        if calls is not None:
            calls.append(url)
        return data, mime, url
    return fetch


def workspace(tmp_path, user="user", tenant="tenant", conversation="conversation", ttl=60):
    return Workspace(tmp_path, tenant, user, conversation, ttl=ttl)


def test_parsers_cover_pdf_docx_pptx_and_xlsx():
    pdf = extract(make_pdf("Cover", "Lease liability 42"), "pdf", deadline())
    assert pdf[1] == {"location": {"page": 2}, "text": "Lease liability 42"}
    doc = Document()
    doc.add_heading("Financials", 1)
    doc.add_paragraph("Lease liability")
    blocks = extract(file_bytes(doc), "docx", deadline())
    assert blocks[1]["location"] == {"paragraph": 2, "heading": "Financials"}
    slide = Presentation()
    page = slide.slides.add_slide(slide.slide_layouts[6])
    page.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text = "Lease liability"
    assert extract(file_bytes(slide), "pptx", deadline())[0]["location"] == {"slide": 1}
    book = Workbook()
    book.active.title = "Cash"
    book.active.append(["Metric", "2022", "2021"])
    book.active.append(["Lease liability", 42, 41])
    assert extract(file_bytes(book), "xlsx", deadline())[1]["location"] == {"sheet":"Cash","row":2,"cells":"A2:C2"}


def test_cross_process_store_versions_scope_and_search(tmp_path):
    ws = workspace(tmp_path)
    a = ws.ingest(URL, "report", deadline(), fetch=provider("# 财报\n一年内到期的租 赁负债 42\n".encode()))
    worker = workspace(tmp_path)
    b = worker.ingest(URL, "report", deadline(), fetch=provider(b"# Report\nUpdated", calls=[]))
    assert b["version"] == 2 and b["file_id"] != a["file_id"]
    same = worker.ingest(URL, "report", deadline(), fetch=provider(b"# Report\nUpdated"))
    assert same["file_id"] == b["file_id"]
    alias = worker.ingest(URL + "/alias", None, deadline(), fetch=provider(b"# Report\nUpdated"))
    assert alias["sha256"] == b["sha256"]
    assert len(list(worker.path.glob("*.blob"))) == 2
    hit = worker.grep("租赁负债", a["file_id"], False, 30, 0, 4, deadline())["hits"][0]
    assert hit["location"]["heading"] == "财报"
    assert "42" in worker.read(a["file_id"], hit["location"], 0, 3500)["excerpt"]
    assert worker.list(0, 8)["total"] == 3
    for other in (workspace(tmp_path, user="another"), workspace(tmp_path, tenant="another"),
                  workspace(tmp_path, conversation="another")):
        assert other.list(0, 8)["total"] == 0
        with pytest.raises(net.WorkspaceError, match="FILE_NOT_FOUND"):
            other.read(a["file_id"], {}, 0, 10)


def test_file_size_ttl_and_no_full_text(tmp_path, monkeypatch):
    ws = workspace(tmp_path, ttl=3)
    body = ("x" * 100_000 + "TAIL").encode()
    a = ws.ingest(URL, None, deadline(), fetch=provider(body, "text/plain"))
    result = ws.read(a["file_id"], {}, 0, 100)
    assert len(result["excerpt"]) == 100 and result["next_offset"] == 100
    assert "TAIL" not in result["excerpt"]
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 10)
    ws.cleanup()
    assert ws.list(0, 8)["total"] == 0
    assert not list(ws.path.glob("*.blob"))
    assert not list(ws.path.glob("*.parsed.json"))


def test_xlsx_range(tmp_path):
    book = Workbook()
    book.active.append(["Metric", "2022", "2021"])
    book.active.append(["Lease liability", 42, 41])
    ws = workspace(tmp_path)
    doc = ws.ingest(URL, "report.xlsx", deadline(), fetch=provider(file_bytes(book), "application/octet-stream"))
    part = ws.read(doc["file_id"], {"sheet": "Sheet", "cells": "B2:C2"}, 0, 100)
    assert part["excerpt"] == "2\t42\t41"


@pytest.mark.parametrize("url", ["file:///tmp/test", "http://example.org/test", "https://127.0.0.1/test",
    "https://user@example.org/test", "https://example.org:8080/test", "https://example.org\\@elsewhere.org/"])
def test_rejects_unsafe_urls_without_network(url):
    with pytest.raises(net.WorkspaceError, match="FILE_URL_DENIED"):
        net.validate_url(url)


def test_rejects_disallowed_destination_before_socket(monkeypatch):
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443))])
    with pytest.raises(net.WorkspaceError, match="FILE_DESTINATION_DENIED"):
        net.download(URL, deadline())


def test_checks_redirect_destination_and_download_size(monkeypatch):
    def dns(host, *a, **kw):
        ip = "93.184.216.34" if host == "example.org" else "10.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]
    monkeypatch.setattr(net.socket, "getaddrinfo", dns)
    connected = []
    class Fake:
        def __init__(self, host, address, family, timeout):
            connected.append((host, address[0]))
        def request(self, *a, **kw): pass
        def close(self): pass
        def getresponse(self):
            return SimpleNamespace(status=302, getheader=lambda key, default=None: "https://other.example/private")
    monkeypatch.setattr(net, "_PinnedConnection", Fake)
    with pytest.raises(net.WorkspaceError, match="FILE_DESTINATION_DENIED"):
        net.download(URL, deadline())
    assert connected == [("example.org", "93.184.216.34")]
    Fake.getresponse = lambda self: SimpleNamespace(status=200, getheader=lambda key, default=None: {
        "Content-Length": str(net.MAX_BYTES+1)}.get(key, default))
    with pytest.raises(net.WorkspaceError, match="FILE_TOO_LARGE"):
        net.download(URL, deadline())


def test_format_mime_mismatch_and_invalid_bytes():
    with pytest.raises(net.WorkspaceError, match="FILE_FORMAT_UNSUPPORTED"):
        identify(b"not a PDF", "application/pdf", "test.pdf")
    with pytest.raises(net.WorkspaceError, match="FILE_FORMAT_UNSUPPORTED"):
        extract(b"<html>Not a text document</html>", "txt", deadline())


def context(root, user="user"):
    return build_run_context(
        SimpleNamespace(run_type="chat", tenant_id="tenant", user_id=user, conversation_id="conversation"),
        SimpleNamespace(file_workspace_root=str(root), tool_allowed_permissions=("read",), tool_max_calls_per_run=8),
    )


@pytest.mark.asyncio
async def test_toolkit_pdf_workflow_cross_run_citations_and_legacy_reuse(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(tools, "download", provider(make_pdf("Cover", "Lease liability 18,216,907.71"),
                                                     "application/pdf", calls))
    async def unexpected_fetch(*args):
        pytest.fail("legacy reader should use the scoped PDF")
    monkeypatch.setattr(filing_pdf, "_fetch", unexpected_fetch)
    first = context(tmp_path)
    first.operations.clear()
    registered = list(ToolLoader().python_tools(first))
    first.allowed_tools = [tool.name for tool in registered]
    toolkit = await ToolLoader().toolkit(first)
    schema_names = {s["function"]["name"] for s in await toolkit.get_tool_schemas()}
    assert schema_names == {"download_file", "grep", "read_file", "list_files", "calculate_evidence"}
    detail = ("http://www.cninfo.com.cn/new/disclosure/detail?stockCode=900948"
              "&announcementId=1212731480&orgId=gssh0900948&announcementTime=2022-03-30")
    def named(ctx, name):
        return next(tool for tool in ToolLoader().python_tools(ctx) if tool.name == name)
    doc = json.loads((await named(first, "download_file").call(url=detail)).content[0].text)
    second = context(tmp_path)
    docs = json.loads((await named(second, "list_files").call()).content[0].text)
    assert docs["files"][0]["file_id"] == doc["file_id"]
    hits = json.loads((await named(second, "grep").call(query="Lease liability", file_id=doc["file_id"])).content[0].text)
    result = await named(second, "read_file").call(file_id=doc["file_id"], location=hits["hits"][0]["location"])
    answer = json.loads(result.content[0].text)
    assert "18,216,907.71" in answer["excerpt"] and answer["location"]["page"] == 2
    citations = second.collector.public_evidences()
    assert any(c["source_url"] == OFFICIAL + "#page=2" and c["file_sha256"] == doc["sha256"] for c in citations)
    assert len({c["source_id"] for c in citations}) == 1
    assert citations[0]["source_document_url"] == OFFICIAL
    assert citations[0]["source_document_title"] == doc["filename"]
    assert all(c["file_location"]["page"] == 2 for c in citations)
    again = json.loads((await named(second, "grep").call(query="Lease liability", file_id=doc["file_id"])).content[0].text)
    assert again["hits"][0]["evidence_id"] == hits["hits"][0]["evidence_id"]
    assert len(second.collector.public_evidences()) == len(citations)
    legacy = await filing_pdf.functions(second)[0].call(url=OFFICIAL, page=2)
    assert "18,216,907.71" in legacy.content[0].text
    assert calls == [OFFICIAL]
    denial = await named(context(tmp_path, "other"), "read_file").call(file_id=doc["file_id"])
    assert "FILE_NOT_FOUND" in denial.content[0].text

def test_other_worker_process_reads_same_workspace(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    ws = workspace(tmp_path)
    doc = ws.ingest(URL, "file.md", deadline(), fetch=provider(b"# Figure\nLease liability 42"))
    code = (
        "import sys; from agent_service.file_workspace.workspace import Workspace; "
        "w=Workspace(sys.argv[1], 'tenant', 'user', 'conversation'); "
        "print(w.read(sys.argv[2], {}, 0, 500)['excerpt'])"
    )
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "PYTHONUTF8"}}
    roots = [str(Path(__file__).resolve().parents[1] / "services/agent-service")]
    if os.environ.get("PYTHONPATH"):
        roots.append(os.environ["PYTHONPATH"])
    env.update(PYTHONPATH=os.pathsep.join(roots), PYTHONDONTWRITEBYTECODE="1")
    run = subprocess.run([sys.executable, "-c", code, str(tmp_path), doc["file_id"]],
                         env=env, text=True, capture_output=True, timeout=15, check=True)
    assert "Lease liability 42" in run.stdout


def test_download_timeout_is_typed(monkeypatch):
    monkeypatch.setattr(net, "_addresses", lambda host: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])
    def cannot_connect(*args):
        raise TimeoutError
    monkeypatch.setattr(net, "_PinnedConnection", cannot_connect)
    with pytest.raises(net.WorkspaceError, match="FILE_TIMEOUT"):
        net.download(URL, deadline())


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt,location", [("md", {"heading": "Financials"}), ("pptx", {"slide": 1})])
async def test_tool_sequence_for_other_file_sources(tmp_path, monkeypatch, fmt, location):
    if fmt == "md":
        blob, mime = b"# Financials\nLease liability 42", "text/markdown"
    else:
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text = "Lease liability 42"
        blob, mime = file_bytes(deck), "application/octet-stream"
    monkeypatch.setattr(tools, "download", provider(blob, mime))
    ctx = context(tmp_path)
    registered = {tool.name: tool for tool in ToolLoader().python_tools(ctx)}
    async def call(name, **kwargs):
        out = await registered[name].call(**kwargs)
        return json.loads(out.content[0].text)
    doc = await call("download_file", url=URL)
    hits = (await call("grep", query="Lease liability", file_id=doc["file_id"]))["hits"]
    found = await call("read_file", file_id=doc["file_id"], location=hits[0]["location"])
    assert "42" in found["excerpt"] and location.items() <= found["location"].items()
    assert found["evidence_id"].startswith("E1-")


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_runtime_does_not_advertise_retired_filing_tool(tmp_path, monkeypatch, enabled):
    monkeypatch.delenv("AKTOOLS_MCP_URL", raising=False)
    ctx = context(tmp_path if enabled else "")
    ctx.operations.clear()
    toolkit = await ToolLoader().toolkit(ctx)
    names = {t["function"]["name"] for t in await toolkit.get_tool_schemas()}
    expected = {"calculate_evidence"} | ({"download_file", "grep", "read_file", "list_files"} if enabled else set())
    assert names == expected
    assert "read_filing_pdf" not in names

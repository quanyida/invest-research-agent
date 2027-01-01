import io
import socket
import time
from types import SimpleNamespace

import pytest
import yaml
from packages import tool_manifest as manifest
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches

from agent_service.tools.loader import ToolLoader
from agent_service.agents.run_context import build_run_context
from agent_service.file_workspace import downloader as net
from agent_service.file_workspace.parsers import extract, identify
from agent_service.file_workspace.workspace import Workspace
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
async def test_retired_workspace_cache_remains_readable_without_agent_tools(tmp_path, monkeypatch):
    calls = []
    async def unexpected_fetch(*args):
        pytest.fail("legacy reader should use the scoped PDF")
    monkeypatch.setattr(filing_pdf, "_fetch", unexpected_fetch)
    detail = ("http://www.cninfo.com.cn/new/disclosure/detail?stockCode=900948"
              "&announcementId=1212731480&orgId=gssh0900948&announcementTime=2022-03-30")
    official = filing_pdf._official_url(detail)
    assert official == OFFICIAL
    ws = workspace(tmp_path)
    doc = ws.ingest(official, None, deadline(), official=True,
                    fetch=provider(make_pdf("Cover", "Lease liability 18,216,907.71"),
                                   "application/pdf", calls))
    worker = workspace(tmp_path)
    assert worker.list(0, 8)["files"][0]["file_id"] == doc["file_id"]
    hits = worker.grep("Lease liability", doc["file_id"], False, 140, 0, 4, deadline())["hits"]
    answer = worker.read(doc["file_id"], hits[0]["location"], 0, 2400)
    assert "18,216,907.71" in answer["excerpt"] and answer["location"]["page"] == 2
    second = context(tmp_path)
    legacy = await filing_pdf.functions(second)[0].call(url=OFFICIAL, page=2)
    assert "18,216,907.71" in legacy.content[0].text
    assert calls == [OFFICIAL]
    with pytest.raises(net.WorkspaceError, match="FILE_NOT_FOUND"):
        workspace(tmp_path, user="other").read(doc["file_id"], {}, 0, 100)
    # The old file remains on disk; none of its handling functions are model tools.
    second.operations.clear()
    toolkit = await ToolLoader().toolkit(second)
    assert {s["function"]["name"] for s in await toolkit.get_tool_schemas()} == {"calculate_evidence"}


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


@pytest.mark.parametrize("fmt,location", [("md", {"heading": "Financials"}), ("pptx", {"slide": 1})])
def test_legacy_file_formats_remain_readable_offline(tmp_path, fmt, location):
    if fmt == "md":
        blob, mime = b"# Financials\nLease liability 42", "text/markdown"
    else:
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text = "Lease liability 42"
        blob, mime = file_bytes(deck), "application/octet-stream"
    ws = workspace(tmp_path)
    doc = ws.ingest(URL, None, deadline(), fetch=provider(blob, mime))
    hits = ws.grep("Lease liability", doc["file_id"], False, 140, 0, 4, deadline())["hits"]
    found = ws.read(doc["file_id"], hits[0]["location"], 0, 2400)
    assert "42" in found["excerpt"] and location.items() <= found["location"].items()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_runtime_does_not_advertise_retired_file_tools(tmp_path, monkeypatch, enabled):
    monkeypatch.delenv("AKTOOLS_MCP_URL", raising=False)
    ctx = context(tmp_path if enabled else "")
    ctx.operations.clear()
    toolkit = await ToolLoader().toolkit(ctx)
    names = {t["function"]["name"] for t in await toolkit.get_tool_schemas()}
    assert names == {"calculate_evidence"}
    retired = {"download_file", "grep", "read_file", "list_files", "read_filing_pdf"}
    assert retired.isdisjoint(names | set(ctx.allowed_tools))
    assert retired.isdisjoint(spec["name"] for spec in yaml.safe_load(manifest.REGISTRY.read_text("utf8"))["tools"])

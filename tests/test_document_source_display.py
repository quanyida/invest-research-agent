"""Reference rendering on the same public SSE and history contracts."""
from pathlib import Path
from uuid import uuid4

import pytest

from agent_service.agents.evidence_collector import public_evidence_payload
from agent_service.infrastructure.events.persist import _evidence_row
from api_service.api.routes.conversations import _evidence_payload
from tests.test_answer_display import ASSETS, WEB, check_stream
import asyncio
import sys


@pytest.fixture
def browser_subprocess_policy(monkeypatch):
    if sys.platform == "win32":
        monkeypatch.setattr(asyncio, "new_event_loop", asyncio.ProactorEventLoop)


def document(seq, *, name="research", page=1, version=1, url=True):
    href = f"https://example.org/{name}.pdf"
    return {
        "id": f"E4-{seq}", "citation_id": f"E4-{seq}", "seq": seq,
        "channel": "mcp", "source_kind": "structured", "source_interface": "read_document",
        "source_title": "Report", "source_document_title": name,
        "source_document_url": href if url else None,
        "source_url": f"{href}#page={page}" if url else None,
        "file_sha256": "a" * 64, "file_version": version, "file_location": {"page": page},
        "_file_reference": "doc_" + "b" * 64, "raw_text": f"Page {page} of {name}",
    }


def public_rows(e):
    row = _evidence_row(uuid4(), uuid4(), uuid4(), e)
    return public_evidence_payload(e), _evidence_payload(row, turn=4)


def test_document_transport_preserves_provenance_without_changing_evidence():
    e = document(12, page=8, version=3)
    live, stored = public_rows(e)
    for key in ("citation_id", "document_id", "source_url", "source_document_url",
                "file_sha256", "file_version", "file_location"):
        assert live[key] == stored[key]
    assert stored["citation_id"] == "E4-12"
    assert stored["document_id"] == e["_file_reference"]
    assert stored["source_url"].endswith("#page=8")
    assert "_file_reference" not in stored
    assert "_file_reference" in e
    bad = document(13) | {"_file_reference": r"C:\private\document.pdf"}
    assert all("document_id" not in item for item in public_rows(bad))


def test_browser_mixed_sources_only_uses_cited_segments(browser_subprocess_policy):
    pw_sync = pytest.importorskip("playwright.sync_api")
    with pw_sync.sync_playwright() as pw:
        channel = None if Path(pw.chromium.executable_path).exists() else "msedge"
        try:
            browser = pw.chromium.launch(channel=channel)
        except pw_sync.Error:
            pytest.skip("No Chromium or Edge")
        page = browser.new_page()
        article = page.locator("article")
        files = [
            document(7, name="research", page=1),  # unused duplicate reading
            document(8, name="disclosure", page=1),  # unused duplicate reading
            document(12, name="research", page=1),
            document(13, name="research", page=2),
            document(14, name="disclosure", page=1),
            document(15, name="disclosure", page=2),
            document(16, name="research", page=2, version=2),
            document(17, name="local", url=False) | {"file_location": {"sheet": "Balance sheet", "cells": "A1:F20"}},
            document(18, name="unused", page=2),
            document(19, name="invalid", url=False) | {"_file_reference": "", "file_sha256": None},
            document(20) | {"channel": "memory"},
            document(21) | {"error_code": "FAILED"},
            document(22) | {"source_url": "javascript:alert(1)", "source_document_url": None, "_file_reference": ""},
        ]
        table = {
            "citation_id": "E4-23", "channel": "mcp", "source_kind": "structured",
            "source_provider": "akshare", "source_interface": "stock_market",
            "presentation": {"type": "table", "columns": [{"key": "close"}], "rows": [[42]]},
        }
        legacy = {
            "citation_id": "E4-24", "channel": "mcp", "source_kind": "structured",
            "source_identity_version": 1, "source_type": "api", "source_id": "aktools",
            "source_title": "AKTools / market", "raw_excerpt": "Market figure",
        }
        snapshots = list(zip(*(public_rows(e) for e in files)))
        # Simulate legacy records that retained URL/hash/version but not document_id.
        snapshots = [list(rows) for rows in snapshots]
        # Failed tool outcomes are never persisted; inject a malformed wire entry instead.
        for rows in snapshots:
            rows[11]["error_code"] = "FAILED"
        for e in snapshots[1][:7]:
            e.pop("document_id", None)
        observed = []
        for evidence in snapshots:
            # Reset document just as a refresh would, then supply the history wire shape.
            page.set_content("<article><div></div></article>")
            for js in ("markdown-it.min.js", "answer.js"):
                page.add_script_tag(path=str(ASSETS / js))
            evidence = [*evidence, table, legacy, *WEB, None]
            def render(text):
                article.evaluate("(row, args) => renderAnswer(row.firstChild, ...args)", [text, evidence])
            render("One file [E4-12][E4-13]")
            assert article.locator(".source-row").count() == 1
            assert article.locator(".source-segment").count() == 2
            render("Reports [E4-12][E4-13][E4-14][E4-15]")
            assert article.locator(".source-row").count() == 2
            render("Mixed [E4-12][E4-13][E4-14][E4-15] [E4-23] [E4-24] [E3-6]")
            refs = article.locator(".answer-text .citation-pill")
            sources = article.locator(".answer-sources .source-row")
            assert refs.all_inner_texts() == ["1", "1", "2", "2", "3", "4", "5"]
            assert sources.count() == 5
            assert sources.nth(0).locator(":scope > a").get_attribute("href") == "https://example.org/research.pdf"
            assert sources.nth(1).locator(":scope > a").get_attribute("href") == "https://example.org/disclosure.pdf"
            refs.nth(1).click()
            seg = article.locator(".source-popup:popover-open .source-segment > a")
            assert "E4-13" in seg.inner_text()
            assert seg.get_attribute("href").endswith("research.pdf#page=2")
            popup = article.locator(".source-popup:popover-open")
            page.context.route("https://example.org/**", lambda route: route.fulfill(body="document fixture"))
            with page.expect_popup() as target:
                seg.click()
            assert target.value.url.endswith("research.pdf#page=2")
            target.value.close()
            observed.append(sources.locator(".source-segment > a").evaluate_all(
                "xs => xs.map(a => [a.textContent, a.getAttribute('href')])"
            ))
            render("Revisions [E4-12][E4-16] local [E4-17] invalid [E4-19][E4-20][E4-21][E4-22]")
            assert refs.count() == sources.count() == 3
            assert not sources.nth(2).locator("a").count()
            assert "A1:F20" in sources.nth(2).locator(".source-segment").text_content()
            assert not page.locator("a[href^='javascript:']").count()
        assert observed[0] == observed[1]
        check_stream(page)
        browser.close()

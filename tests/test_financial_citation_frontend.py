"""Optional headless check of the actual citation component and history wire."""
import asyncio
from pathlib import Path
import sys

import pytest

from api_service.api.routes.conversations import _evidence_payload

ROOT = Path(__file__).resolve().parents[1]
UID = "e9c972da-c0d7-4d2d-9ee9-7abb0f987e81"
INTERFACE = "stock_profit_sheet_by_report_em"
URL = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?code=SZ001270&type=web"
EXAMPLE_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=sh600519#lrb-0"


def historical_platform_evidence(*, trusted=True):
    # This is the shape put into the row/payload by events.persist. Exercise
    # the API serializer so no browser test manufactures a citation ID.
    return _evidence_payload({
        "id": UID, "seq": 1, "channel": "mcp", "source_kind": "structured",
        "source_title": "Market data", "source_url": URL if trusted else EXAMPLE_URL,
        "raw_excerpt": "pe=44.77",
        "payload": {
            "source_provider": "akshare", "source_interface": INTERFACE,
            "source_link_kind": "query_subject" if trusted else None,
            "source_items": [{"title": "Market data", "url": EXAMPLE_URL}],
            "presentation": {"type": "table", "title": "Historical ratios"},
        },
    }, turn=1)


def test_history_api_labels_existing_platform_evidence_without_rewriting_source():
    row = historical_platform_evidence()
    assert row["id"] == UID and row["citation_id"] == "E1-1"
    assert row["source_url"] == URL and row["source_provider"] == "akshare"
    assert row["source_interface"] == INTERFACE and row["channel"] == "mcp"
    assert row["presentation"]["type"] == "table"


def test_historical_example_url_is_not_a_query_link():
    row = historical_platform_evidence(trusted=False)
    assert row["id"] == UID and row["citation_id"] == "E1-1"
    assert row["source_url"] is None and row["source_items"][0]["url"] is None
    assert row["presentation"]["type"] == "table"
    assert historical_platform_evidence()["source_items"][0]["url"] == URL


@pytest.fixture
def browser_subprocess_policy():
    # Some Worker tests select the Windows selector loop for psycopg. The
    # Playwright driver starts a subprocess and needs the proactor loop.
    prior = asyncio.get_event_loop_policy()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    try:
        yield
    finally:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(prior)


def test_frontend_displays_only_trusted_governed_table_citations(browser_subprocess_policy):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as instance:
        # Normal CI need not install a browser. Try its managed Chromium,
        # then desktop Edge for a real-browser local regression.
        try:
            browser = instance.chromium.launch(headless=True)
        except playwright.Error:
            try:
                browser = instance.chromium.launch(headless=True, channel="msedge")
            except playwright.Error:
                pytest.skip("no local Chromium or Edge for the optional frontend regression")
        page = browser.new_page()
        page.set_content('<main id="answer"></main>')
        for script in ("markdown-it.min.js", "answer.js"):
            page.add_script_tag(path=str(ROOT / "static" / "assets" / script))
        row = historical_platform_evidence()

        def render(evidence):
            page.evaluate(
                "(e) => renderAnswer(document.querySelector('#answer'), 'Value **44.77** [E1-1]', e)",
                evidence,
            )

        render([row])
        pill = page.locator(".citation-pill")
        assert pill.count() == 1
        pill.click()
        popup = page.locator(".source-popup")
        assert popup.is_visible() and "E1-1" in popup.inner_text()
        assert popup.locator("a").first.get_attribute("href") == URL
        for change in ({"channel": "unknown"}, {"source_kind": "memory"}, {"source_kind": "internal"},
                       {"source_provider": "other"}, {"error_code": "FAILED"}, {"empty_result": True}):
            render([row | change])
            assert pill.count() == 0
        # Replay an old persisted live event directly, bypassing the history API.
        legacy = row | {"source_link_kind": None, "source_url": EXAMPLE_URL,
                        "source_items": [{"title": "Market data", "url": EXAMPLE_URL}]}
        for item in (historical_platform_evidence(trusted=False), legacy):
            render([item])
            assert pill.count() == 1
            pill.click()
            assert popup.is_visible() and popup.locator("a").count() == 0
            assert page.locator(".source-row a").count() == 0
            assert page.evaluate("(e) => researchEvidenceLinks('E1-1', [e]).filter(x => x.tagName === 'A').length", item) == 0
        render([row | {"source_url": "javascript:alert(1)"}])
        pill.click()
        assert popup.locator("a").count() == 0
        browser.close()

"""Source pages must name the actual query subject, never a catalog example."""
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from app.data import AKShareProvider, Cache, Catalog, DataService
from app.source_links import query_source_url


CATALOG = Path(__file__).resolve().parents[1] / "app/providers/catalog.json"
NAME = "stock_profit_sheet_by_report_em"
RIGHT = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?code=SZ001270&type=web"
WRONG = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code=sh600519#lrb-0"
EXPECTED = {
    "stock_balance_sheet_by_report_em", "stock_balance_sheet_by_yearly_em",
    "stock_profit_sheet_by_report_em", "stock_profit_sheet_by_yearly_em", "stock_profit_sheet_by_quarterly_em",
    "stock_cash_flow_sheet_by_report_em", "stock_cash_flow_sheet_by_yearly_em", "stock_cash_flow_sheet_by_quarterly_em",
    "stock_zygc_em",
}


def record(code="001270", exchange="SZ"):
    return {"SECUCODE": code + "." + exchange, "SECURITY_CODE": code, "TOTAL_OPERATE_INCOME": 42}


def test_catalog_is_not_a_runtime_source_registry():
    catalog = Catalog(CATALOG)
    assert len(catalog.entries) == 392 and catalog.get(NAME)["source_url"] == WRONG
    rows = {"rows": [record()]}
    for name in catalog.entries:
        url = query_source_url(name, {"symbol": "SZ001270"}, rows)
        if name in EXPECTED:
            assert url and "code=SZ001270" in url and "600519" not in url
        else:
            assert url is None, name  # no URL guessed from path, date or sample query


@pytest.mark.parametrize("symbol,rows", [
    ("001270", [record()]), ("SH001270", [record()]), ("SZ001270&x=1", [record()]),
    ("SZ001270", []), ("SZ001270", [{"value": 42}]),
    ("SZ001270", [record("600519", "SH")]),
    ("SZ001270", [record(), record("600519", "SH")]),
    ("SZ001270", [{"SECUCODE": "001270.SH", "SECURITY_CODE": "001270"}]),
    ("SZ001270", [{"SECURITY_CODE": 1270}]),
    ("SZ001270", [record(), {"value": 1}]),
])
def test_missing_invalid_or_mismatched_subject_suppresses_url(symbol, rows):
    assert query_source_url(NAME, {"symbol": symbol}, {"rows": rows}) is None


def test_fresh_cache_and_page_are_query_specific(tmp_path):
    catalog = Catalog(CATALOG)
    calls = []
    def read(symbol: str = "SZ001270"):
        calls.append(symbol)
        exchange, code = symbol[:2].upper(), symbol[2:]
        return pd.DataFrame([record(code, exchange), record(code, exchange)])
    service = DataService(catalog, AKShareProvider(SimpleNamespace(**{NAME: read})), Cache(tmp_path / "cache"))
    first = service.read_adapter_page(NAME, {}, max_rows=1)
    second = service.read_adapter_page(NAME, {"symbol": "SZ001270"}, offset=1, max_rows=1)
    third = service.read_adapter_page(NAME, {"symbol": "SH600519"})
    assert first["source"]["source_url"] == second["source"]["source_url"] == RIGHT
    assert all(r["source"]["source_link_kind"] == "query_subject" for r in (first, second, third))
    assert second["meta"]["cache"]["hit"] and not first["meta"]["cache"]["hit"]
    assert third["source"]["source_url"].endswith("code=SH600519&type=web")
    assert calls == ["SZ001270", "SH600519"]
    assert catalog.get(NAME)["source_url"] == WRONG
    assert first["data"]["rows"][0]["SECURITY_CODE"] == "001270"


def test_wrong_row_outside_requested_page_cannot_hide_subject_mismatch(tmp_path):
    catalog = Catalog(CATALOG)
    def read(symbol: str):
        return pd.DataFrame([record(), record("600519", "SH")])
    service = DataService(catalog, AKShareProvider(SimpleNamespace(**{NAME: read})), Cache(tmp_path / "cache"))
    out = service.read_adapter_page(NAME, {"symbol": "SZ001270"}, max_rows=1)
    assert out["data"]["rows"][0]["SECURITY_CODE"] == "001270"
    assert out["source"]["source_url"] is None and out["source"]["source_link_kind"] is None

"""Per-interface offline contracts; these spies never claim live availability."""
from collections import Counter
from importlib.metadata import version
from inspect import Parameter, signature
import json
from pathlib import Path
from types import SimpleNamespace

import akshare
import pandas as pd
import pytest

from app.data import AKShareProvider, Cache, Catalog, DataService

CATALOG_PATH = Path(__file__).resolve().parents[1] / "app/providers/catalog.json"
RAW = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
ROWS = RAW["interfaces"]
PIN = "ab8af016925ab9aa0b02f366ac706e775cfa61b2"
EXPECTED_FILE_COUNTS = {
    "stock.md": 0, "stock_board.md": 46, "stock_finance.md": 49,
    "stock_flow.md": 64, "stock_holder.md": 36, "stock_issue.md": 43,
    "stock_other.md": 15, "stock_quote.md": 81, "stock_research.md": 38,
    "stock_valuation.md": 20,
}


@pytest.fixture(scope="module")
def live_signature_service(tmp_path_factory):
    return Catalog(CATALOG_PATH), Cache(tmp_path_factory.mktemp("stock-catalog-contracts"))


def test_catalog_counts_match_all_pinned_document_files():
    assert RAW["commit"] == PIN
    assert RAW["akshare_version"] == akshare.__version__ == version("akshare")
    assert {row["name"]: row["interface_count"] for row in RAW["files"]} == EXPECTED_FILE_COUNTS
    actual = Counter(row["doc_file"] for row in ROWS)
    assert {file_name: actual[file_name] for file_name in EXPECTED_FILE_COUNTS} == EXPECTED_FILE_COUNTS
    assert not (actual.keys() - EXPECTED_FILE_COUNTS.keys())
    assert len({row["name"] for row in ROWS}) == len(ROWS) == 392
    assert all(row["line"] >= 1 and row["source_line"] >= 1 and row["callable"] for row in ROWS)


@pytest.mark.parametrize("row", ROWS, ids=[row["name"] for row in ROWS])
def test_interface_schema_native_dispatch_and_envelope_offline(row, live_signature_service):
    catalog, cache = live_signature_service
    real_call = getattr(akshare, row["name"])
    actual_signature = signature(real_call)
    assert list(actual_signature.parameters) == [field["name"] for field in row["parameters"]]
    for field in row["parameters"]:
        provider_field = actual_signature.parameters[field["name"]]
        assert field["required"] == (provider_field.default is Parameter.empty)
        if field["default_known"]:
            assert field["default"] == provider_field.default
    calls = []

    def stand_in(**kw):
        calls.append(kw)
        return pd.DataFrame({"observed_value": [123.5, None]})

    stand_in.__signature__ = actual_signature
    provider = AKShareProvider(module=SimpleNamespace(**{row["name"]: stand_in}))
    svc = DataService(catalog, provider, cache)
    assert row["example_params"] is not None
    result = svc.get_data(row["name"], row["example_params"], max_rows=1, cache_mode="bypass")
    assert calls == [row["example_params"]]
    assert result["quality"]["status"] == "valid" and result["meta"]["cache"]["hit"] is False
    assert result["source"]["interface"] == result["meta"]["interface"] == row["name"]
    assert result["data"]["rows"] == [{"observed_value": 123.5}]
    assert result["data"]["page"]["total_rows"] == 2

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
    result = svc.read_adapter_page(row["name"], row["example_params"], max_rows=1, cache_mode="bypass")
    assert calls == [row["example_params"]]
    assert result["quality"]["status"] == "valid" and result["meta"]["cache"]["hit"] is False
    assert result["source"]["interface"] == result["meta"]["interface"] == row["name"]
    assert result["data"]["rows"] == [{"observed_value": 123.5}]
    assert result["data"]["page"]["total_rows"] == 2


@pytest.fixture(scope="module")
def catalog_service(tmp_path_factory):
    return Catalog(CATALOG_PATH), Cache(tmp_path_factory.mktemp("stock-catalog-returns"))


@pytest.mark.parametrize("row", ROWS, ids=[row["name"] for row in ROWS])
def test_interface_specific_return_contract_offline(row, catalog_service):
    """Documented structural fixture, not a substitution for live upstream output."""
    from app.data import TTL

    catalog, cache = catalog_service
    expected = row["response_type"]
    contract = row["field_contract"]
    assert row["cache_policy"] in TTL and row["data_category"]
    assert contract["mode"] in {"explicit", "variant", "dynamic"}
    params = row["example_params"]
    resolved = signature(getattr(akshare, row["name"])).bind(**params)
    resolved.apply_defaults()

    def fixture_cases():
        if contract["mode"] != "variant":
            yield params, contract["fields"]
            return
        for variant in contract["variants"]:
            selector = variant.get("selector")
            if selector:
                yield {**params, **{name: values[0] for name, values in selector.items()}}, variant["fields"]
            elif not any(v.get("selector") and
                         all(resolved.arguments.get(k) in values for k, values in v["selector"].items())
                         for v in contract["variants"]):
                yield params, variant["fields"]
        # Parameter-dependent variants without a complete documented selector can
        # still be exercised by the independent contract-unit tests.
        if not any(v.get("selector") for v in contract["variants"]):
            return

    cases = list(fixture_cases())
    assert cases, f"no concrete return-contract fixture for {row['name']}"
    for call_params, names in cases:
        observed = list(dict.fromkeys(names)) if names else []
        if expected == "table" or expected == "unknown" and observed:
            columns = observed or ["undocumented_fixture_column"]
            raw = pd.DataFrame([dict.fromkeys(columns, 1)])
        elif expected == "series":
            raw = pd.Series([1], index=["fixture"])
        elif expected == "object":
            raw = dict.fromkeys(observed or ["fixture_key"], 1)
        elif expected == "list":
            raw = ["fixture"]
        else:
            raw = pd.Series([1], index=["unknown_fixture"])
        actual_signature = signature(getattr(akshare, row["name"]))
        def stand_in(**_):
            return raw
        stand_in.__signature__ = actual_signature
        svc = DataService(catalog, AKShareProvider(SimpleNamespace(**{row["name"]: stand_in})), cache)
        result = svc.read_adapter_page(row["name"], call_params, cache_mode="bypass")
        check = result["quality"]["contract"]
        assert check["expected_type"] == expected
        assert check["type_status"] == ("unknown" if expected == "unknown" else "match")
        assert check["field_mode"] == contract["mode"]
        if contract["mode"] == "variant":
            from app.data_contract import assess

            # Independently exercise every catalog variant with no selector evidence.
            unresolved = assess(row, raw, {})
            assert unresolved["field_status"] == "unresolved_variant"
            effective = actual_signature.bind(**call_params)
            effective.apply_defaults()
            selected = [v for v in contract["variants"] if v.get("selector")
                        and all(k in effective.arguments and effective.arguments[k] in values
                                for k, values in v["selector"].items())]
            should_resolve = len(selected) == 1 and bool(selected[0]["fields"])
            assert check["field_status"] == ("match" if should_resolve else "unresolved_variant")
            if not should_resolve and contract["fields"]:
                assert check["common_field_status"] in {"match", "mismatch"}
        elif names and check["actual_type"] in {"table", "object"}:
            assert check["field_status"] == "match"
            assert check["documented_field_overlap"] == check["documented_field_count"] > 0
        elif not names:
            assert check["field_status"] == "dynamic"
        assert result["meta"]["cache"]["ttl_seconds"] == TTL[row["cache_policy"]]
        if expected == "table":
            assert result["data"]["type"] == (row["normalized_type"] or row["response_type"])

@pytest.mark.parametrize("name,category,policy,ttl,normalized", [
    ("stock_zh_a_spot_em", "realtime_quote", "realtime_quote", 30, "table"),
    ("stock_zh_a_hist_min_em", "intraday_quote", "intraday_quote", 60, "time_series"),
    ("stock_board_industry_hist_em", "historical_board", "historical_quote", 1800, "time_series"),
    ("stock_board_concept_hist_min_em", "intraday_board", "intraday_quote", 60, "time_series"),
    ("stock_fund_flow_sector_hist_em", "historical_flow", "historical_flow", 1800, "time_series"),
    ("stock_balance_sheet_by_report_em", "financial_statement", "financial_statement", 3600, "table"),
    ("stock_zh_a_gdhs_detail_em", "shareholder", "shareholder", 3600, "table"),
])
def test_pinned_historical_and_fundamental_cache_categories(name, category, policy, ttl, normalized):
    from app.data import TTL

    entry = Catalog(CATALOG_PATH).get(name)
    assert (entry["data_category"], entry["cache_policy"], entry["normalized_type"] or entry["response_type"]) == (category, policy, normalized)
    assert TTL[policy] == ttl

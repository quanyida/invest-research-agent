from concurrent.futures import ThreadPoolExecutor
from datetime import date, time
from decimal import Decimal
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from app.data import AKShareProvider, Cache, Catalog, DataError, DataService, normalize


@pytest.fixture
def fixture(tmp_path):
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps({"commit": "pinned", "files": ["stock_quote.md"], "interfaces": [
        {"name": name, "doc_file": "stock_quote.md", "description": "fixture", "cache_policy": "realtime_quote"}
        for name in ("stock_probe", "stock_alternative", "stock_empty", "stock_error")]}, ensure_ascii=False), "utf8")
    calls = []
    def read(symbol: str = "600519"):
        calls.append(symbol)
        return pd.DataFrame({"symbol": [symbol] * 50, "date": [date(2025, 1, 1)] * 50,
                             "decimal": [Decimal("9007199254740993.2500")] * 50, "nan": [float("nan")] * 50})
    def broken():
        raise RuntimeError("secret fixture; do not expose")
    clock = [100]
    service = DataService(Catalog(p), AKShareProvider(SimpleNamespace(
        stock_probe=read, stock_alternative=read, stock_empty=lambda: [], stock_error=broken)),
        Cache(tmp_path / "cache"), clock=lambda: clock[0])
    return service, calls, clock


def test_pagination_full_cache_defaults_and_different_inputs(fixture):
    svc, calls, _ = fixture
    a = svc.read_adapter_page("stock_probe", {}, offset=2, max_rows=3)
    b = svc.read_adapter_page("stock_probe", {"symbol": "600519"}, offset=40, max_rows=10)
    c = svc.read_adapter_page("stock_probe", {"symbol": "600001"})
    d = svc.read_adapter_page("stock_alternative", {"symbol": "600519"})
    assert not a["meta"]["cache"]["hit"] and b["meta"]["cache"]["hit"]
    assert not c["meta"]["cache"]["hit"] and not d["meta"]["cache"]["hit"]
    assert a["data"]["page"] == {"total_rows": 50, "offset": 2, "returned_rows": 3, "truncated": True}
    assert len(b["data"]["rows"]) == 10 and calls == ["600519", "600001", "600519"]
    assert b["data"]["rows"][0] == {"symbol": "600519", "date": "2025-01-01",
                                    "decimal": "9007199254740993.2500", "nan": None}


def test_cache_expiration_refresh_and_bypass(fixture):
    svc, calls, clock = fixture
    svc.read_adapter_page("stock_probe", {})
    clock[0] += 61
    assert not svc.read_adapter_page("stock_probe", {})["meta"]["cache"]["hit"]
    assert not svc.read_adapter_page("stock_probe", {}, cache_mode="refresh")["meta"]["cache"]["hit"]
    assert not svc.read_adapter_page("stock_probe", {}, cache_mode="bypass")["meta"]["cache"]["hit"]
    assert svc.read_adapter_page("stock_probe", {})["meta"]["cache"]["hit"]
    assert len(calls) == 4


def test_equal_concurrent_requests_only_fetch_once(fixture):
    svc, calls, _ = fixture
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: svc.read_adapter_page("stock_probe", {}), range(8)))
    assert len(calls) == 1
    assert sum(x["meta"]["cache"]["hit"] for x in results) == 7


def test_invalid_empty_and_safe_upstream_error(fixture, caplog):
    svc, calls, _ = fixture
    for name, params, code in (
        ("not_allowed", {}, "UNKNOWN_INTERFACE"),
        ("stock_probe", {"junk": "none"}, "INVALID_ARGUMENTS"),
        ("stock_probe", {"symbol": "file:///private"}, "INVALID_ARGUMENTS"),
        ("stock_probe", {"symbol": 123}, "INVALID_ARGUMENTS"),
        ("stock_error", {}, "UPSTREAM_FAILURE"),
    ):
        with pytest.raises(DataError) as e:
            svc.read_adapter_page(name, params)
        assert e.value.code == code
        assert "secret fixture" not in str(e.value)
    assert svc.read_adapter_page("stock_empty", {})["quality"]["status"] == "empty"
    assert not svc.read_adapter_page("stock_empty", {})["meta"]["cache"]["hit"]
    assert not calls and "secret fixture" not in caplog.text


def test_series_object_index_and_nulls():
    series = normalize(pd.Series([float("nan"), 0], index=["a", "b"], name="named"))
    assert series["rows"] == [None, 0] and series["index"]["values"] == ["a", "b"]
    assert normalize({"rows": [None, pd.NaT]})["value"] == {"rows": [None, None]}
    assert normalize([["a", Decimal("0.000000000000001")]])["rows"] == [["a", "0.000000000000001"]]

def test_single_retry_for_socket_failure(fixture):
    from requests.exceptions import ConnectionError
    svc, calls, _ = fixture
    def transient(symbol: str = "600519"):
        calls.append(symbol)
        if len(calls) < 2:
            raise ConnectionError("private provider details")
        return [{"value": 7}]
    svc.provider._module.stock_probe = transient
    result = svc.read_adapter_page("stock_probe", {})
    assert result["data"]["rows"] == [{"value": 7}]
    assert len(calls) == 2


def test_history_uses_longer_ttl_and_preserves_original_fields(fixture):
    svc, _, _ = fixture
    svc.catalog.entries["stock_zh_a_hist"] = {
        "name": "stock_zh_a_hist", "doc_file": "stock_quote.md", "description": "historical fixture",
        "data_category": "historical_quote", "response_type": "table", "normalized_type": "time_series",
        "cache_policy": "historical_quote",
    }
    svc.provider._module.stock_zh_a_hist = svc.provider._module.stock_probe
    result = svc.read_adapter_page("stock_zh_a_hist", {})
    assert result["data"]["type"] == "time_series"
    assert "date" in result["data"]["columns"]
    assert result["meta"]["cache"]["ttl_seconds"] > svc.read_adapter_page("stock_probe", {})["meta"]["cache"]["ttl_seconds"]

def test_intraday_time_keeps_local_clock_without_inventing_timezone():
    df = pd.DataFrame({"time": pd.to_datetime(["2026-12-29 09:30:01", None]).time})
    result = normalize(df)
    assert result["rows"] == [{"time": time(9, 30, 1).isoformat()}, {"time": None}]

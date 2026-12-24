import importlib.util
from pathlib import Path

import pytest

FILE = Path(__file__).parents[1] / "tool_configs/akshare-financial-facts/scripts/service.py"
SPEC = importlib.util.spec_from_file_location("akshare_facts_service", FILE)
service = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(service)


def query(**overrides):
    return dict(dict(symbol="300750.SZ", period_end="2025-09-30",
                     basis="ytd", metrics=["revenue", "operating_cash_flow"]), **overrides)


def row(**overrides):
    return dict(dict(SECUCODE="300750.SZ", REPORT_DATE="2025-09-30",
                     NOTICE_DATE="2025-10-23", CURRENCY="CNY", OPERATE_INCOME="123456789.10",
                     NETCASH_OPERATE=0), **overrides)


def test_exact_rows_currency_zero_and_partial():
    def fetch(endpoint, code):
        assert code == "SZ300750"
        return [row(), row(REPORT_DATE="2025-12-31"), row(SECUCODE="300750.SH"), row(CURRENCY="USD")]
    actual = service.facts(query(), fetch)
    assert actual["status"] == "ok"
    assert [r["value"] for r in actual["data"]] == ["123456789.10", "0"]
    assert actual["data"][0]["unit"] == "元"
    assert actual["data"][0]["basis"] == "ytd"
    def broken_cash(endpoint, code):
        if "cash" in endpoint:
            raise ConnectionError
        return [row()]
    actual = service.facts(query(), broken_cash)
    assert actual["status"] == "partial"
    assert actual["unavailable"] == {"operating_cash_flow": "upstream_unavailable"}


def test_never_substitute_wrong_period_or_ambiguous_row():
    assert service.facts(query(), lambda *args: [row(REPORT_DATE="2024-09-30")])["data"] == []
    actual = service.facts(query(), lambda *args: [row(), row()])
    assert set(actual["unavailable"].values()) == {"ambiguous_rows"}


def test_single_quarter_uses_explicit_endpoint_and_validates_basis():
    def fetch(endpoint, _):
        assert endpoint.endswith("by_quarterly_em")
        return [row()]
    assert service.facts(query(basis="single_quarter"), fetch)["status"] == "ok"
    with pytest.raises(ValueError):
        service.facts(query(basis="fy"), fetch)

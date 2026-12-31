from types import SimpleNamespace

import pandas as pd
import pytest

from app.data import AKShareProvider, Cache, DataService
from app.data_contract import assess, warnings_for


@pytest.mark.parametrize("expected,raw", [
    ("table", pd.DataFrame({"开盘": [1], "收盘": [2]})),
    ("series", pd.Series([2], index=["收盘"])),
    ("object", {"收盘": 2}),
    ("list", [2]),
])
def test_distinct_provider_types(expected, raw):
    check = assess({"response_type": expected}, raw)
    assert check["type_status"] == "match"
    assert check["actual_type"] == expected


def test_explicit_fields_missing_and_extra_dynamic_fields():
    entry = {"response_type": "table", "field_contract": {"mode": "explicit", "fields": ["日期", "收盘"]}}
    invalid = assess(entry, pd.DataFrame({"日期": ["2026-01-05"], "成交": [1]}))
    assert invalid["type_status"] == "match" and invalid["field_status"] == "mismatch"
    assert invalid["documented_field_overlap"] == 1 and invalid["missing_documented_field_count"] == 1
    assert warnings_for(invalid) == ["RETURN_FIELDS_CONTRACT_MISMATCH"]
    good = assess(entry, pd.DataFrame({"日期": ["2026-01-05"], "收盘": [2], "新列": [3]}))
    assert good["field_status"] == "match" and not warnings_for(good)
    empty = assess(entry, pd.DataFrame())
    assert empty["field_status"] == "empty_without_schema"
    assert assess({"field_contract": {"mode": "dynamic"}}, {"provider_added": 1})["field_status"] == "dynamic"
    assert assess(entry, {"日期": "2026-01-05", "收盘": 2})["type_status"] == "mismatch"


def test_parameter_selectors_prevent_same_field_subset_from_passing_wrong_variant():
    entry = {"response_type": "table", "field_contract": {"mode": "variant", "variants": [
        {"label": "日线", "fields": ["日期"], "selector": {"period": ["daily"]}},
        {"label": "分钟", "fields": ["时间", "成交"], "selector": {"period": ["minute"]}},
    ]}}
    data = pd.DataFrame({"日期": ["2026-01-05"]})
    assert assess(entry, data, {"period": "daily"})["field_status"] == "match"
    assert assess(entry, data, {"period": "minute"})["field_status"] == "mismatch"
    assert assess(entry, data)["field_status"] == "unresolved_variant"
    assert assess(entry, data, {"period": "invalid"})["field_status"] == "unresolved_variant"


def test_unresolved_variant_checks_common_fields_without_upgrading_to_match():
    entry = {"field_contract": {"mode": "variant", "fields": ["代码"], "variants": [
        {"label": "optional-a", "fields": ["代码", "A"], "selector": None},
        {"label": "expected-b", "fields": ["代码", "B"], "selector": {"market": ["B"]}},
    ]}}
    data = pd.DataFrame({"代码": ["000001"], "A": [1]})
    good = assess(entry, data)
    assert good["field_status"] == "unresolved_variant" and good["common_field_status"] == "match"
    assert good["common_documented_field_overlap"] == 1 and "documented_field_overlap" not in good
    assert warnings_for(good) == ["RETURN_VARIANT_UNRESOLVED"]
    missing = assess(entry, pd.DataFrame({"A": [1]}))
    assert missing["field_status"] == "unresolved_variant" and missing["common_field_status"] == "mismatch"
    assert "RETURN_COMMON_FIELDS_CONTRACT_MISMATCH" in warnings_for(missing)
    assert assess(entry, data, {"market": "B"})["field_status"] == "mismatch"
    entry["field_contract"]["variants"].append({"label": "overlap", "fields": ["A"], "selector": {"market": ["B"]}})
    assert assess(entry, data, {"market": "B"})["field_status"] == "unresolved_variant"


def test_known_variant_without_documented_fields_stays_unresolved():
    entry = {"field_contract": {"mode": "variant", "variants": [
        {"label": "known", "selector": {"period": ["daily"]}, "fields": []},
    ]}}
    assert assess(entry, pd.DataFrame({"收盘": [1]}), {"period": "daily"})["field_status"] == "unresolved_variant"


def test_contract_mismatch_warns_and_is_not_cached(tmp_path):
    entry = {"name": "stock_test", "response_type": "table", "field_contract": {"mode": "explicit", "fields": ["必需字段"]}}
    calls = []
    def fetch():
        calls.append(True)
        return pd.DataFrame({"错误字段": [1]})
    svc = DataService(SimpleNamespace(get=lambda _: entry, commit="test"),
                      AKShareProvider(SimpleNamespace(stock_test=fetch)), Cache(tmp_path))
    a = svc.read_adapter_page("stock_test", {})
    b = svc.read_adapter_page("stock_test", {})
    assert a["quality"]["status"] == "valid"  # Envelope validity != field contract validity.
    assert b["quality"]["warnings"] == ["RETURN_FIELDS_CONTRACT_MISMATCH"]
    assert not a["meta"]["cache"]["hit"] and not b["meta"]["cache"]["hit"] and len(calls) == 2

def test_live_result_distinguishes_envelope_ok_and_return_contract_warning(tmp_path):
    from scripts.run_live_inventory import execute_case

    entry = {"name": "stock_test", "example_params": {}, "response_type": "table",
             "field_contract": {"mode": "explicit", "fields": ["日期", "收盘"]}}
    provider = AKShareProvider(SimpleNamespace(stock_test=lambda: pd.DataFrame({"日期": ["2025-01-01"]})))
    svc = DataService(SimpleNamespace(get=lambda _: entry, commit="test"), provider, Cache(tmp_path))
    outcome = execute_case(svc, "stock_test", entry)
    assert outcome["status"] == "nonempty" and outcome["envelope_status"] == "pass"
    assert outcome["type_contract_status"] == "match"
    assert outcome["field_contract_status"] == "mismatch"
    assert outcome["documented_field_overlap"] == 1
    assert outcome["missing_documented_field_count"] == 1

def test_research_report_dynamic_year_pairs_strict():
    import json
    from pathlib import Path
    from app.data_contract import assess,warnings_for
    cat=json.loads((Path(__file__).resolve().parents[1]/"app/providers/catalog.json").read_text("utf8"))
    entry=next(r for r in cat["interfaces"] if r["name"]=="stock_research_report_em")
    required=entry["field_contract"]["fields"]
    stable=[k for k in required if "-盈利预测-" not in k]
    def frame(years):
        return pd.DataFrame([dict.fromkeys(stable+[f"{y}-{suffix}" for y in years
            for suffix in ("盈利预测-收益","盈利预测-市盈率")],1)])
    for years in ((2024,2025,2026),(2026,2027,2028),(2030,2031,2032)):
        report=assess(entry,frame(years),{"symbol":"001270"})
        assert report["field_status"]=="match" and report["forecast_years"]==list(years)
        assert not warnings_for(report)
    for bad in (frame((2026,2028,2029)),frame((2026,2027,2028)).drop(columns=["2028-盈利预测-收益"]),
                frame((2026,2027,2028)).drop(columns=["报告PDF链接"]),frame((2026,2027,2028,2029))):
        assert "RETURN_FIELDS_CONTRACT_MISMATCH" in warnings_for(assess(entry,bad,{"symbol":"001270"}))

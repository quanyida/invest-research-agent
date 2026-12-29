from copy import deepcopy
from inspect import signature
import json

import pytest

from agent_service.tools.akshare.catalog import CATALOG_PATH, load_definitions
from agent_service.tools.akshare.official import _verified, discover, official_registry


@pytest.fixture(scope="module")
def official():
    return pytest.importorskip("akshare")


@pytest.fixture(scope="module")
def entries():
    return {row["name"]: row for row in json.loads(CATALOG_PATH.read_text("utf8"))["interfaces"]}


def test_search_offline_covers_catalog_and_filters_other_interfaces(official, entries, monkeypatch):
    import socket

    def forbidden(*args, **kwargs):
        raise AssertionError("metadata search must not access a network")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    for name in entries:
        assert official.search(name, limit=1).iloc[0]["接口名"] == name
        assert official.interface_info(name)["name"] == name
    assert "futures_zh_daily_sina" in set(official.search("futures_zh_daily_sina")["接口名"])
    allowed, rejected = official_registry()
    assert set(allowed) | set(rejected) == set(entries)
    # Even if the official ranker returns an outside interface at rank 1,
    # candidate construction cannot bypass the independent-tool allowlist.
    outside = official.search("futures_zh_daily_sina", limit=1)
    assert discover("foreign catalog result", allowed, lambda *a, **kw: outside, 4) == ([], 0)


def test_contract_drift_refuses_registration(official, entries):
    name = "stock_zh_a_hist_em"
    info = official.interface_info(name)
    row = entries[name]
    d = next(x for x in load_definitions() if x.name == name)
    spec = signature(getattr(official, name))
    good, reason = _verified(d, row, info, spec)
    assert reason is None
    assert good.parameters_schema()["properties"]["start_date"]["default"] == "19700101"
    assert good.parameters_schema()["properties"]["period"]["enum"] == ["daily", "weekly", "monthly"]
    changed = deepcopy(info)
    changed["params"][0]["type"] = "int"
    assert _verified(d, row, changed, spec) == (None, "parameter_type")
    changed = deepcopy(info)
    changed["params"][1]["desc"] = "choice of {'daily', 'weekly'}"
    assert _verified(d, row, changed, spec) == (None, "enum")
    changed = deepcopy(row)
    changed["parameters"][2]["default"] = "20200601"
    assert _verified(d, changed, info, spec) == (None, "required_or_default")
    changed = deepcopy(info)
    changed["params"].pop()
    assert _verified(d, row, changed, spec) == (None, "parameter_names")


def test_selector_respects_allowlist_and_limit(official):
    lookup = official.search
    allowed, _ = official_registry()
    names, candidates = discover("贵州茅台 利润表，现金流量表，以及A股 历史 日线行情", allowed, lookup, 6)
    assert 0 < len(names) <= min(6, candidates)
    limited, seen = discover("A股 历史日线行情", allowed, lookup, 1)
    assert len(limited) == 1 < seen
    assert len(names) == len(set(names))
    assert set(names) <= set(allowed)
    assert {"stock_quote", "stock_financial_statement"} <= {allowed[n].group for n in names}
    assert discover("zzzxxyyzzw", allowed, lookup, 6) == ([], 0)
    assert discover("anything", {}, lookup, 6) == ([], 0)

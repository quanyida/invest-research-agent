"""Runtime subject links, never the AKShare documentation's target-address examples.

A verified route is a provider page for the requested security, not a claim
that an exact historical API snapshot or report-period table is on that page.
All unknown routes and ambiguous/mismatched subjects fail closed.
"""
from __future__ import annotations

import re
from urllib.parse import urlencode


LINK_KIND = "query_subject"
# Both paths were verified against the provider page for SZ001270. Use the
# company overview, not a catalog fragment that may select the wrong statement.
_FINANCE = "/PC_HSF10/NewFinanceAnalysis/Index"
_ROUTES = {
    "stock_balance_sheet_by_report_em": _FINANCE,
    "stock_balance_sheet_by_yearly_em": _FINANCE,
    "stock_profit_sheet_by_report_em": _FINANCE,
    "stock_profit_sheet_by_yearly_em": _FINANCE,
    "stock_profit_sheet_by_quarterly_em": _FINANCE,
    "stock_cash_flow_sheet_by_report_em": _FINANCE,
    "stock_cash_flow_sheet_by_yearly_em": _FINANCE,
    "stock_cash_flow_sheet_by_quarterly_em": _FINANCE,
    "stock_zygc_em": "/BusinessAnalysis/Index",
}


def _security(value):
    if not isinstance(value, str):
        return None
    # Explicit A-share exchange prefix only; do not infer exchange from a bare
    # code or allow user-controlled URL components.
    m = re.fullmatch(r"(SH)(6[0-9]{5})|(SZ)([03][0-9]{5})", value.upper())
    if not m:
        return None
    return (m.group(1) or m.group(3), m.group(2) or m.group(4))


def _row_matches(row, market, code):
    if not isinstance(row, dict):
        return False
    found = False
    for field in ("SECUCODE", "SECURITY_CODE", "股票代码", "证券代码"):
        value = row.get(field)
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            return False
        allowed = {code, market + code, code + "." + market}
        if value.upper() not in allowed:
            return False
        found = True
    return found


def query_source_url(interface, parameters, data):
    """Return a trusted company page only for known route + matching returned rows."""
    route = _ROUTES.get(interface)
    identity = _security(parameters.get("symbol")) if isinstance(parameters, dict) else None
    if not route or not identity or not isinstance(data, dict):
        return None
    market, code = identity
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows or not all(_row_matches(row, market, code) for row in rows):
        return None
    return "https://emweb.securities.eastmoney.com" + route + "?" + urlencode({"code": market + code, "type": "web"})

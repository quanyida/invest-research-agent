"""Only explicit, documented source-column contracts. Missing metadata is not a guess."""
import re

from .common import date_key, unit_for

# These A-share snapshot tables document each listed currency amount in yuan.
# stock_lrb_em explicitly renames PARENT_NETPROFIT to 净利润 in locked AKShare source.
# Other provider report tables often omit units; certify only verified provider contracts.
_FIELDS = {
    "stock_lrb_em": {"营业总收入": "营业总收入", "净利润": "归母净利润",
                     "营业利润": "营业利润", "利润总额": "利润总额"},
    "stock_zcfz_em": {"资产-总资产": "资产总计", "负债-总负债": "负债合计",
                      "资产-货币资金": "货币资金", "资产-存货": "存货"},
    "stock_zcfz_bj_em": {"资产-总资产": "资产总计", "负债-总负债": "负债合计",
                        "资产-货币资金": "货币资金", "资产-存货": "存货"},
    "stock_xjll_em": {"经营性现金流-现金流量净额": "经营活动现金流量净额",
                     "投资性现金流-现金流量净额": "投资活动现金流量净额",
                     "融资性现金流-现金流量净额": "筹资活动现金流量净额"},
}
# Eastmoney's own NewFinanceAnalysis page binds these exact lrbAjaxNew fields
# to the financial statement labels using formatMoney(raw). Its public
# formatData.js divides by 10**4/10**8 for 万/亿; the raw CNY amount is yuan.
# AKShare 1.21.1 uses the same lrbAjaxNew endpoint and unchanged source
# fields for reportType=1 (reported periods / annual) and reportType=2
# (single quarter). Require subject, CNY, quarter-end date and matching labels.
# Evidence and date-stamped verification are documented in the API reference.
_INCOME_FIELDS = {
    "TOTAL_OPERATE_INCOME": "营业总收入", "OPERATE_INCOME": "营业收入",
    "OPERATE_PROFIT": "营业利润", "TOTAL_PROFIT": "利润总额",
    "NETPROFIT": "净利润", "PARENT_NETPROFIT": "归母净利润",
}


_INCOME_BASES = {
    "stock_profit_sheet_by_yearly_em": "annual",
    "stock_profit_sheet_by_report_em": "reported_to_date",
    "stock_profit_sheet_by_quarterly_em": "single_quarter",
}
_REPORTED_LABELS = {"0331": "一季报", "0630": "中报", "0930": "三季报", "1231": "年报"}
_QUARTER_LABELS = {"0331": "一季度", "0630": "二季度", "0930": "三季度", "1231": "四季度"}


def _income_schema(meta, data):
    basis = _INCOME_BASES[meta["interface"]]
    symbol = (meta.get("parameters") or {}).get("symbol")
    if not isinstance(symbol, str) or not re.fullmatch(r"(SH|SZ|BJ)\d{6}", symbol):
        return None
    exchange, code = symbol[:2], symbol[2:]
    rows = data.get("rows", [])
    if not rows:
        return None
    for row in rows:
        raw_date = row.get("REPORT_DATE")
        day = date_key(raw_date)
        # The endpoint decides the accounting basis, not the date alone.
        # Reject invalid timestamps, subjects, currencies and period labels.
        # Do not infer units from magnitude.
        if (not isinstance(raw_date, str)
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]00:00:00(?:\.0{1,6})?)?|\d{8}", raw_date)
                or not day or day[4:] not in _REPORTED_LABELS
                or (basis == "annual" and not day.endswith("1231"))
                or row.get("SECURITY_CODE") != code
                or row.get("SECUCODE") != f"{code}.{exchange}"
                or not isinstance(row.get("SECURITY_NAME_ABBR"), str)
                or not row["SECURITY_NAME_ABBR"].strip()
                or row.get("CURRENCY") != "CNY"):
            return None
        expected = (_QUARTER_LABELS if basis == "single_quarter" else _REPORTED_LABELS)[day[4:]]
        if row.get("REPORT_TYPE") != expected:
            return None
        label = row.get("REPORT_DATE_NAME")
        if label is not None and label != day[:4] + expected:
            return None
    fields = {field: {"metric": metric, "unit": "元", "kind": "source_value"}
              for field, metric in _INCOME_FIELDS.items()
              if field in data["columns"]}
    if not fields:
        return None
    return {"version": 1, "entity_field": "SECURITY_NAME_ABBR",
            "entity_id_field": "SECURITY_CODE", "period_field": "REPORT_DATE",
            "period_label_fields": ["REPORT_DATE"],
            "scope": {"market": "BJ" if exchange == "BJ" else "A", "basis": basis,
                      "report_scope": "as_reported", "currency": "CNY"},
            "fields": fields}


def numeric_schema(envelope):
    meta, data, quality = (envelope[k] for k in ("meta", "data", "quality"))
    interface = meta.get("interface")
    if quality.get("status") != "valid" or quality.get("warnings") or data.get("type") != "table":
        return None
    contract = quality.get("contract") or {}
    if contract.get("type_status") == "mismatch" or contract.get("field_status") in {"mismatch", "unresolved_variant"}:
        return None
    if interface in _INCOME_BASES:
        return _income_schema(meta, data)
    if interface not in _FIELDS:
        return None
    day = date_key((meta.get("parameters") or {}).get("date"))
    if not day or day[4:] not in {"0331", "0630", "0930", "1231"}:
        return None
    rows = data.get("rows", [])
    # The report-date query is authoritative only for this exact table.
    period = day[:4] + "年" if day.endswith("1231") else f"{day[:4]}-{day[4:6]}-{day[6:]}"
    if not rows or any(not r.get("股票代码") or not r.get("股票简称") for r in rows):
        return None
    fields = {field: {"metric": metric, "unit": "元", "kind": "source_value"}
              for field, metric in _FIELDS[interface].items()
              if field in data["columns"] and unit_for(interface, field) == "元"}
    if not fields:
        return None
    return {"version": 1, "entity_field": "股票简称", "entity_id_field": "股票代码",
            "period": period, "period_label_fields": ["REPORT_DATE", "报告期", "报告日期", "报告期末"],
            "scope": {"market": "BJ" if interface.endswith("_bj_em") else "A",
                      "basis": "annual" if day.endswith("1231") else "reported_to_date",
                      "report_scope": "as_reported", "currency": "CNY"},
            "fields": fields}

"""Only explicit, documented source-column contracts. Missing metadata is not a guess."""
from .common import date_key, unit_for

# These A-share snapshot tables document each listed currency amount in yuan.
# stock_lrb_em explicitly renames PARENT_NETPROFIT to 净利润 in locked AKShare source.
# Other provider report tables often omit units; do not certify them.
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

def numeric_schema(envelope):
    meta, data, quality = (envelope[k] for k in ("meta", "data", "quality"))
    interface = meta.get("interface")
    if interface not in _FIELDS or quality.get("status") != "valid" or quality.get("warnings"):
        return None
    contract = quality.get("contract") or {}
    if contract.get("type_status") == "mismatch" or contract.get("field_status") in {"mismatch", "unresolved_variant"}:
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

"""Atomic fact normalization shared by the checker and the calculation tool."""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date
from decimal import Decimal, DecimalException
from typing import Any

_UNITS = {
    "元": ("CNY", 1), "万元": ("CNY", 10**4), "百万元": ("CNY", 10**6),
    "亿元": ("CNY", 10**8), "美元": ("USD", 1), "百万美元": ("USD", 10**6),
    "亿美元": ("USD", 10**8), "港元": ("HKD", 1), "亿港元": ("HKD", 10**8),
    "%": ("ratio_percent", 1), "个百分点": ("percentage_point", 1),
    "bp": ("percentage_point", Decimal("0.01")), "点": ("index_point", 1),
    "股": ("share", 1), "万股": ("share", 10**4), "亿股": ("share", 10**8),
}
_NUMBER = r"[+-]?(?:\d{1,25}|\d{1,3}(?:,\d{3}){1,8})(?:\.\d{1,12})?"
_DERIVED = re.compile(r"同比|环比|增幅|涨跌幅|增长率|变动|增加|减少|复算|均值|平均|合计|差额|count", re.I)
_INDEXES = {"sh000001": "上证指数", "sz399001": "深证成指",
            "sz399006": "创业板指", "sh000300": "沪深300"}
_INDEX_INTERFACE = "index_zh_daily_sina"
_MIDNIGHT = re.compile(r"(\d{4}-\d{2}-\d{2})T00:00:00(?:\.0{1,6})?")
_TOOL = "mcp__aktools__get_data"


def _clean(value: Any) -> str:
    return unicodedata.normalize("NFKC", "" if value is None else str(value)).strip()


def _period(value: Any) -> str:
    text = re.sub(r"(?<=[\d年月Qq-])\s+(?=[年月日第季度Qq-])|(?<=[年月第Qq-])\s+(?=\d)", "", _clean(value))
    year = re.fullmatch(r"(\d{4})(?:年(?:度)?)?", text)
    if year:
        return year[1] + "年"
    quarter = re.fullmatch(r"(\d{4})(?:年第?([1-4])季度|[Qq]([1-4]))", text)
    if quarter:
        return f"{quarter[1]}Q{quarter[2] or quarter[3]}"
    day = re.fullmatch(r"(\d{4})[-年](\d{1,2})[-月](\d{1,2})日?", text)
    if day:
        try:
            return date(*map(int, day.groups())).isoformat()
        except ValueError:
            pass
    return ""


def _fact_period(fact: dict) -> str:
    label, raw = fact.get("period_label"), fact.get("period")
    if not label:
        return _period(raw)
    period = _period(label)
    base = _period(raw)
    if not raw or period == base:
        return period
    # A descriptive label can qualify an end date, but cannot contradict it.
    ends = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}
    if period.endswith("年") and base == f"{period[:4]}-12-31":
        return period
    if len(period) == 6 and period[4] == "Q" and base == f"{period[:4]}-{ends[period[-1]]}":
        return period
    return ""


def _value(value: Any) -> Decimal | None:
    text = _clean(value).replace("−", "-")
    if re.fullmatch(_NUMBER, text):
        return Decimal(text.replace(",", ""))
    return None


def _raw_index_facts(evidence: dict, audit: dict) -> list[dict]:
    """One allowlisted atomic field; do not mine numbers from arbitrary snippets."""
    if not audit and isinstance(lineage := evidence.get("calculation_atomic_lineage"), dict):
        # Only set by the persistence path from an authorized ToolRecord.
        audit = {"tool": _TOOL, "status": "ok", "args": lineage}
    if evidence.get("source_tool") != _TOOL or audit.get("tool") != _TOOL:
        return []
    if audit.get("status") != "ok":
        return []
    args = audit.get("args") or {}
    name = args.get("name")
    if name != _INDEX_INTERFACE:
        return []
    params = args.get("params")
    symbol = params.get("symbol") if isinstance(params, dict) else None
    entity = _INDEXES.get(symbol) if isinstance(symbol, str) else None
    if not entity:
        return []
    try:
        data = json.loads(evidence.get("raw_text") or evidence.get("raw_excerpt") or "", parse_float=Decimal)
    except (ValueError, TypeError, RecursionError, DecimalException):
        return []
    if not isinstance(data, dict) or data.get("name") != name or not isinstance(data.get("rows"), list):
        return []
    result = []
    for row in data["rows"]:
        if not isinstance(row, dict) or "date" not in row or "close" not in row:
            continue
        period = _clean(row["date"])
        if match := _MIDNIGHT.fullmatch(period):
            period = match[1]
        # A midnight timestamp is the documented date serialization for
        # this daily row, not an arbitrary intraday quote.
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
            continue
        result.append({"entity": entity, "metric": "收盘点位", "period": period,
                       "value": row["close"], "unit": "点"})
    return result

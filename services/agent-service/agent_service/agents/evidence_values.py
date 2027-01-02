"""Read numeric cells from an explicitly typed original Evidence envelope."""
from __future__ import annotations

import re
import hashlib
import json
import unicodedata
from datetime import date
from decimal import Decimal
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


def _value(value: Any) -> Decimal | None:
    text = _clean(value).replace("−", "-")
    if re.fullmatch(_NUMBER, text):
        return Decimal(text.replace(",", ""))
    return None


_PATH_PREFIX = "data.rows."
_ID = re.compile(r"E[0-9]+-[0-9]+")
_BAD_METRIC = re.compile(r"同比|环比|增幅|涨跌幅|增长率|复算|均值|平均|合计|差额|总计|汇总|样本数|家数|聚合|累计|count|average|avg|mean|sum|aggregate|weighted|rolling|subtotal", re.I)

def source_digest(evidence):
    raw = evidence.get("source_raw_json")
    return hashlib.sha256(raw.encode("utf8")).hexdigest() if isinstance(raw, str) else None


def read_envelope(evidence, run_id, audits):
    """Resolve only current Run data that has an independently recorded successful call."""
    key = evidence.get("citation_id") or evidence.get("id")
    if (not run_id or evidence.get("run_id") != str(run_id) or not isinstance(key, str)
            or not _ID.fullmatch(key) or evidence.get("evidence_type") == "calculation_receipt"
            or evidence.get("calculation_receipt") or evidence.get("empty_result")
            or evidence.get("source_verification_contract") != "dsh_numeric_v1"
            or not any(evidence.get(k) for k in ("source_id", "source_title", "source_url"))):
        return None
    digest = source_digest(evidence)
    if not digest or evidence.get("source_snapshot_sha256") != digest:
        return None
    tool = evidence.get("source_tool")
    authorized = [audit for audit in audits if (
        audit.get("run_id") == str(run_id) and audit.get("tool") == tool
        and audit.get("status") == "ok" and key in (audit.get("evidence_ids") or [])
        and (audit.get("evidence_sha256") or {}).get(key) == digest)]
    if not authorized:
        return None
    try:
        raw = json.loads(evidence["source_raw_json"], parse_float=Decimal)
        data, meta, quality = raw["data"], raw["meta"], raw["quality"]
        schema = meta["numeric_schema"]
        rows, indices = data["rows"], data["source_row_indices"]
        if (data.get("type") != "table" or quality.get("status") != "valid" or quality.get("warnings")
                or schema.get("version") != 1 or not isinstance(rows, list)
                or not isinstance(indices, list) or len(rows) != len(indices)
                or len(set(indices)) != len(indices) or any(type(i) is not int or i < 0 for i in indices)
                or any(not isinstance(row, dict) for row in rows)
                or not isinstance(schema.get("fields"), dict) or not schema["fields"]
                or not isinstance(schema.get("scope"), dict)
                or not {"basis", "market", "report_scope"} <= schema["scope"].keys()
                or any(not isinstance(k, str) or not isinstance(v, str) or not v or v.lower() in {"unknown","default","unverified"}
                       for k, v in schema["scope"].items())
                or any(not isinstance(schema.get(k), str) or not schema[k]
                       for k in ("entity_field", "entity_id_field"))
                or ("period" not in schema and not isinstance(schema.get("period_field"), str))
                or not isinstance(schema.get("period_label_fields", []), list)
                or any(not isinstance(f, str) for f in schema.get("period_label_fields", []))):
            return None
        contract = quality.get("contract") or {}
        if contract.get("type_status") == "mismatch" or contract.get("field_status") in {"mismatch", "unresolved_variant"}:
            return None
        return data, schema, digest
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        return None


def _source_period(value):
    raw = _clean(value)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]00:00:00(?:\.0{1,6})?", raw):
        raw = raw[:10]
    if re.fullmatch(r"\d{8}", raw):
        raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return _period(raw)


def _read_period(schema, row):
    period = _source_period(schema.get("period") if "period" in schema else row.get(schema.get("period_field")))
    if not period:
        return ""
    # For a DSH-attested annual history, REPORT_DATE is the original Dec 31
    # label, not the normalized annual period. Non-year-end rows fail closed.
    if schema.get("scope", {}).get("basis") == "annual":
        if period.endswith("-12-31"):
            period = period[:4] + "年"
        elif not period.endswith("年"):
            return ""
    for field in schema.get("period_label_fields", []):
        if field not in row or row[field] is None:
            continue
        label = _source_period(row[field])
        if label != period and not (period.endswith("年") and label == period[:4]+"-12-31"):
            return ""
    if schema.get("scope", {}).get("basis") == "single_quarter":
        if match := re.fullmatch(r"(\d{4})-(03-31|06-30|09-30|12-31)", period):
            quarter = {"03-31": 1, "06-30": 2, "09-30": 3, "12-31": 4}[match[2]]
            return f"{match[1]}Q{quarter}"
        if not re.fullmatch(r"\d{4}Q[1-4]", period):
            return ""
    return period


def read_cell(evidence, envelope, field_path, row_index, *, weight=False):
    """An ephemeral value read, with no identifier or separate evidence object."""
    if (not envelope or not isinstance(field_path, str) or not field_path.startswith(_PATH_PREFIX)
            or len(field_path) > 160 or type(row_index) is not int):
        return None
    data, schema, digest = envelope
    field = field_path[len(_PATH_PREFIX):]
    desc = schema["fields"].get(field)
    if (not isinstance(desc, dict) or desc.get("kind") not in ({"weight", "source_value"} if weight else {"source_value"})
            or desc.get("aggregate") or desc.get("derived") or row_index not in data["source_row_indices"]):
        return None
    row = data["rows"][data["source_row_indices"].index(row_index)]
    entity, entity_id = (_clean(row.get(schema[name])) for name in ("entity_field", "entity_id_field"))
    metric, unit = (_clean(desc.get(name)) for name in ("metric", "unit"))
    period = _read_period(schema, row)
    try:
        value = _value(row[field])
    except (ValueError, KeyError, ArithmeticError):
        return None
    if (not entity or not entity_id or not metric or not period or value is None
            or unit not in {**_UNITS, "倍": ("multiple",1)}
            or (metric not in {"资产总计", "负债合计"} and (_BAD_METRIC.search(metric) or _DERIVED.search(metric)))
            or len(entity) > 48 or len(entity_id) > 64 or len(metric) > 48
            or re.search(r"[\r\n\[\]，。:]", entity+metric)):
        return None
    # A provider's explicit line item like 资产总计 is an original statement
    # value, not a statistical aggregation. Whitelisting it is handled below.
    return {"evidence_id": evidence.get("citation_id") or evidence["id"],
            "field_path": field_path, "row_index": row_index,
            "entity": entity, "entity_id": entity_id, "metric": metric, "period": period,
            "unit": unit, "value": format(value, "f"), "source_sha256": digest,
            "source": {k: _clean(evidence.get(k)) for k in ("source_id", "source_url", "source_title", "source_tool")},
            "scope": dict(schema["scope"])}


def iter_cells(evidence, envelope, *, weight=False):
    if envelope:
        data, schema, _ = envelope
        for idx in data["source_row_indices"]:
            for field in schema["fields"]:
                if item := read_cell(evidence, envelope, _PATH_PREFIX+field, idx, weight=weight):
                    yield item

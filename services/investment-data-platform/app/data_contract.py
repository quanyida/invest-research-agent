"""Compare documented public return contracts without inventing dynamic fields."""
from collections.abc import Mapping

import pandas as pd


RESPONSE_TYPES = {"table", "series", "object", "list", "unknown"}


def observed_type(value):
    if isinstance(value, pd.DataFrame):
        return "table"
    if isinstance(value, pd.Series):
        return "series"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, (list, tuple)):
        return "list"
    return "scalar"


def actual_fields(value, actual):
    if actual == "table":
        return {str(column) for column in value.columns}
    if actual == "object":
        return {str(key) for key in value}
    return None


def assess(entry, raw, arguments=None):
    actual = observed_type(raw)
    expected = entry.get("response_type", "unknown")
    field_contract = entry.get("field_contract") or {"mode": "dynamic"}
    mode = field_contract.get("mode", "dynamic")
    fields = actual_fields(raw, actual)
    type_status = "unknown" if expected == "unknown" else "match" if expected == actual else "mismatch"
    candidates = []
    if mode == "explicit":
        candidates = [("explicit", set(field_contract.get("fields", [])))]
    elif mode == "variant":
        variants = field_contract["variants"]
        matching = [
            variant for variant in variants if variant.get("selector") and
            all(key in (arguments or {}) and arguments[key] in values
                for key, values in variant["selector"].items())
        ]
        candidates = [(v["label"], set(v["fields"])) for v in (matching or variants)]
    candidates = [(label, required) for label, required in candidates if required]

    report = {
        "expected_type": expected, "actual_type": actual, "type_status": type_status,
        "field_mode": mode, "field_status": "dynamic",
    }
    if candidates and fields is None:
        report["field_status"] = "not_applicable"
    elif candidates:
        label, required = min(candidates, key=lambda item: (len(item[1] - fields), -len(item[1]), item[0]))
        overlap = len(required & fields)
        # An upstream typed empty frame without a schema cannot prove or disprove output columns.
        empty_without_schema = not fields and ((actual == "table" and raw.empty) or (actual == "object" and not raw))
        report.update(
            field_status="empty_without_schema" if empty_without_schema else
                         "match" if required <= fields else "mismatch",
            field_variant=label, documented_field_count=len(required),
            documented_field_overlap=overlap, missing_documented_field_count=len(required) - overlap,
        )
    return report


def warnings_for(report):
    warnings = []
    if report["type_status"] == "mismatch":
        warnings.append("RETURN_TYPE_CONTRACT_MISMATCH")
    if report["field_status"] == "mismatch":
        warnings.append("RETURN_FIELDS_CONTRACT_MISMATCH")
    if report["field_status"] == "empty_without_schema":
        warnings.append("RETURN_FIELDS_UNVERIFIABLE_EMPTY")
    return warnings
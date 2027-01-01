"""Compare documented public return contracts without inventing dynamic fields."""
from collections.abc import Mapping
import re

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


def _field_check(required, fields):
    if fields is None:
        return "not_applicable", None
    if not fields:
        return "empty_without_schema", 0
    overlap = len(required & fields)
    return ("match" if overlap == len(required) else "mismatch"), overlap


def _put_field_counts(report, required, overlap, prefix=""):
    if overlap is not None:
        report.update({
            prefix + "documented_field_count": len(required),
            prefix + "documented_field_overlap": overlap,
            prefix + "missing_documented_field_count": len(required) - overlap,
        })



def _check_year_window(report, contract, required, fields):
    """Pinned stock_research_report_em uses upstream currentYear + 0/1/2.
    Its six column labels are dynamic, not optional and not an ambiguous
    selector. Check the entire consecutive year/pair structure and every
    stable documented field. No other contract uses this exception.
    """
    spec=contract["year_window"]
    suffixes=set(spec["suffixes"]);width=spec["length"]
    pattern=re.compile(r"([0-9]{4})-("+"|".join(re.escape(x) for x in sorted(suffixes))+r")")
    stable={name for name in required if not pattern.fullmatch(name)}
    slots={f"forecast_year_{i}:{suffix}" for i in range(width) for suffix in suffixes}
    semantic=stable|slots
    if fields is None:
        report["field_status"]="not_applicable";return
    if not fields:
        report["field_status"]="empty_without_schema";_put_field_counts(report,semantic,0);return
    groups={}
    for field in fields:
        match=pattern.fullmatch(field)
        if match:groups.setdefault(int(match[1]),set()).add(match[2])
    years=sorted(groups)
    valid=(len(years)==width and years==list(range(years[0],years[0]+width))
           and all(groups[year]==suffixes for year in years))
    report["forecast_years"]=years
    report["year_window_status"]="match" if valid else "mismatch"
    overlap=len(stable&fields)+(len(slots) if valid else 0)
    report["field_status"]="match" if valid and stable<=fields else "mismatch"
    _put_field_counts(report,semantic,overlap)

def assess(entry, raw, arguments=None):
    actual = observed_type(raw)
    expected = entry.get("response_type", "unknown")
    contract = entry.get("field_contract") or {"mode": "dynamic"}
    mode = contract.get("mode", "dynamic")
    fields = actual_fields(raw, actual)
    type_status = "unknown" if expected == "unknown" else "match" if expected == actual else "mismatch"
    report = {
        "expected_type": expected, "actual_type": actual, "type_status": type_status,
        "field_mode": mode, "field_status": "dynamic",
    }

    required = set(contract.get("fields", []))
    if mode == "explicit" and contract.get("year_window"):
        _check_year_window(report,contract,required,fields)
        return report
    if mode == "variant":
        arguments = arguments or {}
        matching = [
            variant for variant in contract["variants"] if variant.get("selector") and
            all(key in arguments and arguments[key] in values
                for key, values in variant["selector"].items())
        ]
        if len(matching) != 1 or not matching[0]["fields"]:
            # Neither the presence nor absence of response columns proves which
            # request branch the provider selected. Only check documented common fields.
            report["field_status"] = "unresolved_variant"
            if required:
                report["common_field_status"], overlap = _field_check(required, fields)
                _put_field_counts(report, required, overlap, prefix="common_")
            else:
                report["common_field_status"] = "not_declared"
            return report
        required = set(matching[0]["fields"])
        report["field_variant"] = matching[0]["label"]
    elif mode != "explicit":
        return report

    if required:
        report["field_status"], overlap = _field_check(required, fields)
        _put_field_counts(report, required, overlap)
    return report


def warnings_for(report):
    warnings = []
    if report["type_status"] == "mismatch":
        warnings.append("RETURN_TYPE_CONTRACT_MISMATCH")
    if report["field_status"] == "mismatch":
        warnings.append("RETURN_FIELDS_CONTRACT_MISMATCH")
    if report["field_status"] == "empty_without_schema":
        warnings.append("RETURN_FIELDS_UNVERIFIABLE_EMPTY")
    if report["field_status"] == "unresolved_variant":
        warnings.append("RETURN_VARIANT_UNRESOLVED")
        if report.get("common_field_status") == "mismatch":
            warnings.append("RETURN_COMMON_FIELDS_CONTRACT_MISMATCH")
    return warnings
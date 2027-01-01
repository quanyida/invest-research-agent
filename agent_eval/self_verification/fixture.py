"""Explicit fixed source-table fixtures, never prebuilt receipts or Agent facts."""
import hashlib
import json

def source_evidence(run_id, seq, *, entity="贵州茅台", period="2024年", metric="营业收入",
                    value="20", unit="亿元", turn=1, tool="get_frozen_financial_facts",
                    source_url=None, weights=None, **extra):
    row = {"entity": entity, "entity_id": extra.get("entity_id", entity), "period": period, "value": value}
    fields = {"value": {"metric": metric, "unit": unit, "kind": "source_value"}}
    for key in ("is_aggregate", "aggregate", "derived_from", "aggregation"):
        if extra.get(key):
            fields["value"]["aggregate"] = True
    if extra.get("is_atomic") is False:
        fields["value"]["derived"] = True
    if weights:
        for key, amount in weights.items():
            row[key] = amount
            fields[key] = {"metric": key, "unit": "倍", "kind": "weight"}
    schema = {"version": 1, "entity_field": "entity", "entity_id_field": "entity_id",
              "period_field": "period", "scope": {"market": "A",
                "basis": "single_quarter" if "Q" in str(period) else "annual" if "年" in str(period) else "day",
                "report_scope": extra.get("scope", "as_reported")}, "fields": fields}
    if extra.get("period_label"):
        schema["period"] = extra["period_label"]
        schema["period_label_fields"] = ["period"]
        schema["scope"]["basis"] = "annual" if "年" in extra["period_label"] else schema["scope"]["basis"]
    data = {"type": "table", "columns": list(row), "rows": [row], "source_row_indices": [0], "source_total_rows": 1}
    raw = json.dumps({"meta": {"numeric_schema": schema}, "data": data, "quality": {"status": "valid"}},
                     ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {"id": f"E{turn}-{seq}", "seq": seq, "run_id": str(run_id),
            "tool": tool, "source_tool": tool, "source_title": f"示例公告 {seq}",
            "source_url": source_url or f"https://example.com/report/{seq}",
            "source_raw_json": raw, "raw_text": raw, "source_verification_contract": "dsh_numeric_v1",
            "source_snapshot_sha256": hashlib.sha256(raw.encode("utf8")).hexdigest()}

def ref(row, field="value", row_index=0):
    return {"evidence_id": row.get("citation_id") or row["id"],
            "field_path": "data.rows." + field, "row_index": row_index}

def fixture_audits(rows):
    # Unit tests only. The live adapter below uses actual Collector audits.
    return [{"step": row["seq"], "run_id": row["run_id"], "tool": row["source_tool"], "status": "ok",
             "evidence_ids": [row.get("citation_id") or row["id"]],
             "evidence_sha256": {row.get("citation_id") or row["id"]: row["source_snapshot_sha256"]}
             if "source_snapshot_sha256" in row else {}, "args_hash": "fixture"}
            for row in rows if row.get("run_id") and row.get("source_tool")]

"""Immutable metadata shared by runtime search and historical selector evaluation."""
from functools import lru_cache
import json

from .catalog import CATALOG_PATH


@lru_cache(maxsize=1)
def _metadata_json():
    rows = json.loads(CATALOG_PATH.read_text(encoding="utf8"))["interfaces"]
    metadata = []
    for row in rows:
        fields = list(dict.fromkeys(
            [field["name"] for field in row.get("response_fields", [])]
            + row.get("field_contract", {}).get("fields", [])
            + [field for variant in row.get("field_contract", {}).get("variants", [])
               for field in variant.get("fields", [])]
        ))
        metadata.append({
            "name": row["name"], "description": row["description"],
            "category": row["data_category"],
            "parameters_summary": [
                [p["name"], p["type"], str(p.get("description") or p.get("desc") or "")[:100]]
                for p in row["parameters"]
            ],
            "return_fields": fields,
            "field_contract_mode": row.get("field_contract", {}).get("mode", "dynamic"),
        })
    if len(metadata) != 392 or len({row["name"] for row in metadata}) != len(metadata):
        raise ValueError("catalog_metadata_incomplete")
    return json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))


def metadata():
    return json.loads(_metadata_json())

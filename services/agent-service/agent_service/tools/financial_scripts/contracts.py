"""Deployment-generated business contracts (no upstream interface names)."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import json
from jsonschema import Draft202012Validator

PREFIX="mcp__investment_data__"
@dataclass(frozen=True)
class Script:
    name:str
    description:str
    schema:dict
    endpoint:str
    view:str

@lru_cache(maxsize=1)
def scripts():
    out={}
    for r in json.loads(Path(__file__).with_name("business_contracts.json").read_text("utf8")):
        Draft202012Validator.check_schema(r["schema"])
        spec=Script(r["name"],r["description"],r["schema"],r["endpoint"],r["view"])
        entries=out.setdefault(r["skill"],{})
        if spec.name in entries:raise RuntimeError("duplicate business script")
        entries[spec.name]=spec
    return out

BUSINESS_ENDPOINTS=frozenset(spec.endpoint for entries in scripts().values() for spec in entries.values())
HIDDEN=frozenset(PREFIX+n for n in BUSINESS_ENDPOINTS)
SKILL_NAMES=frozenset(scripts())

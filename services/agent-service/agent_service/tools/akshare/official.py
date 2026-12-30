"""Local, pinned AKShare discovery. Data execution belongs to the platform."""
from __future__ import annotations

import inspect
import json
import re
from dataclasses import replace
from functools import lru_cache
from importlib.metadata import version
from types import MappingProxyType

from .catalog import CATALOG_PATH, _explicit_choices, load_definitions


def _verified(definition, row, info, signature):
    if info.get("name") != row["name"] or not info.get("documented"):
        return None, "missing_official_contract"
    # Official no-parameter docs use a placeholder row.
    documented = [item for item in info.get("params", []) if item["name"] not in {"", "-"}]
    official = {item["name"]: item for item in documented}
    params = row["parameters"]
    if len(official) != len(documented) or set(official) != {p["name"] for p in params}:
        return None, "parameter_names"
    actual = signature.parameters
    if list(actual) != [p["name"] for p in params]:
        return None, "signature_names"

    schema = definition.parameters_schema()
    for param in params:
        name = param["name"]
        doc = official[name]
        real = actual[name]
        spec = schema["properties"][name]
        actual_type = inspect.formatannotation(real.annotation)
        if doc["type"] != param["type"] or actual_type != param["type"] or "type" not in spec:
            return None, "parameter_type"
        if real.kind not in (real.POSITIONAL_OR_KEYWORD, real.KEYWORD_ONLY):
            return None, "parameter_kind"
        if (real.default is real.empty) != param["required"] or (
            real.default is not real.empty
            and (not param["default_known"] or type(real.default) is not type(param["default"])
                 or real.default != param["default"])
        ):
            return None, "required_or_default"
        text = doc.get("desc", "").strip()
        choices, _ = _explicit_choices(text, param)
        if set(choices) != set(spec.get("enum", [])):
            return None, "enum"
        if text and text != "-":
            spec["description"] = text
    return replace(
        definition, description=info["desc"].strip() or definition.description,
        _parameters_json=json.dumps(schema, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
    ), None


@lru_cache(maxsize=1)
def official_registry():
    """Share only immutable templates, never an Agent, Toolkit or candidate set."""
    import akshare as ak
    from akshare.exceptions import InvalidParameterError

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    if version("akshare") != catalog["akshare_version"]:
        raise ValueError("AKShare metadata must match the pinned data-platform catalog")
    rows = {row["name"]: row for row in catalog["interfaces"]}
    allowed, rejected = {}, {}
    for definition in load_definitions():
        name = definition.name
        row = rows[name]
        if not (row["callable"] and row["status"] == "source_verified" and row["platform_tool"] == "get_data"):
            rejected[name] = "platform_excluded"
            continue
        try:
            info = ak.interface_info(name)
            signature = inspect.signature(getattr(ak, name))  # inspect only, never invoke
        except (InvalidParameterError, AttributeError, TypeError, ValueError):
            rejected[name] = "metadata_unavailable"
            continue
        resolved, reason = _verified(definition, row, info, signature)
        if resolved is None:
            rejected[name] = reason
        else:
            allowed[name] = resolved
    return MappingProxyType(allowed), MappingProxyType(rejected)


_CLAUSE = re.compile(r"[，,、；;。！？\n]|以及|同时|和|及")
_ENDPOINT = re.compile(r"\b(?:stock|index)_[A-Za-z0-9_]{3,58}\b")


def discover(query, allowed, lookup, limit, *, exclude=(), diagnostics=None):
    """Use official ranks with separate clause coverage and category diversity."""
    query = query.strip()[:512]
    if not query or limit <= 0:
        return [], 0
    exact = list(dict.fromkeys(_ENDPOINT.findall(query)))[:4]
    clauses = [s.strip() for s in _CLAUSE.split(query) if len(s.strip()) >= 2][:4]
    pools, seen = {}, set(exclude)
    for part in dict.fromkeys([*exact, *clauses, query]):
        rows = lookup(part, limit=32, category="stock", documented_only=True)
        found = [(name, float(score)) for name, score in zip(rows["接口名"], rows["匹配分"]) if name in allowed]
        if part in exact:
            found = [(name, score) for name, score in found if name == part]
        # An isolated tiny substring hit is not evidence of relevance.
        threshold = max(4, found[0][1] * .45) if found else 4
        pools[part] = [name for name, score in found if score >= threshold]
    result, categories = [], set()

    def take(pool, diverse=False):
        for name in pool:
            category = allowed[name].data_category
            if name in seen or (diverse and category in categories):
                continue
            seen.add(name)
            categories.add(category)
            result.append(name)
            return True
        return False

    for part in dict.fromkeys([*exact, query, *clauses]):
        if len(result) == limit:
            break
        take(pools[part], diverse=part not in exact and part != query)
    for diverse in (True, False):
        while len(result) < limit:
            if not any(take(pool, diverse) for pool in pools.values()):
                break
    candidates = {name for pool in pools.values() for name in pool}
    if diagnostics is not None:
        diagnostics["duplicate_count"] = len(candidates.intersection(exclude))
    return result, len(candidates)

"""Catalog-backed, read-only AKShare queries with on-demand SQLite caching."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, time as clock_time, timezone
from decimal import Decimal
from hashlib import sha256
import importlib
import inspect
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
from threading import Lock
import time
from uuid import uuid4

import pandas as pd
from requests.exceptions import ConnectionError as ProviderConnectionError, Timeout as ProviderTimeout

from app.data_contract import assess, warnings_for
from app.source_links import LINK_KIND, query_source_url

LOG = logging.getLogger(__name__)
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]+$")
MAX_PAYLOAD_BYTES = 64 * 1024 * 1024
MAX_PREVIEW_BYTES = 256 * 1024
TTL = {
    "realtime_quote": 30, "intraday_quote": 60, "historical_quote": 1800,
    "financial_statement": 3600, "capital_flow": 120, "historical_flow": 1800,
    "shareholder": 3600, "company_reference": 1800, "default": 600,
}
CACHE_ENVELOPE_VERSION = 3
SECRET_PARAM = re.compile(r"token|password|secret|api.?key|credential|cookie|header", re.I)


class DataError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def dumps(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def plain(value):
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, Mapping):
        if len(set(map(str, value))) != len(value):
            raise DataError("UNSUPPORTED_RESULT", "Duplicate converted object keys")
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (datetime, date, clock_time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f") if value.is_finite() else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, bool, int)):
        return value
    if type(value).__module__.startswith("numpy"):
        if type(value).__name__ == "datetime64":
            return plain(pd.Timestamp(value))
        if hasattr(value, "tolist"):
            return plain(value.tolist())
    raise DataError("UNSUPPORTED_RESULT", f"Unsupported value type: {type(value).__name__}")


def tabular_index(index):
    if isinstance(index, pd.RangeIndex) and index.start == 0 and index.step == 1 and index.name is None:
        return None
    return {"names": list(index.names), "values": plain(index.tolist())}


def normalize(value, *, return_type=None):
    if isinstance(value, pd.DataFrame):
        cols = [str(column) for column in value.columns]
        if len(set(cols)) != len(cols):
            raise DataError("UNSUPPORTED_RESULT", "Duplicate converted table columns")
        rows = [{col: plain(cell) for col, cell in zip(cols, row)}
                for row in value.itertuples(index=False, name=None)]
        result = {"type": return_type or "table", "columns": cols, "rows": rows}
        if (index := tabular_index(value.index)) is not None:
            result["index"] = index
        return result
    if isinstance(value, pd.Series):
        return {"type": "series", "name": plain(value.name), "index": tabular_index(value.index),
                "rows": [plain(v) for v in value]}
    if isinstance(value, Mapping):
        return {"type": "object", "value": plain(value)}
    if isinstance(value, (list, tuple)):
        return {"type": "list", "rows": plain(value)}
    return {"type": "object", "value": plain(value)}


def _input_value(value, level=0):
    if level > 2:
        raise DataError("INVALID_ARGUMENTS", "Input nesting is too deep")
    if isinstance(value, list) and len(value) <= 100:
        return [_input_value(item, level + 1) for item in value]
    if isinstance(value, str) and len(value) <= 2048:
        if "\\x00" in value or "://" in value or value.startswith(("/", "\\\\")) or re.match(r"^[A-Za-z]:[\\\\/]", value):
            raise DataError("INVALID_ARGUMENTS", "File paths and URLs are not supported inputs")
        return value
    if isinstance(value, (bool, int)) or value is None or (isinstance(value, float) and math.isfinite(value)):
        return value
    raise DataError("INVALID_ARGUMENTS", "Expected a short scalar or list of scalars")


class Catalog:
    def __init__(self, path: Path):
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        self.commit = raw["commit"]
        self.files = raw["files"]
        self.entries = {}
        for row in raw["interfaces"]:
            name = row["name"]
            if not IDENTIFIER.fullmatch(name) or name in self.entries:
                raise ValueError(f"Invalid/duplicate interface: {name}")
            self.entries[name] = row

    def get(self, name):
        if name not in self.entries:
            raise DataError("UNKNOWN_INTERFACE", "Interface is not in the pinned stock catalog")
        return self.entries[name]

    def search(self, query, limit):
        terms = query.casefold().split()
        rows = []
        for name, entry in self.entries.items():
            haystack = f"{name} {entry.get('description', '')} {entry.get('doc_file', '')}".casefold()
            if all(t in haystack for t in terms):
                rows.append({"name": name, "description": entry.get("description", ""),
                             "doc_file": entry.get("doc_file"), "status": entry.get("status")})
        rows.sort(key=lambda item: (not item["name"].casefold().startswith(query.casefold()), item["name"]))
        return {"total": len(rows), "interfaces": rows[:limit], "documentation_commit": self.commit}


class AKShareProvider:
    def __init__(self, module=None):
        self._module = module

    def resolve(self, entry):
        if self._module is None:
            self._module = importlib.import_module("akshare")
        fn = getattr(self._module, entry["name"], None)
        if not callable(fn):
            raise DataError("UNAVAILABLE_INTERFACE", "Pinned documented function is not exported")
        return fn

    def prepare(self, entry, params):
        if not isinstance(params, dict) or len(params) > 32:
            raise DataError("INVALID_ARGUMENTS", "params must contain at most 32 named arguments")
        fn = self.resolve(entry)
        sig = inspect.signature(fn)
        values = {}
        for name, value in params.items():
            if name not in sig.parameters or SECRET_PARAM.search(name):
                raise DataError("INVALID_ARGUMENTS", f"Unsupported parameter: {name}")
            p = sig.parameters[name]
            ann = p.annotation
            kind = ann if isinstance(ann, str) else getattr(ann, "__name__", "")
            type_map = {"str": str, "int": int, "float": (float, int), "bool": bool, "list": list}
            if kind in type_map and not (value is None and p.default is None):
                if not isinstance(value, type_map[kind]) or (kind in ("int", "float") and isinstance(value, bool)):
                    raise DataError("INVALID_ARGUMENTS", f"{name} must be {kind}")
            values[name] = _input_value(value)
        try:
            bound = sig.bind(**values)
        except TypeError as exc:
            raise DataError("INVALID_ARGUMENTS", str(exc)) from None
        identity = dict(bound.arguments)
        for name, p in sig.parameters.items():
            if name not in identity and p.default is not inspect.Parameter.empty and not SECRET_PARAM.search(name):
                identity[name] = plain(p.default)
        return fn, values, identity


class Cache:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "data-cache.sqlite3"
        self.locks = [Lock() for _ in range(64)]
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, expires REAL NOT NULL, payload TEXT NOT NULL)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=4)

    def get(self, key, now):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM cache WHERE key=? AND expires>?", (key, now)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, now, ttl, value):
        payload = dumps(value)
        if len(payload.encode("utf8")) > MAX_PAYLOAD_BYTES:
            raise DataError("RESULT_TOO_LARGE", "Result exceeds the local storage limit; query a narrower range")
        with self.connect() as db:
            db.execute("DELETE FROM cache WHERE expires<=?", (now,))
            db.execute("INSERT INTO cache VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET expires=excluded.expires, payload=excluded.payload",
                       (key, now + ttl, payload))


class DataService:
    def __init__(self, catalog, provider, cache, *, clock=time.time):
        self.catalog, self.provider, self.cache, self.clock = catalog, provider, cache, clock

    def _result(self, name, params, cache_mode):
        entry = self.catalog.get(name)
        fn, values, identity = self.provider.prepare(entry, params)
        policy = entry.get("cache_policy", "default")
        ttl = TTL.get(policy, TTL["default"])
        contract_identity = [entry.get(k) for k in ("data_category", "response_type", "normalized_type", "cache_policy", "field_contract")]
        key = sha256(dumps(["akshare", self.catalog.commit, CACHE_ENVELOPE_VERSION,
                            name, identity, contract_identity]).encode()).hexdigest()

        def invoke():
            for attempt in range(2):
                try:
                    result = fn(**values)
                    break
                except DataError:
                    raise
                except Exception as exc:
                    # A single retry only for transport disconnection or timeout.
                    # Rate limits, parser errors and other upstream refusals aren't retried.
                    if attempt == 0 and isinstance(exc, (ProviderConnectionError, ProviderTimeout)):
                        LOG.info("provider_retry interface=%s error_type=%s", name, type(exc).__name__)
                        time.sleep(0.2)
                        continue
                    LOG.warning("provider_failure interface=%s error_type=%s", name, type(exc).__name__)
                    raise DataError("UPSTREAM_FAILURE", f"AKShare query failed ({type(exc).__name__})") from None
            return {"data": normalize(result, return_type="time_series"
                                      if entry.get("normalized_type") == "time_series" else None),
                    "contract": assess(entry, result, identity),
                    "retrieved_at": utc_now()}

        warnings = []
        hit = False
        with self.cache.locks[int(key[:4], 16) % len(self.cache.locks)]:
            try:
                payload = self.cache.get(key, self.clock()) if cache_mode == "normal" else None
            except (sqlite3.Error, ValueError):
                payload = None
                warnings.append("CACHE_READ_FAILED")
            if payload is not None:
                hit = True
            else:
                payload = invoke()
                candidate = payload["data"]
                is_empty = candidate.get("rows", candidate.get("value")) in ([], {}, None, "")
                if not is_empty and cache_mode != "bypass" and not warnings_for(payload["contract"]):
                    try:
                        self.cache.put(key, self.clock(), ttl, payload)
                    except sqlite3.Error:
                        warnings.append("CACHE_WRITE_FAILED")
        LOG.info("query interface=%s cache_hit=%s mode=%s", name, hit, cache_mode)
        safe_identity = {k: v for k, v in identity.items() if not SECRET_PARAM.search(k)}
        return entry, payload, hit, ttl, warnings, safe_identity

    def snapshot(self, name, params, cache_mode="normal"):
        """Internal verified full provider snapshot, never an MCP endpoint."""
        if cache_mode not in {"normal", "refresh", "bypass"}:
            raise DataError("INVALID_ARGUMENTS", "Invalid cache mode")
        start = time.monotonic()
        entry, result, hit, ttl, warnings, identity = self._result(name, params, cache_mode)
        raw = result["data"]
        source_url = query_source_url(name, identity, raw)
        snapshot_bytes = dumps([name, identity, result["retrieved_at"], raw]).encode("utf8")
        if len(snapshot_bytes) > MAX_PAYLOAD_BYTES:
            raise DataError("RESULT_TOO_LARGE", "Provider snapshot exceeds the storage limit")
        snapshot_id = sha256(snapshot_bytes).hexdigest()
        empty = raw.get("rows", raw.get("value")) in ([], {}, None, "")
        return {
            "meta": {"provider": "akshare", "interface": name, "parameters": identity,
                     "snapshot_id": snapshot_id, "retrieved_at": result["retrieved_at"],
                     "request_id": uuid4().hex,
                     "duration_ms": round((time.monotonic() - start) * 1000, 2),
                     "documentation_commit": self.catalog.commit,
                     "data_category": entry.get("data_category", "unknown"),
                     "cache": {"hit": hit, "ttl_seconds": ttl, "mode": cache_mode,
                               "policy": entry.get("cache_policy", "default")}},
            "data": raw,
            "quality": {"status": "empty" if empty else "valid",
                        "warnings": warnings + warnings_for(result["contract"]),
                        "contract": result["contract"]},
            "source": {"provider": "akshare", "interface": name, "source_url": source_url,
                       "source_link_kind": LINK_KIND if source_url else None,
                       "reporting_scope": "unknown", "currency": "unknown", "unit": "unknown"},
        }

    def read_adapter_page(self, name, params, offset=0, max_rows=40, cache_mode="normal"):
        """Internal inventory/contract diagnostic; not an MCP API."""
        if cache_mode not in {"normal", "refresh", "bypass"} or not 0 <= offset <= 10_000_000 or not 1 <= max_rows <= 500:
            raise DataError("INVALID_ARGUMENTS", "Invalid offset, max_rows or cache mode")
        start = time.monotonic()
        entry, result, hit, ttl, warnings, identity = self._result(name, params, cache_mode)
        # Build provenance from the full cached/fresh response, before pagination.
        # Catalog source_url is an example target, never a per-query evidence URL.
        source_url = query_source_url(name, identity, result["data"])
        data = dict(result["data"])
        if "rows" in data:
            full = data["rows"]
            page = []
            budget = MAX_PREVIEW_BYTES
            for row in full[offset:offset + max_rows]:
                size = len(dumps(row).encode("utf8"))
                if budget - size < 0:
                    break
                budget -= size
                page.append(row)
            if not page and offset < len(full):
                raise DataError("PREVIEW_ROW_TOO_LARGE", "One row exceeds the tool output size limit")
            data["rows"] = page
            if data.get("index"):
                data["index"] = {**data["index"], "values": data["index"]["values"][offset:offset + len(page)]}
            total = len(full)
            data["page"] = {"total_rows": total, "offset": offset,
                            "returned_rows": len(page), "truncated": offset > 0 or offset + len(page) < total}
            empty = not total
        else:
            if len(dumps(data).encode()) > MAX_PREVIEW_BYTES:
                raise DataError("PREVIEW_TOO_LARGE", "Object exceeds the tool output size limit")
            empty = data.get("value") in ([], {}, None, "")
        return {"meta": {"provider": "akshare", "interface": name, "parameters": identity,
                         "request_id": uuid4().hex, "retrieved_at": result["retrieved_at"],
                         "duration_ms": round((time.monotonic() - start) * 1000, 2),
                         "documentation_commit": self.catalog.commit,
                         "data_category": entry.get("data_category", "unknown"),
                         "cache": {"hit": hit, "ttl_seconds": ttl, "mode": cache_mode,
                                   "policy": entry.get("cache_policy", "default")}},
                "data": data, "quality": {"status": "empty" if empty else "valid",
                                           "warnings": warnings + warnings_for(result["contract"]),
                                           "contract": result["contract"]},
                "source": {"provider": "akshare", "interface": name, "source_url": source_url,
                            "source_link_kind": LINK_KIND if source_url else None,
                           "documented_fields": entry.get("response_fields", []),
                           "reporting_scope": "unknown", "currency": "unknown", "unit": "unknown"}}
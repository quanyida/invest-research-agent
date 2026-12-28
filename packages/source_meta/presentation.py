"""Bounded evidence display, never an input to citation or calculation checks."""
from __future__ import annotations

import json

MAX_BYTES = 24000
MAX_ROWS = 20
MAX_COLUMNS = 120
MAX_TEXT = 4000


class _Number(str):
    """JSON number token, without conversion to a binary float or JS number."""


def _load(raw):
    def constant(value):
        raise ValueError(value)
    return json.loads(raw, parse_int=_Number, parse_float=_Number, parse_constant=constant)


def _pretty(value, level=0):
    if isinstance(value, _Number):
        return str(value)
    if isinstance(value, (dict, list)) and value:
        pad = "  " * (level + 1)
        if isinstance(value, dict):
            lines = [json.dumps(k, ensure_ascii=False) + ": " + _pretty(v, level + 1)
                     for k, v in value.items()]
            begin, end = "{", "}"
        else:
            lines = [_pretty(v, level + 1) for v in value]
            begin, end = "[", "]"
        return begin + "\n" + pad + (",\n" + pad).join(lines) + "\n" + "  " * level + end
    return json.dumps(value, ensure_ascii=False)


def _simple(value):
    return value is None or isinstance(value, (str, bool))


def _cell(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value).lower()
    return str(value) if _simple(value) else _pretty(value)


def _matrix(data, names=None):
    if isinstance(data, list) and not data:
        return names or [], [], "matrix"
    if isinstance(data, list) and all(isinstance(row, dict) for row in data):
        keys = list(dict.fromkeys((names or []) + [k for row in data for k in row]))
        return keys, data, "records"
    if names and isinstance(data, list) and all(isinstance(row, list) and len(row) <= len(names) for row in data):
        return names, data, "matrix"
    if isinstance(data, dict) and all(_simple(v) for v in data.values()):
        return ["字段", "值"], [[k, v] for k, v in data.items()], "matrix"
    return None


def _count(value, default):
    if isinstance(value, _Number) and value.isdecimal() and len(value) <= 12:
        return max(int(value), default)
    return default


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _table(shape, total):
    names, rows, form = shape
    columns = [{"key": str(i), "label": name} for i, name in enumerate(names[:MAX_COLUMNS])]
    result = {"type": "table", "columns": columns, "rows": [], "total_rows": total,
              "returned_rows": len(rows), "displayed_rows": 0, "total_columns": len(names),
              "truncated": total > min(len(rows), MAX_ROWS) or len(names) > MAX_COLUMNS}
    # Refuse an impossibly large header; a bounded, labeled JSON preview is safer.
    if _size(result) > MAX_BYTES // 2:
        return None
    for row in rows[:MAX_ROWS]:
        if form == "records":
            cells = [_cell(row.get(name)) for name in names[:MAX_COLUMNS]]
        else:
            cells = [_cell(row[i]) if i < len(row) else None for i in range(len(columns))]
        result["rows"].append(cells)
        if _size(result) > MAX_BYTES - 1024:
            result["rows"].pop()
            result["truncated"] = True
            if not result["rows"]:
                return None
            break
    result["displayed_rows"] = len(result["rows"])
    return result


def structured_presentation(raw, *, title="", provider="", interface="", fetched_at=None):
    """Parse original JSON while available; never attempt to parse an SSE excerpt."""
    try:
        data = _load(raw)
    except (TypeError, ValueError, RecursionError):
        return None
    envelope = isinstance(data, dict) and (
        isinstance(data.get("rows"), list) or
        (isinstance(data.get("data"), list) and "columns" in data)
    )
    body = data if not envelope else data.get("rows", data.get("data"))
    names = data.get("columns") if envelope else None
    if not (isinstance(names, list) and all(type(v) is str for v in names)):
        names = None
    shape = _matrix(body, names)
    result = None
    if shape is not None:
        total = _count(data.get("total_rows"), len(shape[1])) if envelope else len(shape[1])
        result = _table(shape, total)
        if result and envelope and data.get("truncated") is True:
            result["truncated"] = True
    if result is None:
        value = _pretty(data)
        result = {"type": "json", "json": value[:MAX_TEXT], "truncated": len(value) > MAX_TEXT}
    result.update(title=str(title or "")[:160], provider=str(provider or "")[:120],
                  interface=str(interface or "")[:160])
    if fetched_at:
        result["fetched_at"] = str(fetched_at)[:40]
    return result


def evidence_presentation(evidence):
    """Optional display-only field for public/persisted evidence; fail open."""
    if evidence.get("empty_result"):
        return None
    if isinstance(existing := evidence.get("presentation"), dict):
        return existing
    title = evidence.get("source_document_title") or evidence.get("source_title") or ""
    kind = evidence.get("source_type")
    text = str(evidence.get("raw_excerpt") or evidence.get("raw_text") or "")
    if kind == "api":
        # The source callback did not produce a preview; this may be clipped JSON.
        return None
    if kind == "file" or evidence.get("file_location"):
        mode = "document"
    elif evidence.get("source_url") or evidence.get("source_items"):
        mode = "article"
    elif text:
        mode = "text"
    else:
        return None
    return {"type": mode, "title": str(title)[:160], "text": text[:MAX_TEXT],
            "truncated": len(text) > MAX_TEXT}

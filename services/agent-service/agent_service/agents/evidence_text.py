"""把工具返回的 JSON 证据摊平成可读文本。

MCP 工具常见三种形态，直接塞进成文 prompt 都会掉信息：

- 双层包 JSON：``{"code":1,"msg":"success","data":"[{\\"公告标题\\":…}]"}``
  —— ``data`` 是一段**被转义的 JSON 字符串**，模型看到一坨反斜杠，容易误判成"没数据"；
- 列表包字段：``{"provider":"google_news","results":[{…}]}``；
- 纯文本：原样返回。

这里只做"摊平"，不改字段名、不翻译、不总结——字段名本身就是工具作者给的语义
（``公告标题`` / ``snippet`` / ``published_at``），保留原样模型才好引用。
"""
from __future__ import annotations

import json
import logging
import re

logger = logging.getLogger(__name__)

MAX_ROWS = 20
MAX_FIELD_CHARS = 1200
MAX_TOTAL_CHARS = 12000
_LIST_KEYS = ("data", "results", "items", "list", "rows", "records", "dataList")
_TEXT_KEYS = ("text", "content", "markdown", "answer")
_TAG = re.compile(r"<[^>]{1,40}>")


def _loads(text: str) -> object | None:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None


def _unwrap(data: object, depth: int = 2) -> object:
    """剥掉 ``{"code":1,"data":"<转义 JSON>"}`` 这类外壳，最多剥 ``depth`` 层。"""

    for _ in range(max(0, depth)):
        if isinstance(data, dict) and isinstance(data.get("data"), str):
            inner = _loads(data["data"])
            if inner is not None:
                data = inner
                continue
        break
    return data


def rows_of(data: object) -> list[dict] | None:
    """从各种外壳里取出记录列表；取不到返回 None。"""

    data = _unwrap(data)
    if isinstance(data, list):
        values = [item for item in data if isinstance(item, dict)]
        return values or None
    if isinstance(data, dict):
        for key in _LIST_KEYS:
            value = _unwrap(data.get(key))
            if isinstance(value, list):
                values = [item for item in value if isinstance(item, dict)]
                if values:
                    return values
            if isinstance(value, dict):
                return [value]
    return None


def _clean(value: object) -> str:
    text = str(value if value is not None else "")
    text = _TAG.sub("", text)
    # 只压空格、不压换行：iFinD 的财务数据常常是 markdown 表格，换行就是结构。
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > MAX_FIELD_CHARS:
        text = text[:MAX_FIELD_CHARS] + "…"
    return text


def _line(index: int, row: dict) -> str:
    parts = []
    for key, value in row.items():
        if value is None or value == "":
            continue
        text = _clean(value)
        if not text:
            continue
        parts.append(f"{key}: {text}")
    return f"[{index}] " + " ｜ ".join(parts)


def readable(raw: str) -> str:
    """把一条工具原始返回转成模型能直接读的文本；解析不了就原样返回。"""

    text = str(raw or "").strip()
    if not text or text[0] not in "[{":
        return text

    data = _loads(text)
    if data is None:
        return text

    rows = rows_of(data)
    if rows:
        body = "\n".join(_line(i, row) for i, row in enumerate(rows[:MAX_ROWS], 1))
        return body[:MAX_TOTAL_CHARS]

    # 单条对象但没有列表字段：看看是不是纯文本壳子
    unwrapped = _unwrap(data)
    if isinstance(unwrapped, dict):
        for key in _TEXT_KEYS:
            value = unwrapped.get(key)
            if isinstance(value, str) and len(value.strip()) > 0:
                return _clean(value)
    if isinstance(unwrapped, str) and unwrapped.strip():
        return _clean(unwrapped)
    return text


def is_empty(raw: str) -> bool:
    """解包后没有任何记录，或只剩一句"查不到"。"""

    text = str(raw or "").strip()
    if not text:
        return True
    data = _loads(text)
    if data is None:
        return False
    data = _unwrap(data)
    if isinstance(data, list):
        return not [item for item in data if item]
    if isinstance(data, dict):
        for key in _LIST_KEYS:
            value = _unwrap(data.get(key))
            if isinstance(value, list):
                return not [item for item in value if item]
    return False
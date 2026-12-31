"""Build immutable Agent tool definitions from the pinned data-platform catalog."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any


CATALOG_PATH = (
    Path(__file__).resolve().parents[4]
    / "investment-data-platform/app/providers/catalog.json"
)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_TYPE_MAP: dict[str, str | tuple[str, ...]] = {
    "str": "string",
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "list": "array",
    "Optional[str]": ("string", "null"),
}
_SMART_PUNCTUATION = str.maketrans("“”‘’，；：", "\"\"'',;:")
_CHOICE = re.compile(r"\bchoice(?:\s+of)?\s*(\{[^{}]*\})", re.I)
_FROM_CHOICE = re.compile(r"从\s*(\{[^{}]*\})\s*中选择")
_EXAMPLE_QUALIFIER = re.compile(r"(?:e\.g\.|for example|例如|举例|示例)\s*[,;]?\s*$", re.I)
_SENTINEL = re.compile(r"(?:XXXX|每个季度末|具体股票代码|^…$|^\.\.\.$)", re.I)
_QUOTED = r'''(?:"[^"]*"|'[^']*')'''

# Domain navigation follows the nine official stock documentation pages.
# Keep interface-level data_category unchanged: it governs data semantics,
# caching and scope checks, not the choice of Skill.
_OFFICIAL_GROUPS = {
    "stock_quote": ("akshare-stock-quote", "股票数据-行情数据"),
    "stock_finance": ("akshare-stock-financial", "股票数据-财务与主营"),
    "stock_holder": ("akshare-stock-holder", "股票数据-股东与机构"),
    "stock_issue": ("akshare-stock-issuance", "股票数据-发行、上市与分红"),
    "stock_valuation": ("akshare-stock-valuation", "股票数据-估值与市场指标"),
    "stock_flow": ("akshare-stock-flow", "股票数据-资金与交易"),
    "stock_board": ("akshare-stock-board", "股票数据-板块与热度"),
    "stock_research": ("akshare-stock-research", "股票数据-研报、预测与资讯"),
    "stock_other": ("akshare-stock-other", "股票数据-其他"),
}
GROUP_DESCRIPTIONS = MappingProxyType({key: value[1] for key, value in _OFFICIAL_GROUPS.items()})
GROUP_SKILLS = MappingProxyType({key: value[0] for key, value in _OFFICIAL_GROUPS.items()})


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """A single endpoint; the JSON string is an immutable schema template."""

    name: str
    description: str
    group: str
    data_category: str
    uncertain_parameters: tuple[str, ...]
    _parameters_json: str = field(repr=False)

    def parameters_schema(self) -> dict[str, Any]:
        """Return a fresh schema so Toolkit mutations never leak across runs."""
        return json.loads(self._parameters_json)


def _explicit_choices(description: str, param: dict[str, Any]) -> tuple[tuple[Any, ...], bool]:
    """Recognize a closed choice list; examples and symbolic patterns are not enums."""
    doc = description.translate(_SMART_PUNCTUATION)
    match = _CHOICE.search(doc) or _FROM_CHOICE.search(doc)
    choices: tuple[Any, ...] = ()
    if match:
        if _EXAMPLE_QUALIFIER.search(doc[:match.start()]):
            return (), True
        group = match[1]
        try:
            collection = ast.literal_eval(group)
        except (ValueError, SyntaxError):
            # A few documented maps use unquoted Chinese descriptions. Parse
            # only a sequence of quoted keys whose values are separated by
            # commas or semicolons. Do not extract random quoted examples.
            body = group[1:-1].strip().rstrip(";").strip()
            items = re.split(rf"[,;]\s*(?={_QUOTED}\s*:)", body)
            pairs = [re.fullmatch(rf"({_QUOTED})\s*:\s*[^:]+", item) for item in items]
            if len(pairs) > 1 and all(pairs):
                choices = tuple(ast.literal_eval(pair[1]) for pair in pairs if pair)
        else:
            if isinstance(collection, dict):
                choices = tuple(collection)
            elif isinstance(collection, set) and all(isinstance(x, str) for x in collection):
                # Keep the order of spelling in pinned docs, not set iteration order.
                choices = tuple(ast.literal_eval(token) for token in re.findall(_QUOTED, group))
    elif param["name"] == "adjust" and param.get("default") == "" and "复权" in doc:
        # This particular documented convention uses prose rather than
        # braces. Recognize only the named adjustment modes spelled out.
        modes = re.findall(r"(?<![\w-])(qfq(?:-factor)?|hfq(?:-factor)?)\s*:", doc)
        if modes:
            choices = ("", *modes)
    elif param["name"] == "symbol" and "{" in doc:
        # Other literal keyed option maps exist (e.g. stock_a_high_low_statistics).
        body = re.search(r"\{[^{}]*\}", doc)
        if body:
            try:
                mapping = ast.literal_eval(body[0])
            except (ValueError, SyntaxError):
                return (), True
            if isinstance(mapping, dict) and all(isinstance(x, str) for x in mapping):
                choices = tuple(mapping)
    if not choices:
        return (), bool(match)
    if any(not isinstance(value, str) or _SENTINEL.search(value) for value in choices):
        return (), True
    if param.get("default_known") and param["default"] not in choices:
        # An empty default frequently means the documented list is open to
        # 'all'. Include it when verified by the signature; other
        # discrepancies may be outdated docs, so do not narrow the argument.
        if param["default"] == "":
            choices = ("", *choices)
        else:
            return (), True
    return tuple(dict.fromkeys(choices)), False


def _definition(entry: dict[str, Any]) -> ToolDefinition:
    name = entry["name"]
    if not _IDENTIFIER.fullmatch(name) or not entry["callable"]:
        raise ValueError(f"Invalid AKShare catalog endpoint: {name}")
    category = entry["data_category"]
    group = Path(entry["doc_file"]).stem
    if entry["doc_file"] != group + ".md" or group not in GROUP_SKILLS:
        raise ValueError(f"Unmapped official stock documentation for {name}: {entry['doc_file']}")
    properties: dict[str, dict[str, Any]] = {}
    required, uncertain = [], []
    for param in entry["parameters"]:
        key = param["name"]
        if not _IDENTIFIER.fullmatch(key) or key in properties:
            raise ValueError(f"Invalid parameter in {name}: {key}")
        kind = _TYPE_MAP.get(param["type"])
        if param.get("default_known") and param["default"] is None and isinstance(kind, str):
            kind = (kind, "null")
        spec: dict[str, Any] = {}
        if kind:
            spec["type"] = kind
        if param.get("default_known") and not param["required"]:
            spec["default"] = param["default"]
        if param["required"]:
            required.append(key)
        doc = (param.get("description") or "").strip()
        if doc and doc != "-":
            spec["description"] = doc
        choices, uncertain_enum = _explicit_choices(doc, param)
        if choices and kind == "string":
            spec["enum"] = choices
        if not kind or uncertain_enum or (not param["required"] and not param.get("default_known")):
            uncertain.append(key)
        properties[key] = spec
    schema = {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
    description = entry["description"].strip() or entry["sections"][-1]
    if entry.get("limits") and entry["limits"] not in {"-", "单次获取所有数据"}:
        description += "。范围：" + entry["limits"]
    if uncertain:
        description += "。未声明精确类型或闭合选项的参数以官方说明为准：" + "、".join(uncertain)
    return ToolDefinition(
        name, description, group, category, tuple(uncertain),
        json.dumps(schema, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
    )


@lru_cache(maxsize=4)
def _load_cached(path: Path) -> tuple[ToolDefinition, ...]:
    catalog = json.loads(path.read_text(encoding="utf-8"))
    definitions = tuple(_definition(row) for row in catalog["interfaces"])
    if len(definitions) != 392 or len({tool.name for tool in definitions}) != len(definitions):
        raise ValueError("Expected 392 unique callable AKShare catalog interfaces")
    return definitions


def load_definitions(path: Path | None = None) -> tuple[ToolDefinition, ...]:
    """Load static definitions; never build or cache a stateful Toolkit."""
    return _load_cached((path if path is not None else CATALOG_PATH).resolve())

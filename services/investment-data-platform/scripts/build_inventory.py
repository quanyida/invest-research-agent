"""Generate the stock catalog from a pinned official AKShare source checkout; never call providers."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

PIN = "ab8af016925ab9aa0b02f366ac706e775cfa61b2"
ORIGIN = "https://github.com/akfamily/akshare"
STOCK_DIR = Path("docs/data/stock")
INTERFACE = re.compile(r"^\s*\**接口\**\s*[：:]\s*([a-zA-Z_]\w*)\s*$")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
CODE_FENCE = re.compile(r"^\s*([~]{3,}|[\x60]{3,})(.*)$")
FIELD = re.compile(r"^\s*\**(目标地址|描述|限量|数据来源)\**\s*[：:]\s*(.*)$")
SECTION = re.compile(r"^\s*\**(输入参数|输出参数|接口示例|数据示例)\**(?:\s*[-—:：(\uff08]\s*(.*?))?\s*$")
DOC_FIELD = re.compile(
    r"(?i)(?:pdf|excel|xlsx?|公告|研报|报告|附件|文件).{0,6}(?:链接|网址|地址|url|下载)"
    r"|(?:链接|网址|地址|url|下载).{0,6}(?:pdf|excel|xlsx?|公告|研报|报告|附件|文件)"
)
NO_PARAMETER = {"-", "--", "—", "无", "无需参数", "None", ""}


def safe_literal(node):
    if node is None:
        return False, None
    try:
        value = ast.literal_eval(node)
        value = json.loads(json.dumps(value, allow_nan=False))
        return True, value
    except (ValueError, TypeError, OverflowError, SyntaxError):
        return False, None


def source_signature(path: Path, function_name: str) -> dict | None:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=path.name)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            args = node.args
            positional = args.posonlyargs + args.args
            defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
            pairs = [
                (a, d, "positional_only" if i < len(args.posonlyargs) else "positional_or_keyword")
                for i, (a, d) in enumerate(zip(positional, defaults))
            ] + [(a, d, "keyword_only") for a, d in zip(args.kwonlyargs, args.kw_defaults)]
            sig = []
            for arg, default, kind in pairs:
                known, value = safe_literal(default)
                sig.append(
                    {
                        "name": arg.arg,
                        "type": ast.unparse(arg.annotation) if arg.annotation else None,
                        "required": default is None,
                        "default": value,
                        "default_known": known,
                        "default_expression": ast.unparse(default) if default is not None and not known else None,
                        "kind": kind,
                    }
                )
            detected = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call) and isinstance(sub.func, (ast.Name, ast.Attribute)):
                    callee = sub.func.id if isinstance(sub.func, ast.Name) else sub.func.attr
                    format_name = {"read_excel": "excel", "read_pdf": "pdf", "read_csv": "csv",
                                   "read_parquet": "parquet"}.get(callee)
                    if format_name:
                        detected.add(format_name)
            return {
                "parameters": sig,
                "upstream_format_signals": sorted(detected),
                "annotation": ast.unparse(node.returns) if node.returns else None,
                "line": node.lineno,
                "variadic": bool(args.vararg or args.kwarg),
                "async": isinstance(node, ast.AsyncFunctionDef),
            }
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if (alias.asname or alias.name) == function_name:
                    root = next((p for p in path.parents if p.name == "akshare"), None)
                    if root and node.module.startswith("akshare.") and alias.name != "*":
                        target = root.parent.joinpath(*node.module.split("."))
                        if target.with_suffix(".py").is_file():
                            result = source_signature(target.with_suffix(".py"), alias.name)
                            if result is not None:
                                result["implementation_path"] = target.with_suffix(".py").relative_to(root.parent).as_posix()
                            return result
    return None


def official_exports(root: Path) -> dict:
    init = root / "akshare" / "__init__.py"
    source = ast.parse(init.read_text(encoding="utf-8-sig"))
    exports = {}
    for node in source.body:
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if alias.name != "*":
                    exports[alias.asname or alias.name] = (node.module, alias.name)
    return exports


def row(line: str) -> list[str]:
    return [part.rstrip().lstrip() for part in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def section_data(lines: list[str], start_line: int) -> tuple[dict, dict, dict]:
    fields: dict = {}
    sections: dict[str, list] = {n: [] for n in ("输入参数", "输出参数", "接口示例", "数据示例")}
    tables: dict[str, list] = {n: [] for n in ("输入参数", "输出参数")}
    open_fence = None
    current = None
    variant = None
    language = None
    block: list[str] = []
    for i, line in enumerate(lines):
        if delimiter := CODE_FENCE.match(line):
            if open_fence is None:
                open_fence = delimiter[1][0]
                language = delimiter[2].strip().lower()
                block = []
                continue
            if delimiter[1][0] == open_fence:
                if current in ("接口示例", "数据示例"):
                    sections[current].append((start_line + i - len(block), language, "\n".join(block), variant))
                open_fence = None
                continue
        if open_fence:
            block.append(line)
            continue
        if match := SECTION.fullmatch(line):
            current = match[1]
            variant = (match[2] or "").strip().rstrip(")）") or None
            continue
        if match := FIELD.fullmatch(line):
            fields.setdefault(match[1], match[2].strip())
            continue
        if HEADING.fullmatch(line):
            break
        if current in tables and line.strip().startswith("|"):
            cells = row(line)
            name = cells[0].strip("* ").strip(chr(96))
            if name not in NO_PARAMETER and name not in {"名称", "字段", "参数", "字段名称", "参数名称"} and not re.fullmatch(r"[: -]+", name):
                tables[current].append(
                    {"name": name, "type": cells[1] if len(cells) > 1 else None,
                     "description": " | ".join(cells[2:]) if len(cells) > 2 else None, "variant": variant}
                )
    return fields, tables, sections


def examples(blocks, function_name, params) -> list:
    result = []
    positional = [p["name"] for p in params if p.get("kind") != "keyword_only"]
    accepted = {p["name"] for p in params}
    required = {p["name"] for p in params if p.get("required") is True}
    for start, language, code, variant in blocks:
        if language not in {"python", "py", ""}:
            continue
        try:
            tree = ast.parse(code)
        except SyntaxError:
            continue
        for call in sorted((n for n in ast.walk(tree) if isinstance(n, ast.Call)), key=lambda n: (n.lineno, n.col_offset)):
            callee = call.func
            if not ((isinstance(callee, ast.Attribute) and callee.attr == function_name) or
                    (isinstance(callee, ast.Name) and callee.id == function_name)):
                continue
            if len(call.args) > len(positional):
                continue
            entries = [*zip(positional, call.args), *((kw.arg, kw.value) for kw in call.keywords)]
            decoded = [(name, *safe_literal(value)) for name, value in entries]
            keys = {name for name, _, _ in decoded}
            if len(keys) != len(decoded) or not required <= keys <= accepted or not all(ok for _, ok, _ in decoded):
                continue
            result.append({"line": start + call.lineno - 1, "variant": variant, "params": {n: v for n, _, v in decoded}})
    return result


def declarations(text: str, file_name: str) -> list:
    lines = text.splitlines()
    entry = []
    titles: list[tuple[int, str]] = []
    fence = None
    for index, line in enumerate(lines):
        if delimiter := CODE_FENCE.match(line):
            if fence is None:
                fence = delimiter[1][0]
            elif delimiter[1][0] == fence:
                fence = None
            continue
        if fence is not None:
            continue
        if heading := HEADING.fullmatch(line):
            level = len(heading[1])
            titles = [pair for pair in titles if pair[0] < level] + [(level, heading[2])]
        elif match := INTERFACE.fullmatch(line):
            entry.append((index, match[1], [name for _, name in titles]))
        elif re.match(r"^\s*\**接口\**\s*[：:]", line):
            raise ValueError(f"Unrecognized interface declaration: {file_name}:{index + 1}")
    return [
        (line + 1, name, titles, lines[line + 1:(entry[i + 1][0] if i + 1 < len(entry) else len(lines))])
        for i, (line, name, titles) in enumerate(entry)
    ]


def return_type(annotation):
    return {
        "pd.DataFrame": "table", "DataFrame": "table", "pd.Series": "series", "Series": "series",
        "dict": "object", "list": "list", "str": "scalar", "int": "scalar", "float": "scalar",
    }.get((annotation or "").split("[", 1)[0], "unknown")


# This shortlist was checked against chronology in the pinned docs and source.
HISTORICAL_BOARD = {
    "stock_board_concept_index_ths", "stock_board_industry_index_ths",
    "stock_board_concept_hist_em", "stock_board_industry_hist_em",
}
INTRADAY_BOARD = {"stock_board_concept_hist_min_em", "stock_board_industry_hist_min_em"}
HISTORICAL_FLOW = {
    "stock_hsgt_hist_em", "stock_fund_flow_individual_hist_em", "stock_fund_flow_market_em",
    "stock_fund_flow_sector_hist_em", "stock_fund_flow_concept_hist_em", "stock_margin_sse",
}
MINUTE_VARIANTS = INTRADAY_BOARD | {"stock_zh_a_hist_min_em", "stock_hk_hist_min_em"}
TIME_SERIES = {"historical_quote", "intraday_quote", "historical_board", "intraday_board",
               "historical_flow", "intraday_flow"}
DATE_FIELDS = {"date", "datetime", "trade_date", "time", "day", "ticktime", "日期", "时间", "日期时间", "成交时间", "成交日期", "信用交易日期"}
PROSPECTUS = {
    "stock_ipo_declare_em": 84,
    "stock_register_all_em": 82, "stock_register_kcb": 172, "stock_register_cyb": 262,
    "stock_register_bj": 352, "stock_register_sh": 442, "stock_register_sz": 532,
}
CNINFO_ATTACHMENTS = {"stock_zh_a_disclosure_report_cninfo", "stock_zh_a_disclosure_relation_cninfo"}
ANNOUNCEMENT_PAGES = {"stock_notice_report", "stock_individual_notice_report"}
SPECIAL_VARIANT_VALUES = {
    "stock_hk_hist_em": ("adjust", {"默认文档": [""], "前复权": ["qfq"], "后复权": ["hfq"]}),
    "stock_hk_hist_sina": ("adjust", {"历史行情数据（后复权": ["hfq"], "历史行情数据（未复权": [""],
                                     "后复权因子": ["hfq-factor"]}),
    "stock_us_hist_sina": ("adjust", {"历史数据": ["", "qfq"], "前复权因子": ["qfq-factor"]}),
    "stock_market_pe_lg": ("symbol", {"上证，深证，创业板": ["上证", "深证", "创业板"], "科创版": ["科创版"]}),
    "stock_xgsglb_em": ("symbol", {"其他（除北交所外": ["全部股票", "沪市主板", "科创板", "深市主板", "创业板"],
                                    "北交所": ["北交所"]}),
}


def semantics(name, doc_file, titles, description, responses):
    temporal_fields = list(dict.fromkeys(p["name"] for p in responses if p["name"].lower() in DATE_FIELDS))
    text = " / ".join(titles[1:]) + " " + description
    if name in HISTORICAL_BOARD:
        return "historical_board", "historical_quote", temporal_fields, "reviewed_board_index_daily_series"
    if name in INTRADAY_BOARD:
        return "intraday_board", "intraday_quote", temporal_fields, "reviewed_board_index_minute_series"
    if name in HISTORICAL_FLOW:
        return "historical_flow", "historical_flow", temporal_fields, "reviewed_dated_market_or_security_flow_series"
    if name == "stock_hsgt_fund_min_em":
        return "intraday_flow", "capital_flow", temporal_fields, "reviewed_minute_flow_series"
    if name == "stock_hsgt_sh_hk_spot_em":
        return "realtime_quote", "realtime_quote", [], "reviewed_cross_market_quote_snapshot"
    if doc_file == "stock_quote.md" and temporal_fields:
        if re.search("日内分时|分时数据|分笔数据|盘前数据", text):
            return "intraday_quote", "intraday_quote", temporal_fields, "quote_chapter_and_intraday_axis"
        if "历史行情数据" in text:
            return "historical_quote", "historical_quote", temporal_fields, "quote_chapter_and_historical_axis"
    if doc_file == "stock_quote.md" and (
        re.search("实时行情|行情报价|盘口异动|涨停板行情", text) or re.search(r"_spot_", name)
    ):
        return "realtime_quote", "realtime_quote", [], "quote_chapter_snapshot_not_a_series"
    if doc_file == "stock_board.md" and (name == "stock_sector_spot" or "实时行情" in text):
        return "realtime_board", "realtime_quote", [], "board_chapter_snapshot_not_a_series"
    if doc_file == "stock_quote.md" and re.search("财务指标|成长性比较|成长性对比|杜邦分析比较", text):
        return "financial_reference", "financial_statement", [], "financial_metrics_in_quote_chapter"
    if doc_file == "stock_quote.md" and re.search("个股信息|证券资料|公司资料|股票字典|代码与名称", text):
        return "company_reference", "company_reference", [], "reference_lookup_in_quote_chapter"
    categories = {
        "stock_finance.md": ("financial_statement", "financial_statement"),
        "stock_flow.md": ("capital_flow", "capital_flow"),
        "stock_holder.md": ("shareholder", "shareholder"),
        "stock_issue.md": ("issuance", "company_reference"),
        "stock_board.md": ("board_reference", "default"),
        "stock_quote.md": ("market_reference", "default"),
        "stock_research.md": ("research_reference", "default"),
        "stock_valuation.md": ("valuation", "default"),
        "stock_other.md": ("company_reference", "company_reference"),
    }
    category, policy = categories.get(doc_file, ("unknown", "default"))
    return category, policy, [], "stock_document_category_fallback"


def variant_selector(name, label, calls):
    if name in MINUTE_VARIANTS:
        if label.startswith("1分钟"):
            return {"period": ["1"]}, "pinned_period_branch_and_output_heading"
        if label == "其他":
            return {"period": ["5", "15", "30", "60"]}, "pinned_period_branch_and_output_heading"
    if name in SPECIAL_VARIANT_VALUES:
        key, variants = SPECIAL_VARIANT_VALUES[name]
        if label in variants:
            return {key: variants[label]}, "pinned_documented_parameter_options"

    def normalized(text):
        return re.sub(r"\s+", "", text).casefold()

    matching = {
        key: val for case in calls if normalized(case["variant"] or "") == normalized(label)
        for key, val in case["params"].items()
        if isinstance(val, str) and normalized(val) == normalized(label)
    }
    # Do not infer selectors from example symbols or dates.
    if len(matching) == 1:
        key, value = next(iter(matching.items()))
        return {key: [value]}, "pinned_variant_example_literal"
    return None, "pinned_output_heading_only"


def omitted_column(name):
    return bool(re.fullmatch(r"[.．。…]+", name.strip()))


def output_contract(name, responses, calls):
    has_omitted = any(omitted_column(field["name"]) for field in responses)
    groups = {}
    for field in responses:
        if omitted_column(field["name"]):
            continue
        groups.setdefault(field["variant"], [])
        if field["name"] not in groups[field["variant"]]:
            groups[field["variant"]].append(field["name"])
    if not groups:
        return {"mode": "dynamic", "fields": [], "variants": [], "partial": True,
                "evidence": "no_complete_pinned_output_table; inspect_returned_columns"}
    variants = []
    for label, fields in groups.items():
        label = label or "默认文档"
        selector, evidence = variant_selector(name, label, calls)
        variants.append({"label": label, "fields": fields, "selector": selector, "evidence": evidence})
    factor_values = []
    if name in {"stock_zh_a_hist_sina", "stock_zh_b_hist_sina", "stock_zh_kcb_hist_sina", "stock_hk_hist_sina"}:
        factor_values = ["qfq-factor", "hfq-factor"]
    known_factors = {value for item in variants for value in (item["selector"] or {}).get("adjust", [])
                     if isinstance(value, str) and value.endswith("-factor")}
    unknown_factors = [value for value in factor_values if value not in known_factors]
    if unknown_factors:
        if len(variants) == 1 and variants[0]["selector"] is None:
            variants[0]["selector"] = {"adjust": ["", "qfq", "hfq"]}
            variants[0]["evidence"] = "pinned_adjust_parameter_ohlc_branch"
        variants.append({"label": "未完整列出的复权因子", "fields": [], "selector": {"adjust": unknown_factors},
                         "partial": True, "evidence": "pinned_adjust_factor_branch_schema_varies"})
    if len(variants) == 1 and variants[0]["selector"] is None:
        if name == "stock_financial_report_sina" and has_omitted:
            # The lone documented sample is the balance sheet. Other reports have
            # dynamic item names, while the source constructs the report-date axis.
            return {"mode": "variant", "fields": ["报告日"], "partial": True,
                    "evidence": "pinned_report_examples_and_source_report_date",
                    "variants": [
                        {"label": "资产负债表", "selector": {"indicator": ["资产负债表"]},
                         "fields": variants[0]["fields"], "evidence": "pinned_balance_sheet_output_example"},
                        {"label": "利润表/现金流量表", "selector": {"indicator": ["利润表", "现金流量表"]},
                         "fields": ["报告日"], "evidence": "pinned_dynamic_report_items_and_source_report_date"},
                    ]}
        return {"mode": "explicit", "fields": variants[0]["fields"], "variants": [],
                "partial": has_omitted,
                "evidence": "pinned_output_named_subset" if has_omitted else "pinned_output_parameter_table"}
    common = [value for value in variants[0]["fields"] if all(value in v["fields"] for v in variants[1:])]
    return {"mode": "variant", "fields": common, "variants": variants,
            "partial": has_omitted or bool(unknown_factors) or any(v["selector"] is None for v in variants),
            "evidence": "pinned_output_parameter_tables_by_variant"}


def file_contract(name, responses, source_rel, source_line, upstream_formats):
    fields = {p["name"] for p in responses}

    def link(field, kind, evidence, line=None):
        return {"field": field, "kind": kind, "source_file": source_rel,
                "source_line": line or source_line, "evidence": evidence}

    if name in PROSPECTUS:
        return [link("招股说明书", "direct_pdf", "pinned_function_formats_eastmoney_H2_PDF_URL", PROSPECTUS[name])]
    if name == "stock_research_report_em":
        return [link("报告PDF链接", "direct_pdf", "pinned_infoCode_derived_eastmoney_H3_PDF_URL", 72)]
    if name in CNINFO_ATTACHMENTS:
        return [link("公告链接", "attachment_url", "pinned_CNINFO_formatter_expands_provider_attachment_path")]
    if name in ANNOUNCEMENT_PAGES:
        return [link("网址", "landing_page", "pinned_notice_formatter_builds_EastMoney_web_notice_URL")]
    if name == "stock_zh_kcb_report_em":
        return [link("公告代码", "identifier_only", "pinned_function_returns_art_code_without_download_URL", 82)]
    direct = [link(p["name"], "document_url_unresolved", "pinned_document_declares_document_link")
              for p in responses if DOC_FIELD.search(p["name"] + " " + (p["description"] or ""))]
    if direct:
        return list({entry["field"]: entry for entry in direct}.values())
    ordinary_links = {"新闻链接", "公司网址", "链接", "网址", "url"} & fields
    if ordinary_links:
        return [link(field, "web_url", "published_web_URL_field_not_a_verified_download") for field in sorted(ordinary_links)]
    return [link(None, "internal_file_input", f"pinned_source_reads_{kind}_not_a_returned_resource")
            for kind in upstream_formats]



def build(root: Path):
    exports = official_exports(root)
    files = []
    interfaces = []
    seen = set()
    version_source = ast.parse((root / "akshare/_version.py").read_text(encoding="utf-8-sig"))
    version = next(
        ast.literal_eval(n.value) for n in version_source.body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__version__" for t in n.targets)
    )
    for path in sorted((root / STOCK_DIR).iterdir()):
        if not path.is_file() or path.suffix.lower() != ".md":
            continue
        doc = path.read_bytes()
        declarations_in_file = declarations(doc.decode("utf-8-sig"), path.name)
        files.append({"name": path.name, "sha256": hashlib.sha256(doc).hexdigest(),
                      "interface_count": len(declarations_in_file)})
        for line, name, titles, section in declarations_in_file:
            if name in seen:
                raise ValueError(f"Duplicate interface {name} in {path.name}:{line}")
            seen.add(name)
            fields, tables, sections = section_data(section, line + 1)
            doc_params = {p["name"]: p for p in tables["输入参数"]}
            responses = tables["输出参数"]
            source_file = None
            status = None
            source_line = None
            annotation = None
            status_notes = []
            signature = None
            if name in exports:
                module, exported = exports[name]
                source_file = root.joinpath(*module.split(".")).with_suffix(".py")
                signature = source_signature(source_file, exported) if source_file.is_file() else None
            if signature is None:
                status = "source_signature_unverified" if name in exports else "not_exported"
                status_notes.append("Pinned package does not statically expose a resolvable source function.")
                params = [dict(p, required=None, default=None, default_known=False) for p in doc_params.values()]
            else:
                annotation = signature["annotation"]
                source_line = signature["line"]
                params = signature["parameters"]
                for p in params:
                    doc_parameter = doc_params.get(p["name"], {})
                    p["doc_type"] = doc_parameter.get("type")
                    p["description"] = doc_parameter.get("description")
                    if p["type"] is None:
                        p["type"] = p["doc_type"]
                if signature["variadic"] or signature["async"] or any(p["kind"] == "positional_only" for p in params):
                    status = "unsupported_signature"
                    status_notes.append("Pinned function signature requires an explicit wrapper.")
                else:
                    status = "source_verified"
                signature_names = {p["name"] for p in params}
                undocumented = sorted(signature_names - doc_params.keys())
                doc_only = sorted(doc_params.keys() - signature_names)
                if undocumented or doc_only:
                    status_notes.append(f"Signature/doc differences: source-only={undocumented}, doc-only={doc_only}.")
            calls = examples(sections["接口示例"], name, params)
            unqualified = [call for call in calls if call["variant"] is None]
            if unqualified:
                example = unqualified[0]["params"]
                example_origin = "official_literal_example"
            elif status == "source_verified" and all(p["required"] is False for p in params):
                example = {}
                example_origin = "pinned_source_defaults"
            elif calls:
                example = calls[0]["params"]
                example_origin = "official_literal_example"
            else:
                example = None
                example_origin = None
                status_notes.append("No safe and complete literal example or default invocation; requires a reviewed case.")
            if fields.get("数据来源") is None and not fields.get("目标地址"):
                status_notes.append("Official chapter does not declare a target/source URL.")
            if fields.get("描述") is None:
                status_notes.append("Official chapter has no structured description.")
            outcome = sections["数据示例"]
            # Keep a short start of the official observed example, not the full upstream response.
            sample = None
            if outcome:
                sample_line, _, sample_text, sample_variant = outcome[0]
                if "暂无数据示例" not in sample_text:
                    sample = {"line": sample_line, "variant": sample_variant, "preview": "\n".join(sample_text.strip().splitlines()[:3])[:320]}
            source_field_notes = []
            if not responses:
                if path.name == "stock_finance.md" and source_file and source_file.name == "stock_three_report_em.py":
                    source_field_notes.append("The pinned source creates the returned DataFrame from upstream data records; "
                                              "the complete column list can vary with industry and reporting period.")
                elif name == "stock_classify_sina":
                    source_field_notes.append("The source retains provider quote columns and adds the classification field 'class'.")
                elif name == "stock_us_spot_sina":
                    source_field_notes.append("The source delegates to the upstream US stock list; its output field list is not declared here.")
                elif name == "stock_institute_recommend":
                    source_field_notes.append("HTML table headers vary by recommendation category; the source normalizes stock code to a string.")
                elif name == "stock_hk_indicator_eniu":
                    source_field_notes.append("The source creates the returned DataFrame from different upstream JSON payloads for each indicator.")
                status_notes.append("Official chapter lacks a complete output field table; see pinned document and source.")
            url_match = re.search(r"https?://[^\s<>）)]+", fields.get("目标地址", ""))
            resolved = signature.get("implementation_path") if signature else None
            source_rel = resolved or (source_file.relative_to(root).as_posix() if source_file else None)
            upstream_formats = signature["upstream_format_signals"] if signature else []
            file_returns = file_contract(name, responses, source_rel, source_line, upstream_formats)
            document_fields = [link["field"] for link in file_returns if link["kind"] in
                               {"direct_pdf", "attachment_url", "document_url_unresolved"}]
            doc_url = f"{ORIGIN}/blob/{PIN}/docs/data/stock/{path.name}#L{line}"
            source_url = f"{ORIGIN}/blob/{PIN}/{source_rel}#L{source_line}" if source_rel and source_line else None
            data_category, cache_policy, temporal_fields, category_evidence = semantics(
                name, path.name, titles, fields.get("描述") or "", responses
            )
            raw_type = return_type(annotation)
            if raw_type == "scalar":
                raw_type = "unknown"
            contract = output_contract(name, responses, calls)
            interfaces.append({
                "data_category": data_category, "response_type": raw_type, "cache_policy": cache_policy,
                "normalized_type": "time_series" if data_category in TIME_SERIES and raw_type == "table" else None,
                "temporal_fields": temporal_fields, "field_contract": contract,
                "metadata_provenance": {"official_doc": doc_url, "pinned_source": source_url,
                                        "classification_basis": category_evidence,
                                        "field_contract_basis": contract["evidence"],
                                        "raw_response_basis": "pinned_source_return_annotation" if annotation else "unknown"},
                "file_returns": file_returns,
                "name": name, "category": path.stem.removeprefix("stock_"), "doc_file": path.name,
                "line": line, "sections": titles, "description": fields.get("描述") or (titles[-1] if titles else name),
                "source_url": url_match.group().rstrip("。，；") if url_match else None,
                "source": fields.get("数据来源") or None, "target_address": fields.get("目标地址"),
                "limits": fields.get("限量"), "parameters": params, "documented_parameters": list(doc_params.values()),
                "response_fields": [f for f in responses if not omitted_column(f["name"])], "return_type": return_type(annotation), "return_annotation": annotation,
                "document_fields": document_fields, "document_semantics": "explicit_document_fields" if document_fields else "not_declared",
                "upstream_format_signals": upstream_formats,
                "file_related": bool(document_fields or upstream_formats),
                "platform_tool": "get_data" if status == "source_verified" else None,
                "example_params": example, "example_origin": example_origin, "example_calls": calls,
                "data_example": sample, "callable": status == "source_verified", "implementation_status": status, "status": status,
                "live_status": "not_run" if example is not None and status == "source_verified" else "blocked_case_or_source",
                "source_file": source_rel, "source_line": source_line, "notes": status_notes, "source_field_notes": source_field_notes,
            })
    if not files or not interfaces:
        raise ValueError("No stock documentation files/interfaces found")
    return {"commit": PIN, "akshare_version": version, "files": files, "interfaces": interfaces}


def render(catalog):
    rows = catalog["interfaces"]
    files = catalog["files"]
    status = Counter(r["implementation_status"] for r in rows)
    lines = [
        "# AKShare 股票目录全量接口台账", "",
        f"- 固定官方提交：[{PIN}]({ORIGIN}/tree/{PIN}/docs/data/stock)（版本 {catalog['akshare_version']}）",
        f"- 文档文件：{len(files)}；独立接口：{len(rows)}；源码核验通过：{status['source_verified']}；"
        f"静态确认受阻：{len(rows) - status['source_verified']}。",
        "- 本表的源码核验不是上游服务验证。真实调用测试由每个接口独立记录；本台账生成器不调用任何数据接口。",
        "- 完整参数、已知默认值、是否必填、输出字段/类型、数据示例、约束、文档和源码引用见"
        " [机器可读目录](../app/providers/catalog.json)。文档未声明的字段不猜测。",
        "- 逐接口登记数据类别、来源原始类型、缓存策略、字段契约及固定文档和源码定位。"
        "只有确认有时间轴的数据才标记为 time_series；市场快照或列表不会只因含日期而成为时序。",
        "- 字段契约为 explicit、variant 或 dynamic。由明确参数选定已知变体，否则匹配任一完整已知变体。"
        "资料不足的分支保留为部分契约，不用未知字段做强断言。",
        "- 源码包含 read_excel/read_csv 等格式处理，只表示上游输入信号；并不意味着接口返回可下载的文档。",
        "- AKShare 官方文档及样例的 MIT 声明见 [AKShare 许可证](inventory-AKSHARE-LICENSE.txt)。", "",
        "## 文件清单", "",
        "| 固定文件 | 接口数 | SHA-256 |", "|---|---:|---|",
    ]
    for file in files:
        lines.append(f"| [{file['name']}]({ORIGIN}/blob/{PIN}/docs/data/stock/{file['name']}) | "
                     f"{file['interface_count']} | \x60{file['sha256']}\x60 |")
    lines.extend(["", "另核对到 `stock_a_code_to_symbol`（[官方文档](https://github.com/akfamily/akshare/blob/"
                  f"{PIN}/docs/data/stock/stock_other.md#L962)）是离线代码格式转换函数；"
                  "原文明确不属于数据接口，因此不纳入 392 个数据接口的分母。", "",
                  "## 接口清单", "",
                  "| 接口（固定文档行） | 上游源码 | 参数 | 数据类别 | 原始／标准化返回 | 缓存策略 | 字段契约／字段数 | 文档字段 | 平台映射 |",
                  "|---|---|---|---|---|---|---|---|---|"])
    for r in rows:
        doc_url = f"{ORIGIN}/blob/{PIN}/docs/data/stock/{r['doc_file']}#L{r['line']}"
        upstream = f"[源码]({ORIGIN}/blob/{PIN}/{r['source_file']}#L{r['source_line']})" if r["source_line"] else "未确认"
        params = "、".join(p["name"].replace("|", " / ") for p in r["parameters"]) or "—"
        doc_fields = "、".join(p.replace("|", " / ") for p in r["document_fields"]) or "—"
        mapping = r["platform_tool"] or r["implementation_status"]
        fields_count = len({field["name"] for field in r["response_fields"]})
        lines.append(f"| [{r['name']}]({doc_url}) | {upstream} | {params} | "
                     f"{r['data_category']} | {r['response_type']} / {r['normalized_type'] or r['response_type']} | "
                     f"{r['cache_policy']} | {r['field_contract']['mode']} / {fields_count} | {doc_fields} | "
                     f"{mapping} |")
    lines.extend(["", "## 文件输出分类（源码复核）", "",
                  "直接 PDF 和明确附件是文件线索；公告落地页、普通网页与仅有公告编码不当作可直接下载文件。",
                  "内部读取 Excel 后返回普通数据表的接口也不冒充返回文件。巨潮附件具体格式需下载后查验。", "",
                  "| 接口 | 字段 | 分类 | 固定源码依据 |", "|---|---|---|---|"])
    for item in rows:
        for file in item["file_returns"]:
            src = f"{ORIGIN}/blob/{PIN}/{file['source_file']}#L{file['source_line']}"
            lines.append(f"| {item['name']} | {file['field'] or '—'} | "
                         f"{file['kind']} | [{file['evidence']}]({src}) |")
    dynamic = [r for r in rows if not r["response_fields"]]
    if dynamic:
        lines.extend(["", "## 官方文档未完整枚举输出列的接口", ""])
        for r in dynamic:
            lines.append(f"- \x60{r['name']}\x60：{' '.join(r['source_field_notes']) or '字段以真实响应为准。'}")
    unresolved = [r for r in rows if not r["callable"] or r["example_params"] is None]
    if unresolved:
        lines.extend(["", "## 需人工或环境核验", ""])
        for r in unresolved:
            lines.append(f"- \x60{r['name']}\x60：{' '.join(r['notes'])}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help=f"AKShare source root checked out from {PIN}")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root = args.source.resolve()
    if root.name != f"akshare-{PIN}":
        raise SystemExit(f"Use the pinned official source archive root, akshare-{PIN}")
    catalog = build(root)
    endpoint = args.output / "app/providers/catalog.json"
    inventory = args.output / "docs/akshare-stock-api-inventory.md"
    for path in (endpoint, inventory):
        path.parent.mkdir(parents=True, exist_ok=True)
    endpoint.write_text(json.dumps(catalog, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    inventory.write_text(render(catalog), encoding="utf-8", newline="\n")
    print(
        json.dumps({"files": catalog["files"], "interfaces": len(catalog["interfaces"]),
                    "source_states": Counter(r["implementation_status"] for r in catalog["interfaces"]),
                    "case_states": Counter(r["example_origin"] or "none" for r in catalog["interfaces"])},
                   ensure_ascii=False, indent=2)
    )


if __name__ == "__main__":
    main()

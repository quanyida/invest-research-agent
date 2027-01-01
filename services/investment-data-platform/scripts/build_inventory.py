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



# Fixed set verified during the earlier review; an isolated date field is not evidence
# that a cross-sectional dataset is a single-symbol time series.
HISTORICAL_STOCK = {
    "stock_zh_a_hist_em", "stock_zh_a_hist_sina", "stock_zh_a_hist_tx", "stock_zh_a_cdr_hist_sina",
    "stock_zh_b_hist_sina", "stock_zh_kcb_hist_sina", "stock_zh_ah_daily_tx", "stock_us_hist_em",
    "stock_us_hist_sina", "stock_hk_hist_em", "stock_hk_hist_sina",
}
INTRADAY_STOCK = {
    "stock_zh_a_hist_min_sina", "stock_zh_a_hist_min_em", "stock_intraday_em", "stock_intraday_sina",
    "stock_zh_a_tick_tx", "stock_zh_a_hist_pre_min_em", "stock_zh_b_hist_min_sina",
    "stock_us_hist_min_em", "stock_hk_hist_min_em",
}
EXPLICIT_BOARD_QUOTE = {
    "stock_sector_spot", "stock_sector_detail", "stock_classify_sina", "stock_board_concept_name_em",
    "stock_board_concept_spot_em", "stock_board_concept_cons_em", "stock_board_industry_summary_ths",
    "stock_board_industry_info_ths", "stock_board_industry_name_em", "stock_board_industry_spot_em",
    "stock_board_industry_cons_em",
}
EXPLICIT_STOCK_QUOTE = {
    "stock_zh_a_spot_em", "stock_sh_a_spot_em", "stock_sz_a_spot_em", "stock_bj_a_spot_em",
    "stock_new_a_spot_em", "stock_cy_a_spot_em", "stock_kc_a_spot_em", "stock_zh_a_spot_sina",
    "stock_zh_a_spot_tx", "stock_individual_spot_xq", "stock_zh_b_spot_em", "stock_zh_b_spot_sina",
    "stock_zh_kcb_spot_sina", "stock_zh_ah_spot_em", "stock_zh_ah_spot_tx", "stock_us_spot_em",
    "stock_us_spot_sina", "stock_us_pink_spot_em", "stock_us_famous_spot_em", "stock_hk_spot_em",
    "stock_hk_main_board_spot_em", "stock_hk_spot_sina", "stock_hk_famous_spot_em", "stock_bid_ask_em",
    "stock_hsgt_sh_hk_spot_em",
}
DISCLOSURE_OR_SCHEDULE = CNINFO_ATTACHMENTS | ANNOUNCEMENT_PAGES | {
    "stock_zh_kcb_report_em", "stock_calendar_report_baidu", "stock_yysj_em", "stock_report_disclosure",
}
COMPANY_LOOKUPS = {
    "stock_zyjs_ths", "stock_profile_cninfo", "stock_individual_info_em", "stock_individual_basic_info_xq",
    "stock_individual_basic_info_us_xq", "stock_individual_basic_info_hk_xq", "stock_zh_ah_name_tx",
    "stock_us_name_sina", "stock_hk_security_profile_em", "stock_hk_company_profile_em",
    "stock_board_concept_name_ths", "stock_board_industry_name_ths", "stock_board_concept_info_ths",
    "stock_info_a_code_name", "stock_info_sh_name_code", "stock_info_sz_name_code", "stock_info_bj_name_code",
    "stock_info_change_name", "stock_info_sz_change_name", "stock_industry_change_cninfo",
}
STATEMENT_PATTERNS = r"资产负债表|利润表|现金流量表|三大报表|业绩报表"
FINANCIAL_METRICS = r"主营构成|商誉|财务指标|关键指标|主要指标|杜邦分析比较|成长性比[较对]|成长性对比|业绩快报|财务分析|券商业绩月报"
CASH_FLOW_CUES = r"资金流向|资金流排名|个股资金流|概念资金流|行业资金流|板块资金流|主力净流入|融资融券|两融账户"
SHAREHOLDER_CUES = r"股东|持股变动|持股集中度|高管持股|机构持股|股权质押|股票质押比例|控股股东|股本变动|股本结构|持仓|港通持股|大股东|增减持|限售.*解禁|解禁批次|一致行动人|内部交易"
DIVIDEND_CUES = r"分红|派息|股利|除权除息"
ISSUE_CUES = r"IPO|上市首日|新股发行|发行申购|新股申购|新股中签|新股过会|招股|首发申请|配股|增发|发行审核|注册制审核|上市相关"
MARKET_EVENT_CUES = (r"龙虎榜|营业部排行|大宗交易|机构席位|大单追踪|盘口异动|板块异动|涨停股池|跌停股池|"
                     r"炸板股池|强势股池|次新股池|监控交易|风险警示板|停复牌|暂停/终止上市|终止/暂停上市|两网及退市")
VALUATION_CUES = r"估值|市盈率|市净率|股息率|股债利差|巴菲特指标|破净股"
NEWS_CUES = r"新闻资讯|财经快讯|财经早餐|财经直播|财联社.{0,3}电报|股票新闻|个股新闻|快讯|财新数据通"
REFERENCE_CUES = (r"公司概况|公司简介|公司资料|证券资料|股票信息|名称与代码|代码与名称|上市公司列表|"
                  r"证券列表|股票字典|行业分类|名称代码|证券名称变更")
FINANCE_FUTURE_CUES = r"预测|预告|减值预期|业绩预期|目标价"
RANK_CUES = r"热度|人气榜|热搜|热门关键词|千股千评|控盘|历史评分|参与意愿|用户关注指数|关注排行榜|讨论排行榜|涨跌投票"


def semantics(name, titles, description, responses, file_returns):
    # Never use a doc filename or ancestor chapter. Own heading and description
    # describe the endpoint, and returned fields provide further independent checks.
    title = titles[-1] if titles else ""
    text = title + " " + description
    names = list(dict.fromkeys(f["name"] for f in responses if not omitted_column(f["name"])))
    schema = " ".join(names)
    temporal = [field for field in names if field.lower() in DATE_FIELDS]

    def classify(category, policy, rule, cue=None, field_cue=None, *, axis=False):
        matched = list(dict.fromkeys(m.group() for m in re.finditer(cue, text, re.I))) if cue else []
        fields = [f for f in names if re.search(field_cue, f, re.I)] if field_cue else []
        return category, policy, temporal if axis else [], rule, {
            "endpoint_heading": title,
            "description_terms": matched,
            "output_fields": list(dict.fromkeys(fields + (temporal if axis else [])))[:12],
            "policy_basis": "conservative_default_policy_judgment" if policy == "default"
                            else "policy_judgment_from_verified_endpoint_payload",
            "documented_timing_notes": list(dict.fromkeys(re.findall(
                r"(?:更新频率为[^；。;]{1,20}|按[日周月季年]频(?:率)?更新|按周公布|每个自然周只提供最后一个交易日的数据|"
                r"(?:延迟|延时)\s*\d+\s*(?:分钟|秒))", description
            ))),
        }

    if name in HISTORICAL_BOARD:
        return classify("historical_board", "historical_quote", "reviewed_board_index_daily_series",
                        r"板块指数|日频|指数", r"日期|开盘|收盘", axis=True)
    if name in INTRADAY_BOARD:
        return classify("intraday_board", "intraday_quote", "reviewed_board_index_minute_series",
                        r"分时|分钟|指数", r"时间|开盘|收盘", axis=True)
    if name in HISTORICAL_FLOW:
        return classify("historical_flow", "historical_flow", "reviewed_dated_market_or_security_flow_series",
                        r"历史|资金流|融资融券", r"日期|净流入|融资", axis=True)
    if name == "stock_hsgt_fund_min_em":
        return classify("intraday_flow", "capital_flow", "reviewed_minute_flow_series",
                        r"分时|资金", r"时间|资金", axis=True)
    if name in HISTORICAL_STOCK:
        return classify("historical_quote", "historical_quote", "reviewed_stock_history_series",
                        r"历史行情|日频|周线|月线", r"日期|date|开盘|收盘|close", axis=True)
    if name in INTRADAY_STOCK:
        return classify("intraday_quote", "intraday_quote", "reviewed_stock_minute_or_tick_series",
                        r"分时|分笔|盘前|日内", r"时间|day|ticktime|开盘|收盘|price", axis=True)

    if name in DISCLOSURE_OR_SCHEDULE or any(link["kind"] == "attachment_url" for link in file_returns):
        return classify("disclosure_reference", "default", "endpoint_disclosure_listing_or_calendar",
                        r"公告|披露|调研|财报发行", r"公告|披露|预约|财报")
    if name in PROSPECTUS or re.search(ISSUE_CUES, text, re.I):
        return classify("issuance", "default", "endpoint_issuance_or_listing_event",
                        ISSUE_CUES, r"发行|上市|申购|招股|配股|企业|证券")
    if name in EXPLICIT_STOCK_QUOTE:
        return classify("realtime_quote", "realtime_quote", "reviewed_single_quote_or_current_market_snapshot",
                        r"实时行情|行情报价|延迟|行情中心", r"最新价|价格|涨跌|成交|item|value|trade|price")
    if name in EXPLICIT_BOARD_QUOTE:
        return classify("realtime_board", "realtime_quote", "reviewed_current_board_or_constituent_quote_payload",
                        r"行情|实时|成[分份]股|概念板块|行业板块|今开|昨收",
                        r"最新价|平均价格|涨跌|成交|item|value|trade")
    if re.search(STATEMENT_PATTERNS, text) and not re.search(r"披露|(?:百度.*估值)|财报发行", text):
        return classify("financial_statement", "financial_statement", "endpoint_published_accounting_statement",
                        STATEMENT_PATTERNS, r"报告|资产|现金流|利润|report")
    if re.search(FINANCE_FUTURE_CUES, text):
        return classify("financial_forecast", "default", "endpoint_expectation_not_a_filed_statement",
                        FINANCE_FUTURE_CUES, r"预测|预告|目标价|预期|评级")
    if re.search(DIVIDEND_CUES, text):
        return classify("dividend_reference", "default", "endpoint_dividend_or_distribution",
                        DIVIDEND_CUES, r"股息|分红|分配|派息|除权")
    if re.search(SHAREHOLDER_CUES, text) and (
        re.search(r"持股|股东|持仓|股本|出质|变动人|变动股数|实际控制人|解禁|股份|质押|一致行动人", schema)
        or re.search(r"港通持股|股权质押|实际控制人|股本结构", text)
    ):
        return classify("shareholder", "shareholder", "endpoint_ownership_data_and_equity_fields",
                        SHAREHOLDER_CUES, r"持股|股东|持仓|股本|出质|变动人|变动股数|实际控制人|解禁|股份|质押|一致行动人")
    if re.search(CASH_FLOW_CUES, text) and re.search(
        r"资金|净流|净额|净占|买入|卖出|(?:融资|融券)(?:余额|余量|买入|卖出)|担保比例", schema
    ):
        return classify("capital_flow", "capital_flow", "endpoint_liquidity_topic_and_monetary_fields",
                        CASH_FLOW_CUES, r"资金|净流|净额|净占|买入|卖出|融资|融券")
    if name in {"stock_zh_scale_comparison_em", "stock_hk_scale_comparison_em", "stock_zh_ab_comparison_em"}:
        return classify("market_statistics", "default", "endpoint_relative_price_or_market_cap_comparison",
                        r"比价|公司规模|规模对比", r"市值|最新价|比价|排名")
    if name in {"stock_hk_ggt_components_em", "stock_margin_ratio_pa", "stock_margin_underlying_info_bse"}:
        return classify("market_reference", "default", "endpoint_eligibility_or_membership_reference",
                        r"港股通成[分份]股|标的证券名单|标的证券信息|保证金", r"代码|简称|保证金|证券")
    if re.search(VALUATION_CUES, text) and not re.search(r"股利", text):
        return classify("valuation", "default", "endpoint_valuation_metric",
                        VALUATION_CUES, r"日期|市盈|市净|股息|利差|value|[pP][eEbB]|估值")
    if re.search(FINANCIAL_METRICS, text):
        return classify("financial_reference", "default", "endpoint_financial_metrics_not_a_statement",
                        FINANCIAL_METRICS, r"报告|利润|主营|商誉|指标|每股|增长|现金|report")
    if name in COMPANY_LOOKUPS or re.search(REFERENCE_CUES, text) and re.search(
        r"股票代码|证券代码|股票名称|公司名称|行业|类别|证券简称|^item\s|symbol", schema
    ):
        return classify("company_reference", "company_reference", "endpoint_company_or_security_reference",
                        REFERENCE_CUES, r"代码|公司|名称|证券|行业|类别|item|value|symbol")
    if re.search(NEWS_CUES, text):
        return classify("news_reference", "default", "endpoint_news_or_bulletin_content",
                        NEWS_CUES, r"标题|内容|时间|链接|url|摘要")
    if name == "stock_research_report_em" or re.search(r"研报|研究报告|分析师|机构推荐|股票评级|投资评级|机构调研", text):
        return classify("research_reference", "default", "endpoint_research_or_analyst_material",
                        r"研报|研究报告|分析师|机构推荐|股票评级|投资评级|机构调研",
                        r"研报|报告|评级|机构|分析师|调入")
    if re.search(MARKET_EVENT_CUES, text):
        return classify("market_events", "default", "endpoint_market_event_or_cross_section",
                        MARKET_EVENT_CUES, r"交易|买入|成交|价格|价|涨跌|上榜|日期|时间")
    if re.search(RANK_CUES, text):
        return classify("market_attention", "default", "endpoint_attention_not_a_quote",
                        RANK_CUES, r"热度|关注|排名|机构参与度|评分|参与意愿")
    if re.search(r"ESG评级|ESG评分", text) or re.search(r"ESG评分|ESG评级", schema):
        return classify("esg_reference", "default", "endpoint_esg_ratings",
                        r"ESG评级|ESG评分", r"ESG|社会责任|环境")
    if re.search(r"交换汇率|参考汇率|结算汇率|结算汇兑", text):
        return classify("exchange_rate_reference", "default", "endpoint_settlement_or_reference_fx",
                        r"参考汇率|结算汇率|结算汇兑", r"汇率|汇兑|货币")
    if re.search(r"互动易|上证e互动|提问与回答", text):
        return classify("investor_relations", "default", "endpoint_investor_questions_and_answers",
                        r"互动易|上证e互动|提问与回答", r"问题|回答|日期|公司简称")
    if re.search(r"公司治理|公司诉讼|对外担保|重大合同|股票回购", text):
        return classify("corporate_event", "default", "endpoint_corporate_event_records",
                        r"公司治理|公司诉讼|对外担保|重大合同|股票回购", r"公告|担保|诉讼|主体|回购|签署")
    if re.search(r"技术选股|创新高和新低的股票数量|筹码分布|赚钱效应|股票账户统计|大盘拥挤度|证券类别统计|地区交易排序|股票行业成交|成交概况|股票数据总貌", text):
        return classify("market_statistics", "default", "endpoint_screen_or_aggregate_statistics",
                        r"技术选股|创新高和新低的股票数量|筹码分布|赚钱效应|股票账户统计|大盘拥挤度|证券类别统计|地区交易排序|股票行业成交|成交概况|股票数据总貌",
                        r"统计|数量|成交|价格|价|涨跌|名称|date|congestion")
    return classify("unknown", "default", "endpoint_evidence_insufficient_for_specific_category_or_cache")



def variant_selector(name, label, calls):
    ths_branch_lines = {"stock_fund_flow_individual_ths": "93-99", "stock_fund_flow_concept_ths": "212-218",
                        "stock_fund_flow_industry_ths": "343-349"}
    if name in ths_branch_lines and label == "3日、5日、10日和20日":
        return ({"symbol": ["3日排行", "5日排行", "10日排行", "20日排行"]},
                f"pinned_akshare/stock/flow/stock_fund_flow.py:{ths_branch_lines[name]}")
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
        if name == "stock_research_report_em":
            # Pinned source derives exactly three consecutive EPS/PE year
            # pairs from response.currentYear, rather than the example years
            # printed in the static docs. All stable columns remain required.
            return {"mode":"explicit","fields":variants[0]["fields"],"variants":[],"partial":False,
                    "evidence":"pinned_currentYear_forecast_columns_and_doc_stable_fields",
                    "year_window":{"length":3,"suffixes":["盈利预测-收益","盈利预测-市盈率"],"basis":"upstream_currentYear"}}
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
            data_category, cache_policy, temporal_fields, category_evidence, match_evidence = semantics(
                name, titles, fields.get("描述") or "", responses, file_returns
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
                                        "classification_evidence": match_evidence,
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
        "- 分类仅使用接口自己的小节标题、描述、字段或已复核的源码行为，不使用目录文件名和上级章节推断。"
        "每条记录附具体证据；信息不足按 unknown/default。TTL 是按核实的接口用途选择的保守策略，不是上游实测更新频率；明确披露的频率或延迟单独记录。",

        "- 字段契约为 explicit、variant 或 dynamic。变体必须由有效调用参数唯一选定，且选中变体须有明确的字段契约。"
        "多个候选、无匹配、缺少选定所需参数或选中变体未声明字段契约，均标记为 `unresolved_variant`，不计入字段契约通过率。"
        "已声明的公共字段可独立校验；公共字段通过不代表变体契约通过。不得根据实际响应字段反推请求变体。",
        "- 个股研报的六个盈利预测列由源码按上游 currentYear 生成连续三年收益/市盈率配对；静态文档年份仅作示例。公共字段、完整连续年份配对均严格校验。",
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
        mapping = "内部原始适配器" if r["platform_tool"]=="get_data" else (r["platform_tool"] or r["implementation_status"])
        fields_count = len({field["name"] for field in r["response_fields"]})
        lines.append(f"| [{r['name']}]({doc_url}) | {upstream} | {params} | "
                     f"{r['data_category']} | {r['response_type']} / {r['normalized_type'] or r['response_type']} | "
                     f"{r['cache_policy']} | {r['field_contract']['mode']} / {fields_count} | {doc_fields} | "
                     f"{mapping} |")
    unknown = [r["name"] for r in rows if r["data_category"] == "unknown"]
    lines.extend(["", "## 分类复核", "",
                  f"- 信息不足、保留 unknown/default：{len(unknown)} 个。",
                  "- 每个接口在机器可读目录独立保留命中的文档词、字段、来源位置及缓存策略依据。",
                  "- 以下接口未强行分类：" + ("、".join(unknown) if unknown else "无"), ""])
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

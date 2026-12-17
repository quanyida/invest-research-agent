"""Narrow checks for single-year iFinD income-statement lookups."""
import json
import re
from decimal import Decimal


def annual_year(question: str, previous: str = "") -> str:
    scope = previous if "同一财年" in question else question
    years = set(re.findall(r"(?:19|20)\d{2}", scope))
    if len(years) != 1 or not re.search(r"FY\s*\d{4}|\d{4}年?财年", scope, re.I):
        return ""
    if re.search(r"季|半年|中报|单月|Q[1-4]|仅凭|同比|环比|截止日|\d月|\d{4}[-/]\d|截至", question, re.I):
        return ""
    return years.pop()


def million_usd(question: str, previous: str) -> bool:
    return "百万美元" in question or (
        "同一财年" in question and "百万美元" in previous and not re.search(r"元|币|每股|USD", question, re.I)
    )


def fiscal_quarter(question: str) -> tuple[str, int] | None:
    year = re.search(r"FY\s*(\d{4})|(\d{4})年?财年", question, re.I)
    quarters = re.findall(r"第([一二三四1-4])财季|Q([1-4])", question, re.I)
    if not year or len(quarters) != 1 or "单季" not in question or "累计" in question:
        return None
    label = "".join(quarters[0])
    number = int(label) if label.isdigit() else "一二三四".index(label) + 1
    return year[1] or year[2], number


def statement_scope_query(question: str) -> str:
    """A table-sufficiency question still needs evidence of the available fields."""
    if "仅凭" not in question:
        return ""
    match = re.match(r"^(?:按|根据)?([\w. ]{1,32}?)\s*FY\s*(\d{4})\s*(?:合并)?利润表", question, re.I)
    if not match or re.search("和|与|及", match[1]):
        return ""
    return f"{match[1]} {match[2]}年年报合并利润表 营业收入 营业成本 净利润"


def quarter_series_query(question: str) -> str:
    quarter = fiscal_quarter(question)
    match = re.match(r"^(?:按|根据)?([\w. ]{1,32}?)\s*FY\s*\d{4}", question, re.I)
    metrics = re.findall("净销售额|营业收入|净利润|营业利润|研发费用", question)
    if not quarter or not match or len(metrics) != 1 or re.search("和|与|及", match[1]):
        return ""
    metric = "营业收入" if metrics[0] == "净销售额" else metrics[0]
    return f"{match[1]} {quarter[0]}年各季度单季度{metric} 报表币种"


def annual_query(query: str, year: str) -> str:
    if not year or not re.search(r"收入|营收|利润|毛利|研发费用|收益|EPS", query, re.I):
        return query
    if re.search(r"季|半年|中报|单月|同比|环比|Q[1-4]", query, re.I):
        return query
    if set(re.findall(r"(?:19|20)\d{2}", query)) - {year}:
        return query
    query = re.sub(r"(?:截至|截止到?)?\s*\d{4}(?:年|[-/])\d{1,2}(?:月(?:\d{1,2}日)?|[-/]\d{1,2})", "", query)
    if "稀释每股收益" in query:
        query = re.sub(r"\s*(?:diluted\s*)?EPS(?:\s*diluted)?", "", query, flags=re.I)
    return f"{query}，按{year}年年报全年累计口径"


def _table(evidence: dict) -> list[dict]:
    if "ifind-global-stock" not in evidence.get("source_tool", ""):
        return []
    try:
        table = json.loads(evidence.get("raw_text") or "{}")["data"]["answer"]
    except (ValueError, TypeError, KeyError):
        return []
    if not isinstance(table, str) or len(table.strip().splitlines()) < 3:
        return []
    lines = table.strip().splitlines()
    # iFinD may repeat the same table header between batches of rows.
    rows = []
    header = lines[0].strip().strip("|").split("|")
    for part in re.split(r"\n\s*\n", table.strip()):
        block = part.splitlines()
        if block[:2] != lines[:2]:
            return []
        rows.extend(line.strip().strip("|").split("|") for line in block[2:])
    if len(set(header)) != len(header) or any(len(row) != len(header) for row in rows):
        return []
    return [dict(zip(header, row)) for row in rows]


def statement_fields(evidences: list[dict]) -> list[dict]:
    """For sufficiency reviews expose only the schema, preserving the original audit."""
    result = []
    for evidence in evidences:
        rows = _table(evidence)
        if rows:
            fields = " | ".join(rows[0])
            result.append(dict(evidence, raw_text=f"本次查询所见表头（仅供判断字段覆盖）：{fields}"))
        else:
            result.append(evidence)
    return result


def cite_statement_fields(answer: str, evidences: list[dict]) -> str:
    """Cite the observed column names only, never attach evidence to model claims."""
    if len(evidences) != 1 or re.search(r"\[E|\d\s*(?:元|亿|万|%|美元)", answer):
        return answer
    rows = _table(evidences[0])
    if not rows or not re.search(r"不能|无法|不足|缺少", answer):
        return answer
    columns = [field for field in ("营业收入", "营业成本", "净利润")
               if any(key.startswith(field + "（单位") for key in rows[0])]
    if not columns:
        return answer
    return f"本次查询返回的字段包括{'、'.join(columns)}[{evidences[0]['id']}]。\n\n{answer}"


def fiscal_answer(question: str, previous: str, evidences: list[dict]) -> str:
    """Only replace a simple lookup when the original table is unambiguous."""
    if not evidences:
        return ""
    if "财年截止日" in question and len(evidences) == 1:
        rows = _table(evidences[0])
        if len(rows) != 1 or set(rows[0]) != {"证券代码", "证券简称", "会计年结日"}:
            return ""
        fields = rows[0]
        if not re.fullmatch(r"\d{4}", fields["会计年结日"]):
            return ""
        cite = f"[{evidences[0]['id']}]"
        return (
            f"未取到该财年的实际截止日。证券资料仅列出常规会计年结日代码 {fields['会计年结日']}{cite}，"
            "没有提供该年度的完整日期。采用按周结算的公司，实际结账日可能随年度变化，"
            "不能直接拼接年份与月日。需以该年年报披露的会计期间为准。"
        )
    quarter = fiscal_quarter(question)
    year = quarter[0] if quarter else annual_year(question, previous)
    if not year:
        return ""
    metrics = re.findall(r"营收|营业收入|净销售额|净利润|营业利润|毛利润?|研发费用|稀释每股收益", question)
    if len(metrics) != 1 or re.search(r"分析|增长|率|原因|趋势|预测|归母|扣非|占比|调整|分部|业务|成本|影响", question):
        return ""
    compare = "绝对差" in question
    if not compare and re.search(r"比较|对比|差|分别|和|与|及|、", question):
        return ""
    metric = metrics[0]
    eps = metric == "稀释每股收益"
    if eps and "美元/股" not in question:
        return ""
    if not eps and ("每股" in question or not million_usd(question, previous)):
        return ""
    unit = "美元/股" if eps else "百万美元"
    name = {"营收": "营业收入", "净销售额": "营业收入", "毛利润": "毛利"}.get(metric, metric)
    suffix = "（单位：元）" if eps else "（单位：亿元）"
    columns = (name + suffix, name + "(OAS)" + suffix)
    if eps:
        columns += ("每股收益EPS-稀释（单位：元）",)
    period, label = "年报全年累计", year + "1231"
    if quarter:
        period = f"第{quarter[1]}财季单季"
        label = year + ("0331", "0630", "0930", "1231")[quarter[1] - 1]
        if metric == "净销售额":
            columns += ("总营业收入" + suffix, "销售收入" + suffix)
        columns = tuple("单季度-" + key for key in columns)
    scope = previous if "同一财年" in question else question
    matches = {}
    relevant = set()
    for evidence in evidences:
        query = evidence.get("query_text") or ""
        if quarter and (year not in query or not re.search(r"季|Q[1-4]", query, re.I)):
            continue
        if not quarter and f"{year}年年报全年累计" not in query:
            continue
        for fields in _table(evidence):
            company = fields.get("证券简称", "")
            if not company or company not in scope:
                continue
            if not any(key in fields for key in columns):
                continue
            relevant.add(evidence["id"])
            if fields.get("日期") != label:
                continue
            currencies = {v for k, v in fields.items() if k.startswith(("记账本位币", "报表币种"))}
            if not currencies or not currencies <= {"美元", "USD"}:
                continue
            for key in columns:
                value = fields.get(key, "")
                if re.fullmatch(r"-?\d{1,16}(?:\.\d{1,8})?", value):
                    matches[(company, Decimal(value))] = evidence["id"]
    expected = 2 if compare else 1
    if len(matches) != expected or len({company for company, _ in matches}) != expected:
        if not relevant or any("ifind-global-stock" not in e.get("source_tool", "") for e in evidences):
            return ""
        refs = "".join(f"[{eid}]" for eid in sorted(relevant))
        return (
            f"未取到可以确认的{period}{metric}数据。查询返回了相关字段{refs}，"
            "但无法唯一核对所需年度、美元币种和有效数值。不能把期中累计数当作全年数或直接改写币种，"
            "仍须核对年报利润表中的报告期间与原始单位。"
        )
    scale = 1 if eps else 100
    ordered = sorted(matches, key=lambda pair: pair[1], reverse=True)
    lines = [f"按{year}年{period}条件查询，iFinD 返回的{metric}如下。"]
    for company, value in ordered:
        cite = f"[{matches[company, value]}]"
        original = "" if eps else f"（原表{value}亿美元{cite}）"
        amount = format((value * scale).normalize(), "f")
        lines.append(f"{company} **{amount}{unit}**{cite}{original}。")
    refs = "".join(f"[{eid}]" for eid in sorted(set(matches.values())))
    if compare:
        delta = (ordered[0][1] - ordered[1][1]) * scale
        winner = ordered[0][0] + "更高" if delta else "两者相同"
        lines.append(f"{winner}，两项相减的绝对差为 **{delta.normalize():f}{unit}**{refs}。各公司财年不一定覆盖同一自然年度。")
    lines.append(f"取自日期标签 {label}{refs} 对应行，标签不能确认实际财年截止日。尚未独立核对公司年报原文。")
    return "\n\n".join(lines)

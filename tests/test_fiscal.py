import json

import pytest

from agent_service.agents.fiscal import (
    annual_query, annual_year, cite_statement_fields, fiscal_answer, quarter_series_query,
    statement_fields, statement_scope_query,
)


def evidence(table):
    return [{
        "source_tool": "mcp__ifind-global-stock__global_stock_financial",
        "query_text": "示例公司，按2023年年报全年累计口径",
        "id": "E2-3",
        "raw_text": json.dumps({"data": {"answer": table}}, ensure_ascii=False),
    }]


TABLE = """|证券代码|证券简称|日期|研发费用(OAS)（单位：亿元）|报表币种(OAS)|
|---|---|---|---|---|
|EX.O|示例|20231231|12.345|USD|"""
PREVIOUS = "示例公司FY2023的收入是多少？后续使用百万美元"
QUESTION = "同一财年的研发费用呢？"


def test_followup_scope_and_auditable_conversion():
    year = annual_year(QUESTION, PREVIOUS)
    assert year == "2023"
    assert annual_query("示例研发费用", year).endswith("按2023年年报全年累计口径")
    answer = fiscal_answer(QUESTION, PREVIOUS, evidence(TABLE))
    assert "1234.5百万美元**[E2-3]" in answer and "12.345亿美元[E2-3]" in answer
    assert "12月31日" not in answer


@pytest.mark.parametrize("query", ["2023财年第三季度营收", "FY2023上半年毛利", "2022财年和2023财年营收", "研发费用"])
def test_no_annual_assumption(query):
    assert not annual_year(query, PREVIOUS)


@pytest.mark.parametrize("table", [
    TABLE.replace("USD", "CNY"), TABLE.replace("20231231", "20230630"),
    TABLE.replace("亿元", "万元"), TABLE.replace("12.345", "--"),
    TABLE + "\n|EX.O|示例|20231231|3|USD|",
])
def test_ambiguous_tables_do_not_produce_conversion(table):
    answer = fiscal_answer(QUESTION, PREVIOUS, evidence(table))
    assert not answer or ("未取到" in answer and "百万美元" not in answer)


def test_no_override_or_cross_metric():
    assert not fiscal_answer("同一财年的研发费用用人民币", PREVIOUS, evidence(TABLE))
    assert not fiscal_answer("同一财年的营业利润", PREVIOUS, evidence(TABLE))
    assert not fiscal_answer("同一财年研发费用率", PREVIOUS, evidence(TABLE))


def test_recurring_year_end_is_not_an_actual_close():
    data = evidence("|证券代码|证券简称|会计年结日|\n|---|---|---|\n|EX.O|示例|0331|")
    answer = fiscal_answer("示例公司2023财年截止日？", "", data)
    assert "未取到" in answer and "0331[E2-3]" in answer and "2023年3月31日" not in answer


def test_only_annual_tool_queries_are_adjusted():
    assert annual_query("示例2023年6月30日研发费用", "2023") == "示例研发费用，按2023年年报全年累计口径"
    for query in ("示例2022年营收", "示例第三季度营收", "示例股价"):
        assert annual_query(query, "2023") == query
    assert not annual_year("FY2023截至6月的营收")


def test_mixed_dates_and_issuer_check():
    multi = TABLE + "\n|EX.O|示例|20230930|3|USD|"
    assert "1234.5百万美元" in fiscal_answer(QUESTION, PREVIOUS, evidence(multi))
    assert not fiscal_answer(QUESTION, PREVIOUS, evidence(TABLE.replace("示例", "别家")))
    assert "未取到" in fiscal_answer(QUESTION, PREVIOUS, evidence(TABLE.replace("USD", "EUR")))
    assert "未取到" in fiscal_answer(QUESTION, PREVIOUS, evidence(TABLE.replace("1231", "0630")))


def test_comparison_uses_two_distinct_sources_and_exact_decimal_difference():
    question = "示例和乙方FY2023研发费用绝对差，单位百万美元"
    other = evidence(TABLE.replace("示例", "乙方").replace("12.345", "11.111"))
    other[0]["id"] = "E2-4"
    answer = fiscal_answer(question, "", other + evidence(TABLE))
    assert "示例更高" in answer and "123.4百万美元**[E2-3][E2-4]" in answer
    assert "未取到" in fiscal_answer(question, "", evidence(TABLE))
    assert "未取到" in fiscal_answer(question, "", evidence(TABLE) + evidence(TABLE.replace("12.345", "2")))


def test_eps_is_not_scaled_as_an_amount():
    table = TABLE.replace("研发费用(OAS)（单位：亿元）", "稀释每股收益（单位：元）")
    answer = fiscal_answer("示例FY2023稀释每股收益，单位美元/股", "", evidence(table))
    assert "12.345美元/股" in answer and "百万美元" not in answer
    query = annual_query("示例 稀释每股收益 EPS diluted", "2023")
    assert query == "示例 稀释每股收益，按2023年年报全年累计口径"
    empty = table.replace("稀释每股收益", "每股收益EPS-稀释").replace("12.345", "\t")
    assert "未取到" in fiscal_answer("示例FY2023稀释每股收益，单位美元/股", "", evidence(empty))


def test_repeated_headers_deduplicate_only_matching_values():
    duplicate = TABLE + "\n\n" + TABLE
    assert "1234.5百万美元" in fiscal_answer(QUESTION, PREVIOUS, evidence(duplicate))
    inconsistent = TABLE + "\n\n" + TABLE.replace("12.345", "3")
    assert "未取到" in fiscal_answer(QUESTION, PREVIOUS, evidence(inconsistent))


def test_quarter_requires_single_quarter_column_and_matching_label():
    question = "示例FY2023第二财季单季净利润，百万美元"
    data = evidence(TABLE.replace("研发费用(OAS)", "单季度-净利润").replace("1231", "0630"))
    data[0]["query_text"] = "示例 FY2023 各季度单季度净利润"
    assert "1234.5百万美元" in fiscal_answer(question, "", data)
    data[0]["raw_text"] = data[0]["raw_text"].replace("单季度-", "")
    assert not fiscal_answer(question, "", data)


def test_missing_period_can_only_be_filled_by_matching_quarter_in_new_series():
    question = "按示例FY2023合并利润表，第二财季单季净利润，百万美元"
    query = quarter_series_query(question)
    assert query == "示例 2023年各季度单季度净利润 报表币种"
    first = evidence(TABLE.replace("研发费用(OAS)", "单季度-净利润"))
    first[0]["query_text"] = "示例 FY2023 第二财季单季净利润"
    assert "未取到" in fiscal_answer(question, "", first)
    series = evidence(TABLE.replace("研发费用(OAS)", "单季度-净利润") + "\n|EX.O|示例|20230630|2|USD|")
    series[0].update(id="E2-4", query_text=query)
    assert "200百万美元**[E2-4]" in fiscal_answer(question, "", first + series)


def test_statement_query_uses_only_company_and_year():
    query = statement_scope_query("按示例FY2022合并利润表，仅凭这张表能看出某门店销售额吗？")
    assert "示例 2022年年报" in query and "某门店" not in query
    assert not statement_scope_query("按示例FY2022合并利润表，收入是多少？")
    assert not statement_scope_query("仅凭这张表能否确定收入？")
    assert not statement_scope_query("按甲和乙FY2022合并利润表，仅凭利润表能否判断？")


def test_field_citation_is_separate_and_never_repairs_a_spurious_number_or_ref():
    data = evidence(TABLE.replace("研发费用(OAS)", "营业收入"))
    text = "无法从合并数据确定单个产品的毛利。"
    assert cite_statement_fields(text, data) == "本次查询返回的字段包括营业收入[E2-3]。\n\n" + text
    for invalid in ["无法确认，但约为10亿美元", "不能确定[E9-1]", "可以确认"]:
        assert cite_statement_fields(invalid, data) == invalid
    assert cite_statement_fields(text, evidence(TABLE)) == text
    assert cite_statement_fields(text, data + data) == text


def test_statement_scope_review_keeps_headers_and_preserves_original_audit():
    data = evidence(TABLE)
    visible = statement_fields(data)[0]
    assert "研发费用" in visible["raw_text"] and "12.345" not in visible["raw_text"]
    assert visible["id"] == data[0]["id"]
    assert "12.345" in data[0]["raw_text"]

from copy import deepcopy
import pytest
from app.business.numeric_schema import numeric_schema


def envelope():
    return {"meta":{"interface":"stock_lrb_em","parameters":{"date":"20240930"}},
            "data":{"type":"table","columns":["股票代码","股票简称","净利润","净利润同比","营业总收入"],
                    "rows":[{"股票代码":"600519","股票简称":"贵州茅台","净利润":20,"净利润同比":50,"营业总收入":100}]},
            "quality":{"status":"valid","warnings":[]}}


def test_documented_unit_metric_and_cumulative_period():
    schema=numeric_schema(envelope())
    assert schema["period"]=="2024-09-30" and schema["scope"]["basis"]=="reported_to_date"
    assert schema["fields"]["净利润"]=={"metric":"归母净利润","unit":"元","kind":"source_value"}
    assert schema["fields"]["营业总收入"]["metric"]=="营业总收入"
    assert "净利润同比" not in schema["fields"]


@pytest.mark.parametrize("mutation",["unknown_scope","missing_subject","quality_warning","unresolved_variant","missing_date","invalid_end"])
def test_missing_provider_contract_does_not_certify(mutation):
    e=envelope()
    if mutation=="unknown_scope":e["meta"]["interface"]="stock_profit_sheet_by_report_em"
    elif mutation=="missing_subject":e["data"]["rows"][0].pop("股票简称")
    elif mutation=="quality_warning":e["quality"]["warnings"]=["partial"]
    elif mutation=="unresolved_variant":e["quality"]["contract"]={"field_status":"unresolved_variant"}
    elif mutation=="missing_date":e["meta"]["parameters"]={}
    else:e["meta"]["parameters"]["date"]="20240929"
    assert numeric_schema(e) is None


def annual_envelope():
    row = {"SECURITY_CODE":"000858", "SECUCODE":"000858.SZ",
           "SECURITY_NAME_ABBR":"示例股份", "REPORT_DATE":"2024-12-31 00:00:00",
           "REPORT_TYPE":"年报", "REPORT_DATE_NAME":"2024年报", "CURRENCY":"CNY",
           "PARENT_NETPROFIT":30, "NETPROFIT":32, "OPERATE_INCOME":100,
           "PARENT_NETPROFIT_YOY":50, "BASIC_EPS":1.5}
    return {"meta":{"interface":"stock_profit_sheet_by_yearly_em","parameters":{"symbol":"SZ000858"}},
            "data":{"type":"table","columns":list(row),"rows":[row]},
            "quality":{"status":"valid","warnings":[],"contract":{"field_status":"dynamic"}}}


def test_yearly_history_explicit_provider_columns():
    e = annual_envelope()
    e["data"]["rows"].append({**e["data"]["rows"][0], "REPORT_DATE":"2023-12-31",
                             "REPORT_DATE_NAME":"2023年报", "PARENT_NETPROFIT":20})
    s = numeric_schema(e)
    assert s["period_field"] == "REPORT_DATE" and s["scope"]["basis"] == "annual"
    assert s["entity_id_field"] == "SECURITY_CODE"
    assert s["fields"]["PARENT_NETPROFIT"] == {"metric":"归母净利润","unit":"元","kind":"source_value"}
    assert s["fields"]["NETPROFIT"]["metric"] == "净利润"
    assert s["fields"]["OPERATE_INCOME"]["metric"] == "营业收入"
    assert not {"PARENT_NETPROFIT_YOY","BASIC_EPS"} & s["fields"].keys()


@pytest.mark.parametrize(("key","value"), [
    ("SECURITY_CODE","600519"),("SECUCODE","000858.SH"),("SECURITY_NAME_ABBR",""),
    ("CURRENCY","USD"),("CURRENCY",None),("REPORT_TYPE","三季报"),
    ("REPORT_DATE","2024-09-30 00:00:00"),("REPORT_DATE","2024-12-31 12:30:00"),
    ("REPORT_DATE_NAME","2023年报"),
])
def test_yearly_history_invalid_row_labels_fail_closed(key,value):
    e = annual_envelope()
    e["data"]["rows"][0][key] = value
    assert numeric_schema(e) is None


def test_income_history_contract_does_not_upgrade_unverified_other_endpoints():
    e=annual_envelope()
    e["meta"]["interface"]="stock_balance_sheet_by_report_em"
    assert numeric_schema(e) is None


@pytest.mark.parametrize(("interface","basis","labels"),[
    ("stock_profit_sheet_by_report_em","reported_to_date",["一季报","中报","三季报","年报"]),
    ("stock_profit_sheet_by_quarterly_em","single_quarter",["一季度","二季度","三季度","四季度"]),
])
def test_income_history_all_quarter_ends_and_explicit_columns(interface,basis,labels):
    e=annual_envelope()
    e["meta"]["interface"]=interface
    original=e["data"]["rows"][0]
    e["data"]["rows"]=[
        {**original,"REPORT_DATE":f"2024-{end} 00:00:00",
         "REPORT_TYPE":label,"REPORT_DATE_NAME":"2024"+label}
        for end,label in zip(("03-31","06-30","09-30","12-31"),labels)
    ]
    schema=numeric_schema(e)
    assert schema["scope"]["basis"]==basis
    assert schema["period_field"]=="REPORT_DATE"
    assert schema["fields"]["PARENT_NETPROFIT"]["unit"]=="元"
    assert schema["fields"]["NETPROFIT"]["metric"]=="净利润"
    assert not {"PARENT_NETPROFIT_YOY","BASIC_EPS"} & schema["fields"].keys()


@pytest.mark.parametrize(("interface","label","bad_label"),[
    ("stock_profit_sheet_by_report_em","一季报","一季度"),
    ("stock_profit_sheet_by_quarterly_em","一季度","一季报"),
])
@pytest.mark.parametrize("mutation",["subject","exchange","currency","name","report_type","date_name","day","time","warning"])
def test_income_history_incompatible_labels_fail_closed(interface,label,bad_label,mutation):
    e=annual_envelope()
    e["meta"]["interface"]=interface
    row=e["data"]["rows"][0]
    row.update(REPORT_DATE="2025-03-31 00:00:00",REPORT_TYPE=label,REPORT_DATE_NAME="2025"+label)
    assert numeric_schema(e)
    if mutation=="subject":row["SECURITY_CODE"]="600519"
    elif mutation=="exchange":row["SECUCODE"]="000858.SH"
    elif mutation=="currency":row["CURRENCY"]="USD"
    elif mutation=="name":row["SECURITY_NAME_ABBR"]=""
    elif mutation=="report_type":row["REPORT_TYPE"]=bad_label
    elif mutation=="date_name":row["REPORT_DATE_NAME"]="2024"+label
    elif mutation=="day":row["REPORT_DATE"]="2025-03-30"
    elif mutation=="time":row["REPORT_DATE"]="2025-03-31 12:00:00"
    else:e["quality"]["warnings"]=["partial"]
    assert numeric_schema(e) is None


def test_reported_history_annual_only_projection_retains_reported_basis():
    e=annual_envelope()
    e["meta"]["interface"]="stock_profit_sheet_by_report_em"
    assert numeric_schema(e)["scope"]["basis"]=="reported_to_date"

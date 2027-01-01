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

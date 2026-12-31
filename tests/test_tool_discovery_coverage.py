import json
from pathlib import Path
import pytest

from agent_service.tools.akshare.coverage import recall_by_need, requirements
from agent_service.tools.akshare.official import official_registry
from agent_service.tools.akshare.selector import metadata, rank
from agent_eval.dynamic_tools.tool_discovery_eval import cases, generate_cases, returned_fact, assess, metrics


def test_requirements_are_not_answer_format_and_handle_enumeration():
    assert len(requirements("分析某公司营收、现金流、估值和股东结构")) >= 4
    rows=requirements("查询资产负债表。回答只报告所查值，单位元，并附引用。查询机构调研统计。")
    assert rows==["查询资产负债表","查询机构调研统计"]


def test_independent_case_contract_matches_original_gold():
    assert cases()==generate_cases() and len(cases())==30


def test_all_30_real_official_catalog_recall_without_using_gold():
    ak=pytest.importorskip("akshare")
    allowed,_=official_registry()
    total=0
    recalled=0
    for case in cases():
        names,groups,_,_=recall_by_need(case["question"],allowed,ak.search,20)
        assert len(names)<=20 and len(names)==len(set(names)) and set(names)<=allowed.keys()
        total+=len(case["needs"])
        recalled+=sum(n["correct_interface"] in names for n in case["needs"])
        if case["id"] in {"S18","S19"}:
            assert len(groups)>=3 and all(n["correct_interface"] in names for n in case["needs"])
    assert total==60 and recalled>=57


def test_coverage_reserves_separate_scored_dimension_and_threshold():
    rows=metadata()[:6]
    names=[r["name"] for r in rows]
    scores=[[n,*([s]*4)] for n,s in zip(names,[95,92,89,80,75,60])]
    chosen,_,excluded=rank(scores,rows,set(names),3,70,"",need_groups=[[names[0],names[1]], [names[3]], [names[4],names[5]]])
    assert set(chosen)=={names[0],names[3],names[4]}
    assert excluded[names[5]]=="below_minimum"


def test_runtime_exact_active_no_repeat():
    ak=pytest.importorskip("akshare")
    allowed,_=official_registry()
    name="stock_zh_a_hist_em"
    names,_,active,lookup_count=recall_by_need(name,allowed,ak.search,4,active=[name],extension=True)
    assert not names and active==[name] and lookup_count==0


def test_returned_fact_requires_original_field_label_value_and_source():
    want={"name":"stock_x","field":"利润","value":12.5,"labels":{"股票代码":"600519"}}
    ev={"source_interface":"stock_x","source_raw_json":json.dumps({"data":{"rows":[{"股票代码":"600519","利润":12.5}]}})}
    assert returned_fact(ev,want)=={"股票代码":"600519","利润":12.5}
    assert returned_fact(ev,{**want,"field":"营收"}) is None
    assert returned_fact(ev,{**want,"name":"stock_y"}) is None
    assert returned_fact(ev,{**want,"value":12.6}) is None
    assert returned_fact(ev,{**want,"labels":{"股票代码":"000001"}}) is None
    assert returned_fact({"source_interface":"stock_x","raw_excerpt":"12.5"},want) is None


def test_discovery_eval_keeps_failed_runs_in_denominators():
    case=cases()[0]
    run={"id":case["id"],"status":"benchmark_error","rounds":[]}
    row=assess(run,case)
    report=metrics([row])
    assert report["needs"]==1 and report["top20_recall"]==[0,1]
    assert report["data_satisfaction"]==[0,1] and report["runtime_registered_all_gaps"]==[0,1]

def test_wrong_active_first_hit_does_not_hide_correct_second():
    from types import SimpleNamespace
    import pandas as pd
    wrong="stock_sy_yq_em"; right="stock_sy_jz_em"
    allowed,_=official_registry()
    def lookup(*a,**kw):
        return pd.DataFrame({"接口名":[wrong,right],"匹配分":[100,90]})
    query="个股商誉减值明细 商誉减值"
    names,_,active,_=recall_by_need(query,allowed,lookup,1,active=[wrong],extension=True)
    assert names==[right] and not active
    # Both explicit failure and actual recorded failure must permit recovery.
    for q,records in [(query+" 原接口失败",()),(query,(SimpleNamespace(tool=right,status="error",evidence=None),)),
                       (query,(SimpleNamespace(tool=right,status="ok",evidence={"source_raw_json":{"data":{"columns":["股票代码"],"rows":[{"股票代码":"600519"}]}}}),))]:
        names,_,_,_=recall_by_need(q,allowed,lookup,1,active=[right],extension=True,records=records)
        assert names==[wrong]
    # Genuine known-compatible schema avoids redundant expansion.
    names,_,active,_=recall_by_need(query,allowed,lookup,1,active=[right],extension=True)
    assert not names and active==[right]


def test_requirement_count_and_explicit_batch_limit():
    from agent_service.tools.akshare.coverage import REQUIREMENT_BATCH_LIMIT
    import pandas as pd
    question="。".join("第"+str(i)+"项资产负债表" for i in range(12))
    assert len(requirements(question))==12
    allowed,_=official_registry()
    diagnostics={}
    names,_,_,calls=recall_by_need(question,allowed,lambda *a,**k:pd.DataFrame({"接口名":["stock_zcfz_em"],"匹配分":[20]}),20,diagnostics=diagnostics)
    assert names==["stock_zcfz_em"] and calls<=2*REQUIREMENT_BATCH_LIMIT
    assert diagnostics=={"requirement_count":12,"processed_requirement_count":8,"deferred_requirement_count":4,"requirements_truncated":True}

def test_parameter_mismatch_and_failed_exact_name_discovery():
    import pandas as pd
    from types import SimpleNamespace
    day="stock_zh_a_hist_em"; minute="stock_zh_a_hist_min_em"
    allowed,_=official_registry()
    def lookup(q,**kw):
        return pd.DataFrame({"接口名":[day,minute],"匹配分":[100,90]})
    names,_,_,_=recall_by_need(day+" period=5 分钟收盘",allowed,lookup,1,active=[day],extension=True)
    assert names==[minute]
    names,_,_,_=recall_by_need(day,allowed,lookup,1,active=[day],extension=True,
                                 records=[SimpleNamespace(tool=day,status="error",evidence=None)])
    assert names==[minute]

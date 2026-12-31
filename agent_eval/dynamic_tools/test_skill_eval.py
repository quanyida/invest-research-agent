from collections import Counter
from jsonschema import Draft202012Validator
from agent_eval.dynamic_tools.skill_eval import generate_cases,load,CASE_PATH,SOURCE_PATH,summarize_rows
from agent_service.tools.akshare.catalog import GROUP_SKILLS,load_definitions


def test_fixed_twenty_case_matrix_and_legacy_gold_preserved():
    cases=load(CASE_PATH)
    old={r["id"]:r for r in load(SOURCE_PATH)}
    assert cases==generate_cases()
    assert Counter(c["scenario"] for c in cases)=={"single":5,"company":5,"followup":5,"cross_domain":5}
    assert set(s for c in cases for s in c["expected_skills"])==set(GROUP_SKILLS.values())
    assert sum(len(c["want"]) for c in cases)==39
    defs={d.name:d for d in load_definitions()}
    for case in cases+[c["prior"] for c in cases if c.get("prior")]:
        historical=[w for k in case["source_case_ids"] if k in old for w in old[k]["want"]]
        assert all(w in case["want"] for w in historical)
        for w in case["want"]:
            Draft202012Validator(defs[w["name"]].parameters_schema()).validate(w["params"])
            assert str(w["value"]) not in case["question"]
    assert sum("prior" in c for c in cases)==5


def test_summary_keeps_unavailable_usage_and_failed_cases_in_denominators():
    rows=[{"id":"K01","arm":"skill","target_count":1,"status":"prior_run_failed",
           "expected_skills":["akshare-stock-quote"],"strict":False,"prior":{"total_tokens":None}},
          {"id":"K02","arm":"skill","target_count":1,"status":"done","expected_skills":["akshare-stock-financial"],
           "skill_audit":{"activated_skills":["akshare-stock-financial"]},
           "total_tokens":13,"main_tokens":13,"selector_tokens":0,"strict":True,
           "facts":[{"data_satisfied":True,"cited_with_value":True,"offered":True}]}]
    report=summarize_rows(rows)
    assert report["cases"]==2 and report["strict"]==1 and report["target_facts"]==2
    assert report["skill_recall"]==[1,2]
    assert report["total_tokens"]=={"observed":1,"mean":13}
    assert report["workflows_including_prior"]["usage_available"]==1

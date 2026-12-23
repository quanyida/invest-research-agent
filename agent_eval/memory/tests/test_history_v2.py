from agent_eval.memory.history_score import score_v2,summarize_v2
from agent_eval.memory.summary_cases import load_suite


def test_l2_remains_explicitly_retired_and_new_controls_are_independent():
    suite=load_suite()
    questions={c["steps"][0]["input"]["id"]:{"tool_calls":[],"model_calls":[],"ms":1,"answer":None,"error":None}
               for c in suite.questions.values()}
    questions["N01"]={**questions["Q23"],"model_calls":[{"usage":{"input_tokens":10,"output_tokens":2}}],
                      "answer":"14"}
    c={"protocol":"conversation-history-v2","segments":[],"refs":{},"questions":questions,
       "boundaries":[{"turn":i,"calls":[],"generation_ms":0} for i in range(10,101,10)],
       "metadata":{"mode":"live","actual_model":"fixture"}}
    rows=score_v2(c)
    report=summarize_v2(rows,c)
    assert report["groups"]["overview_quality"]=={"unknown":8}
    assert report["groups"]["overview_rebuild"]=={"unknown":36}
    control=next(r for r in rows if r["case_id"]=="N01-TOOLS")
    assert control["status"]=="pass"
    assert control["input_tokens"]==10
    history=next(r for r in rows if r["case_id"]=="Q03-TOOLS")
    assert history["status"]=="fail"
    assert not history["actual"]["original_fallback"]
    assert report["answer_accuracy"]=={"None":26}

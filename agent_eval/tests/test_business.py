"""Business Eval entry points over the same frozen observation and Core."""
import pytest

from ..__main__ import main, read, save
from ..core import model_judge
from ..domains import investment_pack
from ..answer.investment import RULE, grade


def test_answer_combines_investment_and_process_without_recollection(tmp_path):
    cases, trace, cache = (tmp_path/name for name in ("cases.jsonl", "trace.jsonl", "cache.json"))
    expected = {"numbers": []}
    step = dict(input="q", expectations=dict(answer=dict(text="ok", quality=expected),
                                             process=dict(use={"need_external": True})))
    save(cases, dict(id="a", version="1", domain="answer", mode="combined", steps=[step]))
    research = dict(answer="ok", question="q", status="done")
    save(trace, dict(case="a", input="q", answer="ok", research=research,
                     trace={"tool_calls": [{"tool": "any_provider"}]}))
    verdicts = {}
    review = dict(scores=[80]*6, hard={}, must=True, reason="review")
    model_judge(verdicts, lambda req: grade(req, review))(research, dict(RULE, expected=expected))
    save(cache, verdicts)
    run = tmp_path/"run"
    main(["collect", "--eval", "answer", "--cases", str(cases), "--trace", str(trace), "--out", str(run)])
    original = (run/"observations.jsonl").read_bytes()

    def replay(name, weight, extra, cached=True):
        rules = [dict(id="text", evaluator="contains", target="answer"), dict(RULE, weight=weight),
                 dict(id="use", evaluator="tool_usage", metric="necessary_call", target="tool_decisions")]
        rubric = tmp_path/f"{name}.json"
        save(rubric, dict(id=name, version="1", criteria=rules + extra))
        return main(["score", "--run", str(run), "--out", str(tmp_path/name), "--rubric", str(rubric)]
                    + (["--verdicts", str(cache)] if cached else []))

    first = replay("first", 2, [])
    assert first["score"] == 90 and first["failed"] == 1  # required investment gate at 85
    assert first["eval"] == "answer" and first["rated"] == 3
    doc = (tmp_path/"first/answer_eval/report.md").read_text(encoding="utf8")
    assert doc.startswith("# Answer Eval") and "Investment" in doc and "Tool Usage" in doc
    second = replay("second", 1, [dict(id="exact", expectation_ref="text", target="answer", evaluator="exact")])
    assert second["score"] == 95 and second["rated"] == 4
    missing = replay("missing", 2, [], cached=False)
    assert missing["unknown"] == 1 and missing["score"] == 100
    assert missing["evaluation_statuses"]["insufficient_data"] == 1
    assert (run/"observations.jsonl").read_bytes() == original
    with pytest.raises(ValueError, match="incompatible"):
        main(["score", "--eval", "memory", "--run", str(run), "--out", str(tmp_path/"wrong")])


@pytest.mark.parametrize("mode,trace,status,score", [
    ("black_box", {}, "not_applicable", 100),
    ("white_box", {"events": []}, "insufficient_data", 100),
    ("white_box", {"tool_calls": []}, "scored", 50),
])
def test_answer_visibility(tmp_path, mode, trace, status, score):
    step = dict(input="q", answer=dict(text=dict(evaluator="exact", expected="ok")),
                process=dict(use=dict(evaluator="tool_usage", path="tool_decisions",
                                      metric="necessary_call", expected={"need_external": True})))
    cases, rows = tmp_path/"cases.jsonl", tmp_path/"rows.jsonl"
    save(cases, dict(id="a", version="1", observation_mode=mode, steps=[step]))
    save(rows, dict(case="a", input="q", answer="ok", **trace))
    report = main(["run", "--eval", "answer", "--cases", str(cases), "--frozen", str(rows),
                   "--out", str(tmp_path/"run")])
    assert report["score"] == score
    assert report["cases"][0]["steps"][0]["checks"][1]["status"] == status
    assert (tmp_path/"run/answer_eval/report.json").exists()


def test_memory_suite_isolated_and_legacy_output_unchanged(tmp_path):
    cases, rows = tmp_path/"cases.jsonl", tmp_path/"rows.jsonl"
    step = dict(input="q", process=dict(write=dict(evaluator="writes", path="memory.writes",
                                                   expected={"writes": [], "actions": []})))
    save(cases, dict(id="m", domain="memory", version="1", mode="process_only", steps=[step]))
    save(rows, dict(case="m", input="q", memory={"writes": []}))
    args = ["run", "--cases", str(cases), "--frozen", str(rows)]
    old = main(args + ["--out", str(tmp_path/"old")])
    new = main(args + ["--eval", "memory", "--out", str(tmp_path/"new")])
    assert old["cases"] == new["cases"] and new["passed"] == 1
    assert read(tmp_path/"old/score/report.json")[0]["score"] == 100
    assert read(tmp_path/"new/memory_eval/report.json")[0]["eval"] == "memory"
    with pytest.raises(ValueError, match="incompatible"):
        main(args + ["--eval", "answer", "--out", str(tmp_path/"wrong")])
    assert not (tmp_path/"wrong").exists()
    assert "writes" not in investment_pack(suite="answer").registry()
    assert "tool_usage" not in investment_pack(suite="memory").registry()


def test_investment_helper_delegates_to_answer_eval(tmp_path, monkeypatch):
    from .. import investment

    cases = investment.ROOT/"cases/investment_research_v2/risk.jsonl"
    rows = tmp_path/"rows.jsonl"
    save(rows, *(dict(case=c["id"], input=c["steps"][0]["input"], answer="ok",
                      research=dict(answer="ok", question=c["id"], status="done")) for c in read(cases)))
    main(["collect", "--cases", str(cases), "--frozen", str(rows), "--out", str(tmp_path/"risk")])
    calls = []

    def invoke(request):
        calls.append(request)
        return grade(request, dict(scores=[90]*6, hard={}, must=True, reason="review"))

    monkeypatch.setattr(investment, "invoke", invoke)
    out = tmp_path/"result"
    investment.replay(tmp_path/"risk", out)
    report, = read(out/"answer_eval/report.json")
    assert report["eval"] == "answer" and report["rated"] == len(calls) == len(read(cases))
    assert not (out/"score").exists()


def test_wrong_judge_rejected_before_collection(tmp_path):
    with pytest.raises(ValueError, match="six evaluator"):
        main(["run", "--eval", "answer", "--judge", "--live", "--out", str(tmp_path/"run"),
              "--cases", "agent_eval/cases/investment_research_v2/risk.jsonl",
              "--rubric", "agent_eval/rubrics/investment-v2.json"])
    assert not (tmp_path/"run").exists()

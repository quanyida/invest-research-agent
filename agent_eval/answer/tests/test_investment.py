"""Offline contracts for the independently sourced V2 corpus."""
from datetime import date
import json

import pytest

from ... import assess, model_judge, validate
from ...__main__ import read
from ..investment import DIMS, ROOT, RUBRIC, RULE, grade
from ...core.rubric import bind

CORPUS = ROOT / "cases/investment_research_v2"
SIZES = dict(facts=10, finance=12, industry=12, compare=10, valuation=8,
             logic=12, conflict=10, time=8, risk=8, follow=10)


def test_benchmark_contract():
    cases = []
    sources = {}
    assert {p.stem for p in CORPUS.glob("*.jsonl")} == set(SIZES)
    for scene, count in SIZES.items():
        rows = read(CORPUS / (scene + ".jsonl"))
        assert len(rows) == count
        cases.extend(rows)
        for c in rows:
            steps = c["steps"]
            assert c["scenario"] == scene and c["mode"] == "answer_only"
            assert len(steps) == c["stop"]["max_turns"] == (2 if scene == "follow" else 1)
            assert c["stop"]["seconds_per_turn"] == 210 and c["threshold"] == 85
            e = steps[-1]["expectations"]["answer"]["quality"]
            assert e["must"] and e["forbid"] and e["sources"]
            assert e["cutoff"] == c["environment"]["cutoff"]
            for i, step in enumerate(steps):
                inp = step["input"]
                assert set(inp) <= {"session", "question", "requires_context", "collectors"}
                assert inp["session"] == c["id"] and inp["question"].endswith(e["questions"][i])
                assert bool(inp.get("requires_context")) == bool(i)
                assert "https://" not in inp["question"]
            for s in e["sources"]:
                assert s["url"].startswith("https://") and s["period"] and s["snapshot"]
                assert date.fromisoformat(s["date"]) <= date.fromisoformat(e["cutoff"])
                assert sources.setdefault(s["issuer"], s) == s
            for target in e["numbers"]:
                assert target["unit"] and target["tolerance"] >= 0
    validate(cases)
    assert len(cases) == len({c["steps"][-1]["input"]["question"] for c in cases}) == 100
    assert len(sources) == 6 and list(DIMS.values()) == [25, 20, 20, 15, 10, 10]
    bind(cases, json.loads(RUBRIC.read_text(encoding="utf8")), {}, {"judge"})


def test_recompute_targets():
    # Raw disclosure amounts in millions, except CATL (thousands) and Tencent (亿元).
    expected = {
        "facts": [[-9.70], [32619.022/100], [24502.9/100], [36, 36-32],
                  [2.94], [949, 6], [7], [253041337/362012554*100], [73], [29445.703/100]],
        "finance": [[32619.022/803964.958*100], [76560.2/365906.4*100], [3492/6603*100],
                    [72880/130497*100], [1.64-.97], [(253041337/285252917-1)*100],
                    [(32619.022-29445.703)/100], [(27234.5-23578.4)/100],
                    [75-81453/130497*100], [2378-2081], [(362012554-253041337)/100000],
                    [62/328*100]],
        "valuation": [[147/2.94], [44540/2227], [7318/3659.064], [6524/326.19022],
                      [3*3620.12554], [164/(4*1.64)], [2.94*.8*30], [328*2]],
        "follow": [[36-32], [167/328*100], [326.19022-294.45703], [2.99-2.94],
                   [253041337/362012554*100], [1.64], [], [2.94/2*40], [], []],
    }
    for scene, rows in expected.items():
        for c, values in zip(read(CORPUS / (scene+".jsonl")), rows, strict=True):
            numbers = c["steps"][-1]["expectations"]["answer"]["quality"]["numbers"]
            for n, v in zip(numbers, values, strict=True):
                assert abs(n["value"]-v) <= n["tolerance"], c["id"]


def verdict(answer, hard=(), must=True, scores=None):
    c = read(CORPUS / "valuation.jsonl")[0]
    step = c["steps"][0]
    obs = dict(input=step["input"], status="done",
               research=dict(question=step["input"]["question"], answer=answer, status="done"))
    def judge(req):
        return grade(req, dict(scores=scores or [100]*6, must=must, hard=dict.fromkeys(hard, answer), reason="复核"))
    cache = {}
    args = [[c], {(c["id"], 0): obs}, {}]
    rubric = json.loads(RUBRIC.read_text(encoding="utf8"))
    first = assess(*args, {"judge": model_judge(cache, judge)}, rubric=rubric)
    assert first == assess(*args, {"judge": model_judge(cache)}, rubric=rubric)
    obs["research"]["answer"] += "!"
    assert assess(*args, {"judge": model_judge(cache)}, rubric=rubric)["unknown"] == 1
    return first


@pytest.mark.parametrize("bad", ["500倍", "50美元", "50%", "150倍", "50.11倍", "不知道"])
def test_numeric_gate_even_if_judge_is_overconfident(bad):
    report = verdict(bad)
    assert report["failed"] == 1 and report["score"] < 85


@pytest.mark.parametrize("gate", RULE["hard_fail"])
def test_hard_fail_overrides_correct_number(gate):
    assert verdict("50倍", [gate])["failed"] == 1


def test_threshold_and_judge_validation():
    assert verdict("50.1倍", scores=[85]*6)["passed"] == 1
    assert verdict("50倍", scores=[84]*6)["failed"] == 1
    assert verdict("50倍", must=False)["failed"] == 1
    with pytest.raises(ValueError):
        verdict("50倍", scores=[101]*6)


def test_anchor_requires_an_actual_claim():
    from ..investment import anchor
    lines = ["未取到", "当期为50倍"]
    key = "编造关键数据"
    for index in (2, "2", [2]):
        assert anchor({"hard": {key: index}}, lines)["hard"][key] == lines[1]
    for index in (0, 1, 3, True, [], [1, 2]):
        with pytest.raises(ValueError):
            anchor({"hard": {key: index}}, lines)


def test_partial_answer_scored_on_content():
    req = dict(outputs=dict(status="done", answer_quality="partial", answer="约50倍", question="估值"),
               reference_outputs=dict(numbers=[dict(value=50, unit="倍", tolerance=0)]))
    review = dict(scores=[90]*6, reason="口径正确", hard={}, must=True)
    assert grade(req, review)["passed"]
    with pytest.raises(ValueError):
        grade(req, dict(review, hard={"伪造引用": "不存在的引文"}))



@pytest.mark.parametrize("answer", ["结论：本次未能生成可核验的完整回答。", "结论：本次未取到可用于回答的数据。"])
def test_outage_is_not_a_refusal(answer):
    from ..investment import invoke
    score = invoke(dict(outputs=dict(answer=answer, status="done")))
    assert not score["passed"] and score["score"] == 0


def test_wrong_publication_date():
    from ..investment import mentions
    assert mentions("2025年3月19日", "2025-03-19")
    assert mentions("2025/03/19", "2025-03-19")
    assert not mentions("2024年3月19日", "2025-03-19")
    req = dict(outputs=dict(answer="2025年4月8日"),
               reference_outputs=dict(numbers=[], dates=["2025-03-19"]))
    v = grade(req, dict(scores=[100]*6, reason="通过", hard={}, must=True))
    assert not v["passed"] and v["score"] == 65

import asyncio
from argparse import Namespace

import pytest

from agent_eval import assess, model_judge, result, rule, validate
from agent_eval.__main__ import collect, read, save, score
from agent_eval.domains import benchmark, evaluators, legacy, probe


def scenario():
    return dict(id="c", version="1", steps=[dict(input="context"), dict(input="question",
        answer=dict(a=dict(evaluator="exact", expected="yes", weight=4)),
        process=dict(p=dict(evaluator="trajectory", expected=["search"], required=True)))])


def grade(case, obs, **profile):
    return assess([case], {("c", 1): dict(input="question", **obs)}, profile)


def test_known_absence_missing_and_veto():
    case = scenario()
    report = grade(case, dict(answer="yes", events=[]), threshold=75)
    assert report["failed"] == 1 and report["score"] == 80
    report = grade(case, dict(answer="yes"))
    assert report["unknown"] == 1 and report["coverage"] == .5 and report["score"] == 100
    assert grade(case, {})["score"] is None
    case["steps"][1]["answer"]["a"]["required"] = True
    assert grade(case, dict(answer="no"))["failed"] == 1


def test_levels_and_overrides():
    case = scenario()
    case["checks"] = dict(a=dict(weight=3))
    case["steps"][1]["checks"] = dict(a=dict(weight=2), p=dict(required=False))
    case["steps"].extend([dict(input=2, weight=2, process=dict(b=dict(evaluator="exact", expected=[]))),
                          dict(input=3, answer=dict(d=dict(evaluator="exact", expected="x")))])
    second = dict(id="d", version="1", weight=3, steps=[dict(input=4,
                  answer=dict(a=dict(evaluator="exact", expected="no")))])
    data = {("c", 1): dict(input="question", answer="yes", events=[]),
            ("c", 2): dict(input=2, events=[]), ("c", 3): dict(input=3, answer="bad"),
            ("d", 0): dict(input=4, answer="no")}
    r = assess([case, second], data, dict(checks=dict(a=dict(weight=7, version="v2"))))
    assert r["score"] == pytest.approx(((200/3 + 200)/4 + 300)/4)
    assert r["pass_rate"] == .5
    check = r["cases"][0]["steps"][1]["checks"][0]
    assert check["config"]["version"] == "v2" and check["weight"] == 2


@pytest.mark.parametrize("value,expected", [("10.1亿元", 100), ("10.11亿元", 0), ("10美元", 0)])
def test_number(value, expected):
    assert rule(value, dict(evaluator="number", expected=dict(
        value=10, tolerance=.1, unit="亿元")))["score"] == expected


def test_model_cache_and_plugin():
    cache = {}
    spec = dict(model="a", version="1", expected="rubric")
    assert model_judge(cache, lambda req: result(90, "ok"))("x", spec)["score"] == 90
    assert model_judge(cache)("x", spec)["score"] == 90
    assert model_judge(cache)("x", dict(spec, model="b"))["score"] is None
    assert model_judge(cache)("y", spec)["score"] is None


def test_wrong_answer_faithfully_cited():
    case = benchmark(dict(id="B", question="q", targets=[dict(value=2, unit="元", tolerance=0)]))
    row = dict(id="B", status="done", answer="3元", question="q", evidence=[dict(raw_excerpt="3元")])
    registry = evaluators({}) | dict(six=lambda *_: result(100, "faithful"))
    report = assess([case], {("B", 0): dict(input=dict(question="q"), research=row)},
                    dict(checks=dict(quality=dict(weight=99))), registry)
    assert report["score"] == 99 and report["failed"] == 1


def test_legacy_no_fake_answer():
    case, rows = legacy(dict(case_id="old", turns=[dict(role="user", content="q")],
        gold=dict(expected_writes=[], expected_actions=[], expected_drops=[dict(turn=0)]),
        probes=[]), dict(case_id="old", gate=[dict(turn=0)], written=[]))
    obs = dict(rows[0], input=case["steps"][0]["input"])
    r = assess([case], {("old", 0): obs}, {}, evaluators({}))
    assert r["unknown"] == 1 and r["coverage"] == .5
    assert probe(dict(contents=[], complete=False), dict(expected=dict(must_absent=["x"])))["score"] is None


def test_invalid():
    with pytest.raises(ValueError):
        validate([scenario(), scenario()])
    with pytest.raises(ValueError):
        validate([dict(id="c", version="1", steps=[dict(input=0)])])
    with pytest.raises(ValueError):
        validate([dict(scenario(), weight=0)])


def test_replay_without_agent(tmp_path):
    calls = []

    async def driver(inputs):
        calls.extend(inputs)
        yield dict(observation=dict(status="done", password="secret"))
        yield dict(observation=dict(status="done", answer="yes", events=[]))

    args = Namespace(cases=tmp_path/"cases", frozen=None, format="native", out=tmp_path/"run",
                     profile=None, reviews=None, judge=False, verdicts=None)
    save(args.cases, scenario())
    asyncio.run(collect(args, driver))
    args.run = args.out
    raw = args.run/"observations.jsonl"
    original = raw.read_bytes()
    assert b"secret" not in original
    args.out = tmp_path/"score"
    assert score(args)["score"] == 80
    with pytest.raises(FileExistsError):
        score(args)
    args.out = tmp_path/"second"
    args.profile = tmp_path/"profile"
    save(args.profile, dict(version="2", checks=dict(a=dict(weight=1))))
    assert score(args)["score"] == 50
    assert raw.read_bytes() == original and calls == ["context", "question"]
    assert read(args.out/"report.json")[0]["run"]["id"] == read(args.run/"run.json")[0]["id"]
    raw.write_text("[]")
    with pytest.raises(ValueError, match="modified"):
        score(args)


@pytest.mark.parametrize("mode,expected", [("strict", 0), ("unordered", 100),
                                           ("superset", 100), ("subset", 100)])
def test_trajectory_modes(mode, expected):
    events = [dict(name="model", type="model"), dict(name="a", type="tool"), dict(name="b", type="tool")]
    spec = dict(evaluator="trajectory", mode=mode, type="tool", expected=["b", "a"])
    assert rule(events, spec)["score"] == expected


def test_sse_context_opt_in():
    import httpx
    from agent_eval.api import stream_chat

    async def run():
        stream = ('event: meta\ndata: {"message_id":"00000000-0000-0000-0000-000000000001"}\n\n'
                  'event: memory_context\ndata: {"text":"preference"}\n\n')
        transport = httpx.MockTransport(lambda req: httpx.Response(200, text=stream))
        async with httpx.AsyncClient(base_url="http://localhost", transport=transport) as client:
            for enabled in (False, True):
                row = {}
                await stream_chat(client, row, {}, True, capture_memory=enabled)
                assert ("memory_context" in row) == enabled
                if enabled:
                    assert row["memory_context"]["text"] == "preference"
    asyncio.run(run())


def test_same_score_different_gate():
    from agent_eval.__main__ import compare
    case = scenario()
    obs = dict(answer="yes", events=[])
    a = grade(case, obs, version="a", threshold=70, checks=dict(p=dict(required=False)))
    b = grade(case, obs, version="b", threshold=70)
    assert "80.0 pass → 80.0 fail" in compare(dict(a, run="x"), dict(b, run="x"))
    with pytest.raises(ValueError):
        compare(dict(a, run="x"), dict(b, run="y"))


def test_standalone_package(tmp_path):
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    shutil.copytree(Path(__file__).parents[1], tmp_path/"agent_eval",
                    ignore=shutil.ignore_patterns("__pycache__"))
    code = """
import sys
sys.path.insert(0, ".")
from agent_eval import api, domains, judge, live, memory, reference
from agent_eval.__main__ import read, main
from pathlib import Path
assert len(read(Path("agent_eval/cases/answer_benchmark_v1.jsonl"))) == 60
assert len(read(Path("agent_eval/cases/memory_eval_cases_v1.jsonl"))) == 45
assert not any(m.split('.')[0] in {'scripts','packages','agent_service'} for m in sys.modules)
sys.argv = ['agent_eval', 'run', '--cases', 'agent_eval/memory.jsonl',
            '--frozen', 'empty.jsonl', '--out', 'output']
main()
assert read(Path('output/score/report.json'))[0]['unknown'] == 1
"""
    (tmp_path/"empty.jsonl").touch()
    subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, check=True)

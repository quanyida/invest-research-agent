"""End-to-end collection boundaries. No external services or credentials."""
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from threading import Thread

import pytest

from ..__main__ import main, read, save
from ..adapters import OfflineCollector, TraceCollector
from ..core import collect_steps
from ..core.extensions import DomainPack


def scenario(**options):
    return dict(case_id="one", version="1", input={"q": "hi"},
                expected_outcome={"answer": {"a": "hello"}}, **options)


def rubric():
    return dict(id="plain", version="1", criteria=[
        dict(id="a", evaluator="exact", target="final_answer")])


def call(tmp_path, *options, case=None, **kwargs):
    cases = tmp_path / "cases.json"
    rule = tmp_path / "rubric.json"
    save(cases, case or scenario())
    save(rule, rubric())
    return main(["run", "--cases", str(cases), "--rubric", str(rule),
                 "--out", str(tmp_path/"out"), *options], **kwargs)


@pytest.mark.parametrize("form", ["json", "array", "jsonl", "rows", "reimport"])
def test_standard_offline(tmp_path, form):
    row = dict(case_id="one", request={"q": "hi"}, final_answer="hello")
    file = tmp_path/("frozen.jsonl" if form in ("jsonl", "reimport") else "frozen.json")
    if form == "rows":
        row = dict(id="one", rows=[dict(input={"q": "hi"}, observation={"answer": "hello"})])
    if form == "reimport":
        row = dict(case="one", step=0, input={"q": "hi"}, answer="hello")
    file.write_text(json.dumps([row] if form == "array" else row,
                               indent=None if file.suffix == ".jsonl" else 2))
    report = call(tmp_path, "--frozen", str(file))
    assert report["passed"] == 1
    obs, = read(tmp_path/"out/observations.jsonl")
    assert obs == dict(case="one", step=0, status="done", input={"q": "hi"}, answer="hello")
    assert report["run"]["source"] == "import"


def test_trace_replay_multiple_steps_and_out_of_order(tmp_path):
    src = tmp_path/"trace.jsonl"
    save(src, dict(case_id="one", step=1, request="ask", trace=[dict(name="find")]),
         dict(case_id="one", step=0, request="start", execution_trace=[]))
    case = dict(id="one", version="1", mode="process_only", observation_mode="white_box",
                steps=[dict(input="start"), dict(input="ask", process={
                    "use": dict(evaluator="trajectory", expected=["find"])})])
    cases = tmp_path/"cases.jsonl"
    save(cases, case)
    report = main(["run", "--cases", str(cases), "--out", str(tmp_path/"out"), "--trace", str(src)])
    assert report["passed"] == 1 and report["run"]["source"] == "trace"
    assert [o["events"] for o in read(tmp_path/"out/observations.jsonl")] == [[], [{"name": "find"}]]


@pytest.mark.parametrize("change", [{"case": "other"}, {"step": 1}, {"input": "wrong"},
                                    {"step": False}, {"step": -1}])
def test_offline_rejects_misaligned_records(tmp_path, change):
    file = tmp_path/"observations.jsonl"
    save(file, dict(dict(case="one", step=0, input={"q": "hi"}, answer="hello"), **change))
    with pytest.raises(ValueError):
        call(tmp_path, "--frozen", str(file))
    assert not (tmp_path/"out/run.json").exists()


def test_duplicate_record_and_missing_step():
    row = dict(case="a", step=0, input="q", answer="a")
    with pytest.raises(ValueError, match="duplicate"):
        OfflineCollector([row, row])

    async def replay():
        return [o async for o in collect_steps(TraceCollector([row]), "a", ["q", "next"])]

    first, second = asyncio.run(replay())
    assert first["answer"] == "a" and second["status"] == "missing"
    assert second["input"] == "next" and second["step"] == 1


@pytest.mark.parametrize("answer_code", [200, 500])
def test_api_posts_only_input_to_loopback(tmp_path, answer_code):
    received = []

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(answer_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"final_answer":"hello","authorization":"private"}')

    with HTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = Thread(target=server.serve_forever, args=(.02,))
        thread.start()
        try:
            report = call(tmp_path, "--http", f"http://127.0.0.1:{server.server_port}/answer")
        finally:
            server.shutdown()
            thread.join()
    assert received == [{"q": "hi"}]
    assert report["run"]["source"] == "http"
    obs, = read(tmp_path/"out/observations.jsonl")
    assert "private" not in str(obs) and "wall_ms" in obs
    assert "research" not in obs and "events" not in obs
    if answer_code == 200:
        assert report["score"] == 100 and obs["answer"] == "hello"
    else:
        assert report["score"] is None and obs["status"] == "error"


def test_live_adapter_isolated_from_reference_and_custom_input(tmp_path):
    seen = []

    async def custom(inputs):
        seen.extend(inputs)
        inputs[0]["q"] = "changed"
        yield dict(final_answer="hello", custom_state=7)

    report = call(tmp_path, "--live", pack=DomainPack("other"), adapter=custom)
    obs, = read(tmp_path/"out/observations.jsonl")
    assert seen == [{"q": "changed"}] and obs["input"] == {"q": "hi"}
    assert obs["custom_state"] == 7 and report["passed"] == 1
    assert "research" not in obs and "memory" not in obs


def test_default_agent_scope_uses_existing_driver(monkeypatch, tmp_path):
    from .. import live

    async def session(inputs, *, collectors):
        assert inputs == [dict(question="hi")]
        yield dict(question="hi", status="done", answer="hello", tool_calls=[
            dict(tool="lookup", status="done", created_at="2026", query_text="hi",
                 secret="not for report", raw_payload="private")], evidence=[])

    monkeypatch.setattr(live, "chat", session)
    case = scenario()
    case["input"] = {"question": "hi"}
    report = call(tmp_path, "--live", case=case)
    obs, = read(tmp_path/"out/observations.jsonl")
    assert obs["events"][0]["name"] == "lookup" and obs["research"]["id"] == "one"
    assert obs["tool_calls"][0]["tool"] == "lookup"
    assert "private" not in str(obs) and "not for report" not in str(obs)
    assert report["run"]["source"] == "api" and report["passed"] == 1


def test_custom_pack_does_not_fall_back_to_local_services(tmp_path):
    with pytest.raises(ValueError, match="adapter"):
        call(tmp_path, "--live", pack=DomainPack("other"))
    assert not (tmp_path/"out").exists()


def test_missing_tool_trace_does_not_invent_empty_calls_or_evidence():
    from ..collectors import observation
    from ..core import assess
    from ..domains import investment_pack
    from ..answer.tool_usage import score

    item = {"question": "q", "collectors": ["tool_usage"]}
    case = dict(id="q", version="1", mode="process_only",
                steps=[dict(input=item, process=dict(
                    tool=dict(evaluator="tool_usage", path="tool_decisions", metric="necessary_call",
                              expected={"need_external": True}, required=True)))])
    registry = investment_pack().registry()
    outcomes = []
    for attrs in ({}, {"tool_calls": []}, {"tool_calls": [{"tool": "lookup"}]}):
        obs = observation(dict(answer="ok", status="done", **attrs), item)
        assert "evidence_count" not in obs["tool_decisions"]
        if not attrs:
            assert "tool_count" not in obs["tool_decisions"]
        report = assess([case], {("q", 0): dict(obs, input=item)}, {}, registry=registry)
        outcomes.append((report["score"], report["cases"][0]["status"]))
        if not attrs:
            assert report["recollect"] == [dict(case="q", step=0, fields=["tool_decisions.tools"])]
    assert outcomes == [(None, "unknown"), (0, "fail"), (100, "pass")]
    assert score({"tools": []}, {"metric": "necessary_call", "expected": {}})["status"] == "not_applicable"
    assert score({"tools": []}, {"metric": "evidence_coverage", "expected": {"min_evidence": 1}})["score"] is None


def test_custom_pack_live_projection_and_missing_field_hint(tmp_path, capsys):
    from ..core import result

    def project(row, cid, item, previous):
        assert cid == "one" and item == {"q": "hi"} and previous is None
        return {"answer": row["completion"]}

    async def session(inputs):
        yield {"completion": "hello"}

    pack = DomainPack("other", evaluators={"match": lambda *_: result(100, "ok")}, project=project)
    basic = call(tmp_path, "--live", pack=pack, adapter=session)
    assert basic["passed"] == 1
    extra = rubric()
    extra["criteria"].append(dict(id="trace", evaluator="match", target="final_answer",
                                  expectation_ref="a", requires=["tool_calls"], required=True))
    save(tmp_path/"new.json", extra)
    updated = main(["score", "--run", str(tmp_path/"out"), "--out", str(tmp_path/"new"),
                    "--rubric", str(tmp_path/"new.json")], pack=pack)
    assert updated["unknown"] == 1 and updated["rated"] == 1
    for output in (capsys.readouterr().out, (tmp_path/"new/report.md").read_text(encoding="utf8")):
        assert "需重新采集 · one / Step 0 · tool_calls" in output


@pytest.mark.parametrize("length", [0, 2])
def test_incomplete_runtime_does_not_publish_a_manifest(tmp_path, length):
    async def adapter(inputs):
        for _ in range(length):
            yield {"final_answer": "hello"}

    with pytest.raises(ValueError, match="incomplete|too many"):
        call(tmp_path, "--live", adapter=adapter, pack=DomainPack("demo"))
    assert not (tmp_path/"out/run.json").exists()


def test_structured_trace_status_and_metadata_survive_collection(tmp_path):
    cases, trace = tmp_path/"c.jsonl", tmp_path/"t.jsonl"
    save(cases, scenario(rubric_ref="shop@1", stopping_criteria={"turns": 1},
                         metadata={"tag": "sample"}))
    save(trace, dict(case_id="one", request={"q": "hi"}, execution_status="done",
                     trace={"tool_calls": [], "llm_calls": [], "token_usage": {"total_tokens": 2}}))
    main(["collect", "--cases", str(cases), "--trace", str(trace), "--out", str(tmp_path/"out")])
    case, = read(tmp_path/"out/cases.jsonl")
    obs, = read(tmp_path/"out/observations.jsonl")
    assert case["rubric_ref"] == "shop@1" and case["stop"] == {"turns": 1}
    assert case["metadata"] == {"tag": "sample"}
    assert obs["tool_calls"] == [] and obs["status"] == "done"
    assert obs["usage"]["total_tokens"] == 2


def test_frozen_nested_row_cannot_impersonate_a_different_step(tmp_path):
    file = tmp_path/"source.jsonl"
    save(file, dict(id="one", rows=[{"case": "other", "input": {"q": "hi"},
                                  "observation": {"answer": "hello"}}]))
    with pytest.raises(ValueError, match="mismatch"):
        call(tmp_path, "--frozen", str(file))
    assert not (tmp_path/"out/run.json").exists()

import asyncio
from contextlib import asynccontextmanager, nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest

from . import api, capture, live, trace
from .collectors import Collector, observation, select


@pytest.mark.parametrize("names", [[], ["other"], ["agent", "agent"], "memory", [None]])
def test_invalid_names(names):
    with pytest.raises(ValueError, match="collectors"):
        select(dict(collectors=names))


def test_plugin_lifecycle(monkeypatch):
    @asynccontextmanager
    async def measure(row):
        assert "expected" not in row
        row["count"] = 1
        yield
        row["count"] += 1

    async def register(client, principal):
        pass

    async def stream(client, row, *args, **kwargs):
        row.update(status="done", answer="ok", conversation_id="c")

    monkeypatch.setattr(api, "local_agent_db", lambda: nullcontext(SimpleNamespace()))
    monkeypatch.setattr(api, "register", register)
    monkeypatch.setattr(api, "stream_chat", stream)
    monkeypatch.setattr(api, "snapshot", lambda conn, row: True)
    plugins = dict(custom=Collector(lambda row: {"count": row["count"]}, measure))
    item = dict(question="q", collectors=["agent", "custom"])

    async def run():
        return [row async for row in live.chat([item], collectors=plugins)]

    row, = asyncio.run(run())
    obs = observation(row, item, plugins)
    assert obs["answer"] == "ok" and obs["count"] == 2
    assert "memory" not in obs and "research" not in obs
    with pytest.raises(ValueError, match="conflict"):
        observation(row, item, dict(custom=Collector(lambda row: dict(answer="bad"))))


def test_probe_is_not_recall():
    obs = observation(dict(status="done", ranking=dict(contents=["probe"])),
                      dict(collectors=["memory"]))
    assert obs["memory"] == dict(ranking=dict(contents=["probe"]), ranking_source="independent_probe")
    assert "answer" not in obs


def identity():
    return {k: str(uuid4()) for k in ("tenant_id", "user_id", "request_id", "conversation_id")}


def test_request_isolation_and_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "BASE", tmp_path)
    row = identity()
    folder = trace.scope(row["tenant_id"], row["user_id"]) / row["request_id"]
    folder.mkdir(parents=True)
    trace.emit(folder, "recall", dict(contents=["old"]))
    trace.emit(folder, "assembly", dict(text="packed"))
    trace.emit(folder, "injection", dict(text="injected"))
    for key in ("tenant_id", "user_id", "request_id"):
        assert capture.read_trace({**row, key: str(uuid4())}) == {}
    data = capture.read_trace(row)
    assert data == dict(recall=dict(contents=["old"]), assembly=dict(text="packed"),
                        context=dict(text="injected"))
    assert not folder.exists()


@pytest.mark.parametrize("state", [None, "pending", "running", "dead", "done"])
def test_job_scope_and_missing(state):
    row = identity()
    calls = []

    def execute(sql, params):
        calls.append(sql)
        assert params == tuple(row.values())
        assert "tenant_id=%s" in sql and "user_id=%s" in sql
        assert "conversation_id" in sql
        assert ("request_id" if len(calls) == 1 else "source_request") in sql
        return SimpleNamespace(fetchone=lambda: (state,) if state else None, fetchall=lambda: [])

    data = capture.extraction(SimpleNamespace(execute=execute), row)
    assert data["job"] == (state or "missing")
    if state == "done":
        assert data["writes"] == [] and len(calls) == 2
    else:
        assert "writes" not in data and len(calls) == 1


def test_mcp_missing_and_empty():
    response = SimpleNamespace(is_error=False, structured_content=None, content=[])
    assert "contents" not in trace.tool_result(response)
    response.content = [SimpleNamespace(type="text", text='{"hits":[]}')]
    assert trace.tool_result(response)["contents"] == []
    response.structured_content = dict(hits=[dict(id="a", content="hit")])
    assert trace.tool_result(response)["contents"] == ["hit"]
    response.is_error = True
    assert "contents" not in trace.tool_result(response)



def test_wait_for_committed_job(monkeypatch, tmp_path):
    row = identity()
    states = iter([dict(job="missing"), dict(job="pending"), dict(job="done", writes=[])])
    monkeypatch.setattr(trace, "BASE", tmp_path)
    monkeypatch.setattr(api, "local_memory_db", lambda: nullcontext(None))
    monkeypatch.setattr(capture, "extraction", lambda conn, row: next(states))

    async def skip(delay):
        pass

    monkeypatch.setattr(asyncio, "sleep", skip)

    async def run():
        async with capture.monitor(row):
            assert trace.scope(row["tenant_id"], row["user_id"]).is_dir()

    asyncio.run(run())
    assert row["trace"] == {"job": "done", "writes": []}
    assert not trace.scope(row["tenant_id"], row["user_id"]).exists()


def test_offline_projection_and_rescore(tmp_path):
    from .__main__ import collect, read, save, score

    args = SimpleNamespace(cases=tmp_path/"cases", frozen=None, format="native", out=tmp_path/"run",
                           profile=None, reviews=None, judge=False, verdicts=None)
    item = dict(question="q", collectors=["agent", "custom"])
    step = dict(input=item, answer=dict(a=dict(evaluator="exact", expected="yes")),
                process=dict(b=dict(evaluator="exact", expected=5, path="metric")))
    save(args.cases, dict(id="one", version="1", steps=[step]))

    async def driver(inputs):
        assert inputs == [item]
        yield dict(status="done", answer="yes", sample=5)

    with pytest.raises(ValueError, match="collectors"):
        asyncio.run(collect(args, driver))
    assert not args.out.exists()
    asyncio.run(collect(args, driver, collectors={"custom": Collector(lambda r: dict(metric=r["sample"]))}))
    assert read(args.out/"observations.jsonl")[0]["metric"] == 5
    args.run, args.out = args.out, tmp_path/"scored"
    assert score(args)["score"] == 100


def test_queued_event_is_not_a_committed_write():
    row = dict(status="done", memory_write=dict(action="queued"), trace=dict(job="pending"))
    data = observation(row)["memory"]
    assert "writes" not in data and data["write_event"]["action"] == "queued"
    row["trace"] = dict(job="done", writes=[])
    assert observation(row)["memory"]["writes"] == []

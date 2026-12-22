import asyncio
import json
from collections import Counter
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from pathlib import Path

from agent_eval import api as collector, live
from agent_eval.__main__ import read, index
from agent_eval.domains import benchmark
from agent_eval.reference import screen

cases = index([c["steps"][-1]["answer"]["reference"]["expected"]
               for c in read(Path(__file__).parents[1]/"cases/answer_benchmark_v1.jsonl")], "id")


def test_coverage():
    assert len({(c.get("context"), c["question"]) for c in cases.values()}) == 60
    assert Counter(c["category"] for c in cases.values()) == dict(
        市场基础=8, 财报=8, 行业汇总=8, 产业链=8, 公司对比=6, 归因=6, 时点=6, 拒答=6, 追问=4)
    for case in cases.values():
        assert case["required"] and case["forbidden"] and case["sources"] and case["period"]
        assert bool(case["targets"]) == (case["category"] != "拒答")


@pytest.mark.parametrize("key,answer,result", [
    ("B09", "391,035 百万美元", "review_semantics"),
    ("B09", "-391035百万美元", "value_mismatch"),
    ("B09", "391035万元", "missing_value_or_unit"),
    ("B25", "2.85个百分点", "review_semantics"),
    ("B25", "2.86个百分点", "value_mismatch"),
    ("B51", "无法确定，但约20美元", "check_assertion"),
    ("B51", "应为20美元", "missing_abstention"),
])
def test_screen(key, answer, result):
    case = cases[key]
    assert screen(case, dict(question=case["question"], status="done", answer=answer)) == result


def test_partial_run():
    assert screen(cases["B01"], dict(question=cases["B01"]["question"], status="failed")) == "unavailable"
    assert screen(cases["B02"], None) == "missing"


@pytest.mark.parametrize("failed", [True, False])
def test_followup(monkeypatch, failed):
    cid = str(uuid4())
    calls = []
    finalized = []

    class Events(httpx.AsyncByteStream):
        async def __aiter__(self):
            meta = dict(message_id=str(uuid4()), conversation_id=cid)
            yield ("event: meta\ndata: " + json.dumps(meta) + "\n\n").encode()
            finalized.append(True)
            yield b"event: done\ndata: {}\n\n"

    def handler(req):
        if req.url.path.endswith("/register"):
            assert not calls
            return httpx.Response(200, json={"tenant": {"id": "t"}, "user": {"id": "u"}})
        if calls:
            assert finalized
        calls.append(json.loads(req.content))
        return httpx.Response(200, stream=Events())

    def snapshot(conn, row):
        row.update(status="failed" if failed else "done", answer="180683百万美元", turn=len(calls))
        return True

    factory = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: factory(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(collector, "snapshot", snapshot)
    monkeypatch.setattr(collector, "local_agent_db", lambda: nullcontext(SimpleNamespace()))
    case = cases["B57"]
    async def run():
        steps = benchmark(case)["steps"]
        return [r async for r in live.chat([s["input"] for s in steps])]

    first, row = asyncio.run(run())
    row["previous"] = first
    assert calls[0]["message"] == case["context"]
    if failed:
        assert len(calls) == 1 and row["error_code"] == "context_failed"
        assert screen(case, row) == "context_failed"
    else:
        assert calls[1]["conversation_id"] == cid
        assert calls[1]["message"] == case["question"]
        assert screen(case, row) == "review_semantics"
        row["conversation_id"] = "other"
        assert screen(case, row) == "context_mismatch"

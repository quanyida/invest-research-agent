import asyncio
import json
from collections import Counter
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from scripts.eval_cases import collect_answer_eval as collector
from scripts.eval_cases.check_benchmark import CASES, main, read_rows, screen

cases = read_rows(CASES)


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


def test_partial_run(tmp_path):
    path = tmp_path / "input"
    out = tmp_path / "output"
    path.write_text(json.dumps(dict(id="B01", question=cases["B01"]["question"], status="degraded")))
    assert main(["--frozen", str(path), "--out", str(out)]) == 1
    rows = read_rows(out)
    assert rows["B01"]["result"] == "unavailable"
    assert rows["B02"]["result"] == "missing"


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
        row.update(status="degraded" if failed else "done", answer="180683百万美元", turn=len(calls))
        return True

    client = httpx.AsyncClient(base_url=collector.API, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(collector.httpx, "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(collector, "snapshot", snapshot)
    monkeypatch.setattr(collector, "local_agent_db", lambda: nullcontext(SimpleNamespace()))
    case = cases["B57"]
    row = asyncio.run(collector.collect(case, 5, "api"))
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

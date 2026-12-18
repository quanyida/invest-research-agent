import asyncio
import json
from contextlib import nullcontext
from uuid import uuid4

import httpx
import pytest

from agent_eval import api as live, live as driver


def identity():
    return {name: str(uuid4()) for name in
            ("tenant_id", "user_id", "message_id", "conversation_id", "request_id")}


def sample():
    return dict(**identity(), id="Q01", mode="agent", question="题目", status="done", turn=1,
                run_id=str(uuid4()), usage={"total_tokens": 15, "tool_calls": 1},
                wall_ms=900, answer="结果[E1-1]", tool_calls=[{}, {}], llm_calls=[{}],
                evidence=[dict(seq=1, tool="finance", raw_excerpt="原文", facts=[])])


@pytest.mark.parametrize("event", ["meta", "run_detached", "done"])
def test_public_cookie_and_sse(event):
    ids = identity()
    row = dict(question="题目", client_request_id="abc")

    def handle(request):
        if request.url.path.endswith("/register"):
            return httpx.Response(200, headers={"set-cookie": "session=123; Path=/"},
                                  json={"tenant": {"id": ids["tenant_id"]}, "user": {"id": ids["user_id"]}})
        assert request.headers["cookie"] == "session=123"
        assert json.loads(request.content) == {"message": "题目", "client_request_id": "abc"}
        return httpx.Response(200, text=f"event: {event}\ndata: {json.dumps(ids)}\n\n")

    async def run():
        async with httpx.AsyncClient(base_url=live.API, transport=httpx.MockTransport(handle)) as client:
            await live.register(client, row)
            await live.stream_chat(client, row, dict(message=row["question"], client_request_id="abc"), True)

    asyncio.run(run())
    assert all(row[k] == v for k, v in ids.items())
    assert "password" not in row


class Connection:
    def __init__(self, run):
        self.run = run
        self.calls = []

    def transaction(self):
        return nullcontext()

    def execute(self, sql, params):
        self.calls.append((sql, params))
        return self

    def fetchone(self):
        return self.run

    def fetchall(self):
        return []


def test_snapshot_keeps_result_status_and_scope():
    row = sample()
    conn = Connection(dict(row, run_status="done", status="done", answer_quality="partial"))
    assert live.snapshot(conn, row)
    assert row["status"] == "done" and row["answer_quality"] == "partial"
    scope = (row["tenant_id"], row["user_id"])
    assert conn.calls[0][1] == scope
    for sql, params in conn.calls[1:]:
        assert params[:3] == (*scope, row["message_id"])
        if "tool_calls" in sql or "llm_calls" in sql:
            assert params[3] == row["request_id"]


@pytest.mark.parametrize("key", ["question", "run_id", "conversation_id", "request_id"])
def test_snapshot_rejects_mismatch(key):
    row = sample()
    conn = Connection(dict(row, run_status="done", **{key: "other"}))
    with pytest.raises(ValueError, match="run_mismatch"):
        live.snapshot(conn, row)
    assert len(conn.calls) == 2


@pytest.mark.parametrize("status", ["queued", "running", "done"])
def test_wait_until_result_visible(status):
    row = sample()
    conn = Connection(dict(row, run_status=status, status=None))
    assert not live.snapshot(conn, row)
    assert len(conn.calls) == 2



@pytest.mark.parametrize("error", [TimeoutError, httpx.HTTPStatusError])
def test_failed_request_not_retried_or_logged(monkeypatch, error):
    calls = []

    async def fail(client, row):
        calls.append(1)
        if error is TimeoutError:
            raise TimeoutError("sensitive")
        request = httpx.Request("POST", live.API + "auth/register")
        httpx.Response(500, request=request, text="sensitive").raise_for_status()

    monkeypatch.setattr(live, "register", fail)
    monkeypatch.setattr(live, "local_agent_db", lambda: nullcontext(Connection(None)))

    async def run():
        return [r async for r in driver.chat([dict(question="q")])]

    row, = asyncio.run(run())
    assert calls == [1] and row["status"] == "error"
    assert row["error_code"] == error.__name__
    assert "sensitive" not in str(row)

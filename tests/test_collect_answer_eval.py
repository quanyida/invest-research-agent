import asyncio
import json
from contextlib import nullcontext
from uuid import uuid4

import httpx
import pytest

from scripts.eval_cases import collect_answer_eval as live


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
            await live.submit(client, row)

    asyncio.run(run())
    assert all(row[k] == v for k, v in ids.items())
    assert "password" not in row


def test_agent_identity_isolation(monkeypatch):
    monkeypatch.setenv("AGENT_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr(live, "load_dotenv", lambda _: None)
    seen = []

    def handle(request):
        body = json.loads(request.content)
        assert request.url.host == "127.0.0.1" and request.url.port == 8001
        assert request.headers["X-Internal-Token"] == "test-only"
        assert body["request_id"] == request.headers["Idempotency-Key"]
        assert body["tenant_id"] == request.headers["X-Tenant-Id"]
        assert body["user_id"] == request.headers["X-User-Id"]
        seen.append(body)
        return httpx.Response(200, json={"message_id": body["message_id"]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            for _ in range(2):
                row = dict(question="题目", client_request_id=str(uuid4()))
                await live.submit_agent(client, row)
                assert "test-only" not in live.encode(row)

    asyncio.run(run())
    assert all(seen[0][k] != seen[1][k] for k in identity())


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
    conn = Connection(dict(row, run_status="done", status="degraded"))
    assert live.snapshot(conn, row)
    assert row["status"] == "degraded"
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


def test_timeout_no_resubmit(monkeypatch):
    calls = []

    async def slow(client, row):
        calls.append(row["id"])
        await asyncio.sleep(20)

    monkeypatch.setattr(live, "submit", slow)
    monkeypatch.setattr(live, "local_agent_db", lambda: nullcontext(Connection(None)))
    row = asyncio.run(live.collect(sample(), 0.05, "api"))
    assert calls == ["Q01"] and row["status"] == "timeout"


def test_offline_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "local_agent_db", lambda: pytest.fail("database access"))
    monkeypatch.setattr(live.httpx, "AsyncClient", lambda **kw: pytest.fail("HTTP access"))
    good = sample()
    partial = dict(sample(), id="Q02", status="degraded", degraded_reason="digest")
    empty = dict(sample(), id="Q03", evidence=[])
    failed = dict(id="Q04", question="失败", status="error", mode="api", wall_ms=3, error_code="http_500")
    frozen = tmp_path / "frozen.jsonl"
    frozen.write_text("".join(map(live.encode, [good, partial, empty, failed])), "utf8")
    out = tmp_path / "report"
    args = ["--replay", str(frozen), "--out", str(out)]
    assert live.main(args) == 1
    report = json.loads((out / "summary.json").read_text("utf8"))
    assert (report["captured"], report["with_evidence"], report["missing_usage"]) == (2, 1, 1)
    assert report["results"][1]["error"] == "digest"
    assert report["results"][0]["tools"] == 1 and report["results"][0]["tool_rows"] == 2
    answer = live.read_rows(out / "answers.jsonl")["Q01"]
    assert answer["facts"] == []
    assert answer["evidence"][0]["raw_excerpt"] == "原文"
    assert answer["evidence"][0]["citation_id"] == "E1-1"
    assert report["results"][0]["unresolved"] == []
    assert report["results"][2]["unresolved"] == ["E1-1"]
    assert live.read_rows(out / "runs.jsonl")["Q01"]["tenant_id"] == good["tenant_id"]
    with pytest.raises(FileExistsError):
        live.main(args)
    with pytest.raises(SystemExit):
        live.main(args + ["--only", "Q01,Q01"])
    assert live.main(["--replay", str(frozen), "--only", "Q01", "--out", str(tmp_path / "one")]) == 0


def test_live_batch_retains_failed_case(tmp_path, monkeypatch):
    async def exercise(case, timeout, mode):
        assert mode == "api" and timeout == 240
        if case["id"] == "Q01":
            return sample()
        return dict(case, mode=mode, status="error", error_code="register_http_500", wall_ms=50)

    monkeypatch.setattr(live, "collect", exercise)
    out = tmp_path / "batch"
    assert live.main(["--live", "api", "--only", "Q01,Q02", "--out", str(out)]) == 1
    assert len(live.read_rows(out / "frozen.jsonl")) == 2
    assert list(live.read_rows(out / "answers.jsonl")) == ["Q01"]
    assert "register_http_500" in (out / "report.md").read_text("utf8")


def test_structured_evidence_export():
    row = sample()
    row["evidence"][0].update(facts=[{"fact_id": "E1-3", "value": "99"}], period_end="2025-12-31",
                              data_as_of=None, source_published_at=None)
    fact = live.answer_record(row)["facts"][0]
    assert fact["source"] == "finance#1"
    assert fact["as_of"] == "2025-12-31"
    assert fact["value"] == "99"


def test_http_error_no_response_body_in_output(monkeypatch):
    async def fail(client, row):
        request = httpx.Request("POST", live.API + "auth/register")
        httpx.Response(500, request=request, text="sensitive").raise_for_status()

    monkeypatch.setattr(live, "submit", fail)
    monkeypatch.setattr(live, "local_agent_db", lambda: nullcontext(Connection(None)))
    row = asyncio.run(live.collect(sample(), 1, "api"))
    assert row["error_code"] == "register_http_500"
    assert "sensitive" not in live.encode(row)

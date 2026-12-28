"""RunCompleted contracts and opt-in tests against disposable PostgreSQL."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from contextlib import contextmanager
from unittest.mock import AsyncMock
import os
import uuid

import httpx
import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from agent_service.application import run_completed
from agent_service.core.config import get_settings
from agent_service.infrastructure.database import handoff_store
from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope
from agent_service.infrastructure.events import outbox
from agent_service.infrastructure.events.persist import RunFenced, persist_turn
from agent_service.worker.background import BackgroundWorkerSupervisor

pg = pytest.mark.skipif(os.environ.get("REQ007_TEST_POSTGRES") != "1",
                        reason="requires disposable PostgreSQL with migrations")
pytestmark = pytest.mark.filterwarnings("ignore:.*get_event_loop.*:DeprecationWarning")


def seed(status="done", *, fence=False, persist=True, scope=None, row=None, turn=11):
    keys = ("run_id", "tenant_id", "user_id", "conversation_id", "message_id", "request_id")
    ids = dict(zip(keys, (uuid.uuid4() for _ in keys)))
    ids.update(scope or {})
    if row is not None:
        ids.update(message_id=uuid.UUID(row["message_id"]), request_id=uuid.UUID(row["request_id"]))
    with agent_tenant_scope(ids["tenant_id"], ids["user_id"]) as db:
        db.execute(text("""
            insert into chat_runs(id,tenant_id,user_id,conversation_id,message_id,request_id,
                run_type,status,worker_id,attempt,turn)
            values (:run_id,:tenant_id,:user_id,:conversation_id,:message_id,:request_id,
                    'chat','running','current',2,:turn)
        """), {**ids, 'turn': turn})
    args = {**ids, "question": "private question", "answer": "private answer", "status": status,
            "meta": {}, "evidences": [], "tool_audits": [], "llm_audits": [],
            "usage": {}, "worker_id": "old" if fence else "current", "attempt": 2}
    if persist:
        assert persist_turn(**args)
    return args


def event_row(run_id):
    with agent_session_scope() as db:
        row = db.execute(text("select * from outbox_events where run_id=:r"), {"r": run_id}).mappings().first()
        return dict(row) if row else None


def run_state(args):
    with agent_tenant_scope(args["tenant_id"], args["user_id"]) as db:
        return db.execute(text("""
            select c.status, r.answer from chat_runs c left join run_results r on r.run_id=c.id
            where c.id=:r
        """), {"r": args["run_id"]}).one()


@pg
def test_presentation_and_full_mcp_response_are_saved_separately(clean_outbox):
    import json
    import time
    from types import SimpleNamespace
    from agent_service.agents.evidence_collector import EvidenceCollector, public_evidence_payload
    from agent_service.infrastructure.queue.run_queue import read_evidence_for_messages
    from agent_service.tools.mcp.middleware import MCPGovernance
    from api_service.api.routes.conversations import _evidence_payload

    args = seed(persist=False)
    scope = tuple(args[key] for key in ("tenant_id", "user_id", "conversation_id"))
    c = EvidenceCollector(11, args["run_id"], source_scope=scope)
    raw = json.dumps({"name": "demo", "total_rows": 100, "rows": [
        {"label": f"row-{i}", "value": "x" * 75} for i in range(100)
    ]})
    MCPGovernance(SimpleNamespace(collector=c))._result(
        "mcp__aktools__get_data", {"server": "aktools", "tool": "get_data", "result_policy": "aktools"},
        {"name": "demo"}, raw, 1400, time.monotonic())
    args.update(evidences=c.public_evidences(), tool_audits=c.audits())
    assert persist_turn(**args)
    with agent_tenant_scope(args["tenant_id"], args["user_id"]) as db:
        archived = db.execute(text(
            "select payload->>'source_raw_json' from evidence where message_id=:m"
        ), {"m": args["message_id"]}).scalar_one()
    assert archived == raw and len(json.loads(archived)["rows"]) == 100
    saved, = read_evidence_for_messages(args["tenant_id"], args["user_id"], [args["message_id"]])
    live = public_evidence_payload(args["evidences"][0])
    history = _evidence_payload(saved, turn=11)
    assert "source_raw_json" not in saved["payload"] and "source_raw_json" not in live
    assert live["presentation"] == history["presentation"]
    assert history["citation_id"] == "E11-1"
    assert history["presentation"]["displayed_rows"] == 20
    assert history["presentation"]["truncated"] and live["presentation"]["total_rows"] == 100


@pg
def test_exact_evidence_reuse_persists_one_fragment_and_both_tool_audits(clean_outbox):
    from agent_service.agents.evidence_collector import EvidenceCollector, ToolOutcome
    from agent_service.infrastructure.queue.run_queue import read_evidence_for_messages
    from api_service.api.routes.conversations import _evidence_payload

    args = seed(persist=False)
    collector = EvidenceCollector(11, args["run_id"], source_scope=tuple(
        args[key] for key in ("tenant_id", "user_id", "conversation_id")
    ))
    fragment = {
        "source_document_url": "https://example.org/report.pdf",
        "source_url": "https://example.org/report.pdf#page=10",
        "source_document_title": "Report.pdf", "source_title": "Report.pdf, page 10",
        "file_sha256": "a" * 64, "file_version": 1,
        "file_location": {"page": 10, "section": 10}, "raw_text": "Exact same fragment",
    }
    for tool, ms in (("grep", 10), ("read_file", 20)):
        collector.add_outcome(tool, {"file_id": "fixture"}, ToolOutcome(
            "ok", fragment, None, ms, False, "", ["file_workspace"],
        ), channel="web")
    args.update(answer="原文在第十页[E11-1]。", evidences=collector.public_evidences(),
                tool_audits=collector.audits())
    assert persist_turn(**args)
    historical = read_evidence_for_messages(args["tenant_id"], args["user_id"], [args["message_id"]])
    row, = historical
    history = _evidence_payload(row, 11)
    assert history["source_id"] == args["evidences"][0]["source_id"]
    assert history["citation_id"] == "E11-1" and history["file_location"]["page"] == 10
    with agent_tenant_scope(args["tenant_id"], args["user_id"]) as db:
        steps = db.execute(text(
            "select step, tool, latency_ms, parent_id is null as primary_call "
            "from tool_calls where request_id=:request order by step, primary_call desc"
        ), {"request": args["request_id"]}).all()
    assert steps == [(1, "grep", 10, True), (1, "grep", 0, False),
                     (2, "read_file", 20, True), (2, "read_file", 0, False)]


@pg
def test_calculation_receipt_is_fenced_and_replayed_from_history(clean_outbox):
    from agent_service.agents.calculation_receipt import AtomicInputs, create_receipt, verify_receipt
    from agent_service.infrastructure.queue.run_queue import read_evidence_for_messages
    from api_service.api.routes.conversations import _evidence_payload
    import json

    for outcome in ("stale", "failed", "tampered", "done"):
        args = seed(persist=False, fence=outcome == "stale")
        run_id = args["run_id"]
        tool = "mcp__aktools__get_data"
        payload = {"name": "index_zh_daily_sina", "rows": [
            {"date": "2026-12-24T00:00:00.000", "close": 3583.724},
            {"date": "2026-12-25T00:00:00.000", "close": 3557.737},
        ]}
        audits = [{"step": 1, "tool": tool, "status": "ok",
                   "args": {"name": payload["name"], "params": {"symbol": "sh000001"}}}]
        raw = {"id": "E11-1", "seq": 1, "tool": tool, "source_tool": tool, "run_id": str(run_id),
               "source_title": "AKTools 指数日线", "channel": "web", "raw_text": json.dumps(payload)}
        receipt = create_receipt(AtomicInputs(run_id, [raw], audits), "subtract", [
            {"evidence_id": "E11-1", "period": "2026-12-25"},
            {"evidence_id": "E11-1", "period": "2026-12-24"},
        ])
        if outcome == "tampered":
            receipt["output"] = "999"
        derived = {"id": "E11-2", "seq": 2, "run_id": str(run_id), "tool": "calculate_evidence",
                   "source_tool": "calculate_evidence", "channel": "calculation",
                   "evidence_type": "calculation_receipt", "calculation_receipt": receipt}
        args.update(evidences=[raw, derived], tool_audits=audits, status="failed" if outcome == "failed" else "done")
        if outcome == "stale":
            with pytest.raises(RunFenced):
                persist_turn(**args)
        else:
            assert persist_turn(**args)

        stored = read_evidence_for_messages(args["tenant_id"], args["user_id"], [args["message_id"]])
        declared = [_evidence_payload(row, turn=11) for row in stored]
        receipts = [row for row in declared if row.get("evidence_type") == "calculation_receipt"]
        if outcome == "tampered":
            assert not receipts and event_row(run_id)["event_type"] == "RunCompleted"
        elif outcome != "done":
            assert not receipts and event_row(run_id) is None
            if outcome == "stale":
                assert not stored
        else:
            [returned] = receipts
            assert returned["citation_id"] == "E11-2"
            assert returned["calculation_receipt"] == receipt and receipt["output"] == "-25.987"
            assert verify_receipt(returned["calculation_receipt"], AtomicInputs(run_id, declared))
            assert event_row(run_id)["event_type"] == "RunCompleted"
            assert read_evidence_for_messages(uuid.uuid4(), uuid.uuid4(), [args["message_id"]]) == []


def expire(event, col):
    # Only test-owned, validated columns are used here.
    assert col in ("lease_until", "available_at")
    with agent_session_scope() as db:
        db.execute(text(f"update outbox_events set {col}=now()-interval '1 second' where event_id=:id"),
                   {"id": event["event_id"]})


@pytest.fixture
def clean_outbox():
    def clear():
        with agent_session_scope() as db:
            db.execute(text("delete from event_consumptions"))
            db.execute(text("delete from outbox_events"))
    clear()
    yield
    clear()


@pg
def test_success_fence_failure_and_replay(clean_outbox):
    args = seed()
    event = event_row(args["run_id"])
    assert event["event_type"] == "RunCompleted" and event["payload_version"] == 1
    assert (event["status"], event["run_type"], event["turn"]) == ("pending", "chat", 11)
    assert event["request_id"] == args["request_id"]
    assert "private" not in str(event)
    assert run_state(args) == ("done", "private answer")
    with pytest.raises(RunFenced):
        persist_turn(**args)
    assert event_row(args["run_id"])["event_id"] == event["event_id"]

    for status in ("cancelled", "failed"):
        bad = seed(status)
        assert run_state(bad)[0] == status and event_row(bad["run_id"]) is None
    stale = seed(fence=True, persist=False)
    with pytest.raises(RunFenced):
        persist_turn(**stale)
    assert run_state(stale) == ("running", None) and event_row(stale["run_id"]) is None


@pg
def test_outbox_write_failure_rolls_back_run_and_result(clean_outbox):
    args = seed(persist=False)
    # Test an actual DB error without leaving a trigger or table behind.
    with agent_session_scope() as db:
        db.execute(text("""alter table outbox_events add constraint reject_test_event
            check (event_type <> 'RunCompleted')"""))
    try:
        with pytest.raises(Exception, match="reject_test_event"):
            persist_turn(**args)
        assert run_state(args) == ("running", None)
        assert event_row(args["run_id"]) is None
    finally:
        with agent_session_scope() as db:
            db.execute(text("alter table outbox_events drop constraint reject_test_event"))


@pg
def test_parallel_claims_and_fenced_takeover(clean_outbox):
    args = seed()
    with ThreadPoolExecutor(max_workers=5) as pool:
        first, = [e for e in pool.map(lambda _: outbox.claim(), range(5)) if e is not None]
    assert outbox.renew(first)
    assert event_row(args["run_id"])["lease_until"] > first["lease_until"]
    expire(first, "lease_until")
    assert not outbox.renew(first)  # Expiry alone already loses authority.
    assert not outbox.record_consumption(first, "summary")
    second = outbox.claim()
    assert second["event_id"] == first["event_id"]
    assert second["claim_token"] != first["claim_token"] and second["attempts"] == 2
    assert not outbox.record_consumption(first, "summary")
    assert not outbox.finish(first)
    assert not outbox.renew(first)
    assert outbox.renew(second)
    assert outbox.finish(second)
    assert event_row(args["run_id"])["status"] == "published"


@pg
def test_exhausted_worker_crash_is_marked_failed(clean_outbox):
    args = seed()
    for n in range(1, outbox.MAX_ATTEMPTS + 1):
        event = outbox.claim()
        assert event["attempts"] == n
        expire(event, "lease_until")
    assert outbox.claim() is None
    assert event_row(args["run_id"])["status"] == "failed"


def fixture_handoff(db, args):
    handoff_store.save(db, {**handoff_store.scope_of(args), "summary_text": "seed",
        "covered_through_turn": 1, "covered_through_message_id": args["message_id"],
        "source_digest": "test", "model": "fixture", "token_count": 1}, version=0)


@pg
def test_receipt_rolls_back_with_local_job_and_is_idempotent(clean_outbox):
    args = seed()
    event = outbox.claim()
    def apply(db):
        fixture_handoff(db, args)
    def broken(db):
        apply(db)
        raise ValueError("failed after creating job")
    with pytest.raises(ValueError, match="failed after"):
        outbox.record_consumption(event, "summary", broken)
    assert not outbox.consumed(event, "summary")
    assert outbox.record_consumption(event, "summary", apply)
    assert outbox.record_consumption(event, "summary", broken)
    assert outbox.consumed(event, "summary")
    assert handoff_store.load(handoff_store.scope_of(args))["version"] == 1


@pytest.fixture
def shared_policy(monkeypatch):
    # Exercise the real RETURNING/current_setting SQL. Inject transaction-local
    # DB settings to avoid changing the test cluster's connection defaults.
    def set_policy(*, memory=True):
        @contextmanager
        def scope():
            with agent_session_scope() as db:
                db.execute(text("""
                    select set_config('app.outbox_memory_enabled', :memory, true)
                """), {"memory": str(memory).lower()})
                yield db
        monkeypatch.setattr(outbox, "agent_session_scope", scope)
    return set_policy


@pg
@pytest.mark.asyncio
async def test_memory_http_error_does_not_undo_run_or_create_summary(clean_outbox, monkeypatch, shared_policy):
    args = seed()
    event = event_row(args["run_id"])
    settings = replace(get_settings(), memory_service_url="http://fixture.invalid",
                       context_handoff_enabled=False)
    posted = []
    async def http(self, path, *, json):
        assert path == "/turns"
        posted.append(json)
        return httpx.Response(503 if len(posted) == 1 else 200,
            request=httpx.Request("POST", "http://fixture.invalid/turns"), json={"job_id": 123})
    monkeypatch.setattr(httpx.AsyncClient, "post", http)
    assert await run_completed.dispatch_one(settings)
    assert run_state(args) == ("done", "private answer")
    assert not outbox.consumed(event, "summary") and not outbox.consumed(event, "memory")
    assert event_row(args["run_id"])["status"] == "retry"
    expire(event, "available_at")
    assert await run_completed.dispatch_one(settings)
    assert event_row(args["run_id"])["status"] == "published"
    assert posted[0] == posted[1]
    assert posted[0]["request_id"] == str(args["request_id"])
    assert set(posted[0]) == {"request_id", "tenant_id", "user_id", "conversation_id", "turn"}


@pg
def test_postgres_notifies_after_successful_transaction(clean_outbox):
    addr = make_url(get_settings().agent_database_url).set(drivername="postgresql")
    with psycopg.connect(addr.render_as_string(hide_password=False), autocommit=True) as conn:
        conn.execute("listen agent_outbox")
        seed("cancelled")
        assert list(conn.notifies(timeout=0.05, stop_after=1)) == []
        seed()
        notify, = conn.notifies(timeout=1, stop_after=1)
        assert (notify.channel, notify.payload) == ("agent_outbox", "")


@pg
@pytest.mark.asyncio
async def test_polling_recovers_without_listener_and_with_two_dispatchers(clean_outbox, monkeypatch, shared_policy):
    shared_policy(memory=False)
    settings = replace(get_settings(), memory_service_url="", context_handoff_enabled=False,
                       event_listen_enabled=False)
    monkeypatch.setattr(run_completed, "POLL_SECONDS", 0.03)
    stop = asyncio.Event()
    # Start both replicas before inserting, exercising the polling wake path.
    async with asyncio.TaskGroup() as group:
        for _ in range(2):
            group.create_task(run_completed.outbox_loop(settings, stop))
        try:
            args = [await asyncio.to_thread(seed) for _ in range(8)]
            async with asyncio.timeout(5):
                for r in args:
                    while (await asyncio.to_thread(event_row, r["run_id"]))["status"] != "published":
                        await asyncio.sleep(0.02)
            assert all(event_row(r["run_id"])["attempts"] == 1 for r in args)
        finally:
            stop.set()


@pytest.mark.asyncio
async def test_background_worker_lifecycle():
    count = 0
    started = asyncio.Event()
    finished = asyncio.Event()
    async def worker(stop):
        nonlocal count
        count += 1
        started.set()
        await stop.wait()
        finished.set()

    supervisor = BackgroundWorkerSupervisor()
    supervisor.register("summary", worker)
    await supervisor.start()
    await supervisor.start()
    await asyncio.wait_for(started.wait(), timeout=1)
    await supervisor.stop()
    assert count == 1 and finished.is_set()


@pg
@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "codes"), [
    ({"memory_service_enabled": False, "context_handoff_enabled": False},
     "memory:ReplicaDisabled"),
    ({"memory_service_url": "", "llm_api_key": ""},
     "memory:Missing_MEMORY_SERVICE_URL"),
    ({"memory_service_url": "not-a-url", "agent_internal_token": ""},
     "memory:Invalid_MEMORY_SERVICE_URL"),
])
async def test_bad_replica_does_not_ack_or_exhaust_event(clean_outbox, monkeypatch, changes, codes):
    args = seed()
    event = event_row(args["run_id"])
    good = replace(get_settings(), memory_service_url="http://fixture.invalid",
                   llm_api_key="fixture", memory_service_enabled=True, context_handoff_enabled=True)
    memory = AsyncMock()
    monkeypatch.setattr(run_completed, "_submit_memory", memory)
    bad = replace(good, **changes)
    # Even a bad replica claiming repeatedly must leave a recoverable event.
    for _ in range(outbox.MAX_ATTEMPTS + 1):
        assert await run_completed.dispatch_one(bad)
        row = event_row(args["run_id"])
        assert (row["status"], row["last_error"], row["attempts"]) == ("retry", codes, 0)
        assert not outbox.consumed(event, "memory") and not outbox.consumed(event, "summary")
        expire(event, "available_at")
    assert await run_completed.dispatch_one(good)
    assert event_row(args["run_id"])["status"] == "published"
    memory.assert_awaited_once()
    assert not outbox.consumed(event, "summary")


@pg
@pytest.mark.asyncio
async def test_shared_optout_allows_receipts_without_local_config(clean_outbox, monkeypatch, shared_policy):
    shared_policy(memory=False)
    args = seed()
    monkeypatch.setattr(run_completed, "_submit_memory", AsyncMock(side_effect=AssertionError))
    settings = replace(get_settings(), memory_service_url="", llm_api_key="",
                       memory_service_enabled=False, context_handoff_enabled=False)
    assert await run_completed.dispatch_one(settings)
    event = event_row(args["run_id"])
    assert (event["status"], event["last_error"]) == ("published", None)
    assert outbox.consumed(event, "memory") and not outbox.consumed(event, "summary")


@pg
def test_lease_expiry_during_receipt_rolls_back_local_write(clean_outbox):
    args = seed()
    event = outbox.claim()
    def apply(db):
        db.execute(text("update outbox_events set lease_until=clock_timestamp()-interval '1 second' "
                        "where event_id=:id"), {"id": event["event_id"]})
        fixture_handoff(db, args)
    assert not outbox.record_consumption(event, "summary", apply)
    assert not outbox.consumed(event, "summary")
    assert handoff_store.load(handoff_store.scope_of(args)) is None


@pg
@pytest.mark.asyncio
async def test_active_dispatcher_renews_beyond_initial_lease(clean_outbox, monkeypatch, shared_policy):
    monkeypatch.setattr(outbox, "LEASE_SECONDS", 1.2)
    args = seed()
    started, release = asyncio.Event(), asyncio.Event()
    async def slow_memory(*_):
        started.set()
        await release.wait()
    monkeypatch.setattr(run_completed, "_submit_memory", slow_memory)
    settings = replace(get_settings(), memory_service_url="http://fixture.invalid")
    async with asyncio.TaskGroup() as tasks:
        task = tasks.create_task(run_completed.dispatch_one(settings))
        try:
            await asyncio.wait_for(started.wait(), 5)
            first = event_row(args["run_id"])
            await asyncio.sleep(1.35)
            current = event_row(args["run_id"])
            assert current["lease_until"] > first["lease_until"]
            assert current["claim_token"] == first["claim_token"]
            assert await asyncio.to_thread(outbox.claim) is None
        finally:
            release.set()
    assert task.result()
    assert event_row(args["run_id"])["status"] == "published"

@pg
@pytest.mark.asyncio
async def test_taken_over_delivery_is_cancelled_without_finishing_new_claim(
    clean_outbox, monkeypatch, shared_policy,
):
    monkeypatch.setattr(outbox, "LEASE_SECONDS", 1.5)
    args = seed()
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def slow_memory(*_):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(run_completed, "_submit_memory", slow_memory)
    settings = replace(get_settings(), memory_service_url="http://fixture.invalid")
    async with asyncio.TaskGroup() as tasks:
        task = tasks.create_task(run_completed.dispatch_one(settings))
        async with asyncio.timeout(5):
            await started.wait()
            old = event_row(args["run_id"])
            expire(old, "lease_until")
            new = outbox.claim()
            assert new["claim_token"] != old["claim_token"]
            assert await task
            assert cancelled.is_set()
            current = event_row(args["run_id"])
            assert (current["status"], current["claim_token"]) == ("processing", new["claim_token"])
            assert not outbox.consumed(new, "memory") and not outbox.consumed(new, "summary")

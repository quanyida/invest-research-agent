"""RunCompleted contracts and opt-in tests against disposable PostgreSQL."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
import uuid

import httpx
import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from agent_service.application import run_completed
from agent_service.core.config import get_settings
from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope
from agent_service.infrastructure.events import outbox
from agent_service.infrastructure.events.persist import RunFenced, persist_turn
from agent_service.worker.background import BackgroundWorkerSupervisor

pg = pytest.mark.skipif(os.environ.get("REQ007_TEST_POSTGRES") != "1",
                        reason="requires disposable PostgreSQL with migrations")
pytestmark = pytest.mark.filterwarnings("ignore:.*get_event_loop.*:DeprecationWarning")


def seed(status="done", *, fence=False, persist=True):
    keys = ("run_id", "tenant_id", "user_id", "conversation_id", "message_id", "request_id")
    ids = dict(zip(keys, (uuid.uuid4() for _ in keys)))
    with agent_tenant_scope(ids["tenant_id"], ids["user_id"]) as db:
        db.execute(text("""
            insert into chat_runs(id,tenant_id,user_id,conversation_id,message_id,request_id,
                run_type,status,worker_id,attempt,turn)
            values (:run_id,:tenant_id,:user_id,:conversation_id,:message_id,:request_id,
                    'chat','running','current',2,11)
        """), ids)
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
    expire(first, "lease_until")
    second = outbox.claim()
    assert second["event_id"] == first["event_id"]
    assert second["claim_token"] != first["claim_token"] and second["attempts"] == 2
    assert not outbox.record_consumption(first, "summary")
    assert not outbox.finish(first)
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


@pg
def test_receipt_rolls_back_with_local_job_and_is_idempotent(clean_outbox):
    args = seed()
    event = outbox.claim()
    def apply(db):
        db.execute(text("""
            insert into conversation_summary_jobs(tenant_id,user_id,conversation_id)
            values(:tenant_id,:user_id,:conversation_id)
        """), args)
    def broken(db):
        apply(db)
        raise ValueError("failed after creating job")
    with pytest.raises(ValueError, match="failed after"):
        outbox.record_consumption(event, "summary", broken)
    assert not outbox.consumed(event, "summary")
    assert outbox.record_consumption(event, "summary", apply)
    assert outbox.record_consumption(event, "summary", broken)
    assert outbox.consumed(event, "summary")
    with agent_session_scope() as db:
        db.execute(text("delete from conversation_summary_jobs where conversation_id=:c"),
                   {"c": args["conversation_id"]})


@pg
@pytest.mark.asyncio
async def test_memory_http_error_does_not_undo_run_or_replay_summary(clean_outbox, monkeypatch):
    args = seed()
    event = event_row(args["run_id"])
    settings = replace(get_settings(), memory_service_url="http://fixture.invalid",
                       conversation_summary_enabled=False)
    posted = []
    async def http(self, path, *, json):
        assert path == "/turns"
        posted.append(json)
        return httpx.Response(503 if len(posted) == 1 else 200,
            request=httpx.Request("POST", "http://fixture.invalid/turns"), json={"job_id": 123})
    monkeypatch.setattr(httpx.AsyncClient, "post", http)
    assert await run_completed.dispatch_one(settings)
    assert run_state(args) == ("done", "private answer")
    assert outbox.consumed(event, "summary") and not outbox.consumed(event, "memory")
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
async def test_polling_recovers_without_listener_and_with_two_dispatchers(clean_outbox, monkeypatch):
    settings = replace(get_settings(), memory_service_url="", conversation_summary_enabled=False,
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

# -*- coding: utf-8 -*-
"""SSE Gateway 的 NOTIFY 唤醒与轮询兜底契约。

钉住四件事：
  1. ``010_session_events_notify.sql`` 用语句级触发器发 run_id，不带事件正文
  2. LISTEN 只负责唤醒，事件仍然回表读，通知丢失/重复不影响完整性
  3. Gateway 在通知可用时等待唤醒，不可用时退回低频轮询
  4. 断线重连失败不向外抛异常，SSE 流继续走轮询
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_service.sse import gateway, listener

ROOT = Path(__file__).resolve().parents[1]
TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")

def _settings(**overrides):
    base = dict(
        event_tail_timeout_seconds=600.0,
        event_poll_seconds=0.0,
        event_poll_fallback_seconds=0.5,
        event_listen_enabled=True,
        event_listen_reconnect_seconds=0.2,
    )
    base.update(overrides)
    return SimpleNamespace(**base)

# ---------- 迁移 ----------

def test_notify_migration_uses_statement_trigger_with_run_id_only():
    sql = (
        ROOT / "infra" / "sql" / "agent" / "010_session_events_notify.sql"
    ).read_text(encoding="utf-8-sig")

    assert "pg_notify('run_events'" in sql
    assert "s.run_id::text" in sql
    assert "after insert on session_events" in sql.lower()
    assert "for each statement" in sql.lower()
    assert "referencing new table as new_rows" in sql.lower()
    # 通知里不能带事件正文：payload 只有 run_id。
    assert "data" not in sql.split("create or replace function", 1)[1].split(
        "create trigger", 1
    )[0]

def test_notify_migration_is_rerunnable():
    sql = (
        ROOT / "infra" / "sql" / "agent" / "010_session_events_notify.sql"
    ).read_text(encoding="utf-8-sig")
    assert "create or replace function" in sql.lower()
    assert "drop trigger if exists session_events_notify" in sql.lower()

# ---------- DSN ----------

def test_dsn_from_url_strips_driver_suffix():
    dsn = listener.dsn_from_url(
        "postgresql+psycopg://invest_agent:secret@127.0.0.1:55432/invest_agent"
    )
    assert dsn.startswith("postgresql://invest_agent:secret@127.0.0.1:55432/invest_agent")

def test_dsn_rejects_non_postgres():
    with pytest.raises(ValueError):
        listener.dsn_from_url("sqlite:///tmp/test.db")

# ---------- Listener ----------

def test_listener_buffers_notification_before_waiter():
    events = listener.RunEventListener("postgresql://x", reconnect_seconds=0.2)
    events._deliver("run-a")

    async def run() -> bool:
        return await events.wait("run-a", 0.05)

    assert asyncio.run(run()) is True
    # 消费后不重复命中，超时返回 False。
    assert asyncio.run(events.wait("run-a", 0.01)) is False

def test_listener_wakes_registered_waiter():
    events = listener.RunEventListener("postgresql://x", reconnect_seconds=0.2)

    async def run() -> bool:
        task = asyncio.create_task(events.wait("run-b", 1.0))
        await asyncio.sleep(0)
        events._deliver("run-b")
        return await task

    assert asyncio.run(run()) is True

def test_listener_wakes_all_waiters_for_same_run():
    """同一 run 的多个 SSE 订阅者都要被一次通知唤醒，不能互相覆盖。"""
    events = listener.RunEventListener("postgresql://x", reconnect_seconds=0.2)

    async def run() -> list[bool]:
        first = asyncio.create_task(events.wait("run-b", 1.0))
        second = asyncio.create_task(events.wait("run-b", 1.0))
        await asyncio.sleep(0)
        assert len(events._waiters["run-b"]) == 2
        events._deliver("run-b")
        return await asyncio.gather(first, second)

    assert asyncio.run(run()) == [True, True]
def test_listener_timeout_returns_false():
    events = listener.RunEventListener("postgresql://x", reconnect_seconds=0.2)

    async def run() -> bool:
        return await events.wait("run-c", 0.01)

    assert asyncio.run(run()) is False

def test_ensure_listener_disabled_by_config(monkeypatch):
    monkeypatch.setattr(
        listener, "get_settings", lambda: _settings(event_listen_enabled=False)
    )
    assert listener.ensure_listener() is None

# ---------- Gateway ----------

def test_tail_uses_notify_then_reads_events(monkeypatch):
    """通知唤醒后照常回表；delta 和 done 的字节内容不变。"""
    rows: list[dict] = []
    waits = {"n": 0}

    def read_events(_tenant, _user, _run, after):
        return [row for row in rows if row["id"] > after]

    class Notifier:
        async def wait(self, _run_id, _timeout):
            waits["n"] += 1
            if waits["n"] == 1:
                rows.append({"id": 1, "event": "delta", "data": {"text": "a"}})
            elif waits["n"] == 2:
                rows.append({"id": 2, "event": "done", "data": {"status": "ok"}})
            return True

    monkeypatch.setattr(gateway.run_queue, "read_events_by_run", read_events)
    monkeypatch.setattr(gateway.run_queue, "run_state", lambda *a, **k: "running")
    monkeypatch.setattr(gateway, "get_settings", lambda: _settings())
    monkeypatch.setattr(gateway.event_listener, "ensure_listener", lambda: Notifier())

    async def run() -> list[str]:
        return [chunk async for chunk in gateway._tail_run(TENANT, USER, RUN, 0)]

    chunks = asyncio.run(run())
    assert len(chunks) == 2
    assert chunks[0].startswith("id: 1\nevent: delta")
    assert '"text":"a"' in chunks[0]
    assert chunks[1].startswith("id: 2\nevent: done")
    assert waits["n"] == 2

def test_tail_falls_back_to_polling_without_listener(monkeypatch):
    rows = [{"id": 1, "event": "done", "data": {"status": "ok"}}]
    sleeps = {"n": 0}
    reads = {"n": 0}

    async def no_sleep(_seconds):
        sleeps["n"] += 1

    def read_events(*_args):
        reads["n"] += 1
        return rows if reads["n"] > 2 else []

    monkeypatch.setattr(gateway.run_queue, "read_events_by_run", read_events)
    monkeypatch.setattr(gateway.run_queue, "run_state", lambda *a, **k: "running")
    monkeypatch.setattr(gateway, "get_settings", lambda: _settings())
    monkeypatch.setattr(gateway.event_listener, "ensure_listener", lambda: None)
    monkeypatch.setattr(
        gateway,
        "asyncio",
        SimpleNamespace(sleep=no_sleep, to_thread=asyncio.to_thread),
    )

    async def run() -> list[str]:
        return [chunk async for chunk in gateway._tail_run(TENANT, USER, RUN, 0)]

    chunks = asyncio.run(run())

    assert sleeps["n"] >= 1, "没有 LISTEN 时必须走轮询 sleep"
    assert chunks and chunks[-1].startswith("id: 1\nevent: done")

def test_tail_survives_listener_failure(monkeypatch):
    """LISTEN 没连上时 wait 只返回 False，事件仍能被读到。"""
    state = {"waits": 0, "reads": 0}

    class BrokenNotifier:
        async def wait(self, _run_id, _timeout):
            state["waits"] += 1
            return False

    def read_events(*_args):
        state["reads"] += 1
        if state["reads"] >= 2:
            return [{"id": 5, "event": "done", "data": {"status": "ok"}}]
        return []

    monkeypatch.setattr(gateway.run_queue, "read_events_by_run", read_events)
    monkeypatch.setattr(gateway.run_queue, "run_state", lambda *a, **k: "running")
    monkeypatch.setattr(gateway, "get_settings", lambda: _settings())
    monkeypatch.setattr(
        gateway.event_listener, "ensure_listener", lambda: BrokenNotifier()
    )

    async def run() -> list[str]:
        return [chunk async for chunk in gateway._tail_run(TENANT, USER, RUN, 0)]

    chunks = asyncio.run(run())
    assert state["waits"] >= 1
    assert chunks[-1].startswith("id: 5\nevent: done")

def test_tail_synthesizes_done_when_state_terminal(monkeypatch):
    monkeypatch.setattr(gateway.run_queue, "read_events_by_run", lambda *a: [])
    monkeypatch.setattr(gateway.run_queue, "run_state", lambda *a, **k: "failed")
    monkeypatch.setattr(gateway, "get_settings", lambda: _settings())
    monkeypatch.setattr(gateway.event_listener, "ensure_listener", lambda: None)

    async def run() -> list[str]:
        return [chunk async for chunk in gateway._tail_run(TENANT, USER, RUN, 0)]

    chunks = asyncio.run(run())
    assert len(chunks) == 1
    assert chunks[0].startswith("event: done")
    assert '"status":"failed"' in chunks[0]
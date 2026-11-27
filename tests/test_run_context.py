# -*- coding: utf-8 -*-
"""阶段 2 增量 B：本轮问题/轮次随 run 落库，Worker 不再回查 messages。"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

from app.agent import run_queue as queue_mod
from app.agent import run_worker

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")

class _Mappings:
    def __init__(self, rows):
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)

class _Result:
    def __init__(self, rows=None, rowcount=1):
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def mappings(self):
        return _Mappings(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0]["id"] if self._rows else None

class _FakeSession:
    def __init__(self, results=None, rowcount=1):
        self._results = list(results or [])
        self._rowcount = rowcount
        self.calls: list[tuple[str, dict]] = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        if self._results:
            return self._results.pop(0)
        return _Result(rowcount=self._rowcount)

def _scope(fake: _FakeSession):
    @contextmanager
    def scope(tenant_id, user_id):
        yield fake

    return scope

def _ticket(attempt: int = 1) -> queue_mod.QueueTicket:
    return queue_mod.QueueTicket(
        run_id=RUN,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        attempt=attempt,
        worker_id="worker-1",
        run_type="chat",
    )

def read_queries(fake: _FakeSession) -> list[str]:
    return [
        sql.lower()
        for sql, _ in fake.calls
        if sql.lower().lstrip().startswith("select")
    ]

def test_enqueue_persists_question_and_turn():
    fake = _FakeSession(rowcount=1)
    result = queue_mod.enqueue(
        fake,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        run_type="chat",
        run_id=RUN,
        question="英伟达最近财报怎么看？",
        turn=3,
    )

    assert result == RUN
    sql, params = fake.calls[0]
    assert "insert into chat_runs" in sql
    assert "question" in sql and "turn" in sql
    assert params["question"] == "英伟达最近财报怎么看？"
    assert params["turn"] == 3
    assert params["run_id" if "run_id" in params else "id"] == str(RUN)

def test_enqueue_without_context_leaves_null():
    fake = _FakeSession(rowcount=1)
    queue_mod.enqueue(
        fake,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        run_type="research",
    )
    _, params = fake.calls[0]
    assert params["question"] is None
    assert params["turn"] is None

def test_load_chat_run_reads_run_context_only(monkeypatch):
    fake = _FakeSession(results=[_Result([{"question": "毛利率呢？", "turn": 4}])])
    monkeypatch.setattr(run_worker, "tenant_scope", _scope(fake))

    run = run_worker.load_chat_run(_ticket(), SimpleNamespace())

    assert run is not None
    assert run.question == "毛利率呢？"
    assert run.turn == 4
    assert run.history == []
    assert all("messages" not in sql for sql in read_queries(fake))
    assert "from chat_runs" in read_queries(fake)[0]

def test_load_chat_run_returns_none_without_question(monkeypatch):
    fake = _FakeSession(results=[_Result([{"question": None, "turn": 1}])])
    monkeypatch.setattr(run_worker, "tenant_scope", _scope(fake))

    assert run_worker.load_chat_run(_ticket(), SimpleNamespace()) is None

def test_load_chat_run_returns_none_when_run_missing(monkeypatch):
    fake = _FakeSession(results=[_Result([])])
    monkeypatch.setattr(run_worker, "tenant_scope", _scope(fake))

    assert run_worker.load_chat_run(_ticket(), SimpleNamespace()) is None

def test_load_chat_run_marks_running_without_full_message_load(monkeypatch):
    fake = _FakeSession(results=[_Result([{"question": "继续", "turn": 2}])])
    monkeypatch.setattr(run_worker, "tenant_scope", _scope(fake))

    run_worker.load_chat_run(_ticket(attempt=1), SimpleNamespace())

    updates = [sql.lower() for sql, _ in fake.calls if "update messages" in sql.lower()]
    assert len(updates) == 1
    assert "content = ''" not in updates[0]

def test_load_chat_run_clears_previous_attempt(monkeypatch):
    fake = _FakeSession(results=[_Result([{"question": "继续", "turn": 2}])])
    monkeypatch.setattr(run_worker, "tenant_scope", _scope(fake))

    run_worker.load_chat_run(_ticket(attempt=2), SimpleNamespace())

    updates = [sql.lower() for sql, _ in fake.calls if "update messages" in sql.lower()]
    assert len(updates) == 1
    assert "content = ''" in updates[0]
    assert "meta = '{}'::jsonb" in updates[0]
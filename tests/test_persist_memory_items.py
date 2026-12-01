# -*- coding: utf-8 -*-
"""Phase 4b：本轮完成时把结构化记忆幂等写入 Agent DB。"""
from __future__ import annotations

import json
import uuid
from contextlib import contextmanager

import pytest

from agent_service.infrastructure.events import persist
from agent_service.infrastructure.events.persist import RunFenced

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")


class _Result:
    def __init__(self, rowcount: int = 1) -> None:
        self.rowcount = rowcount

    def first(self):
        return (1,) if self.rowcount else None


class _Nested:
    def __init__(self, fake: "_FakeSession") -> None:
        self.fake = fake

    def __enter__(self):
        self.fake.savepoints += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.fake.nested_errors += 1
        return False


class _FakeSession:
    def __init__(self, run_rowcount: int = 1, fence_ok: bool = True) -> None:
        self.run_rowcount = run_rowcount
        self.fence_ok = fence_ok
        self.executed: list[tuple[str, dict]] = []
        self.added: list[object] = []
        self.savepoints = 0
        self.nested_errors = 0

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def begin_nested(self):
        return _Nested(self)

    def execute(self, stmt, params=None):
        sql = str(stmt)
        self.executed.append((sql, dict(params or {})))
        if "for share" in sql.lower():
            return _Result(1 if self.fence_ok else 0)
        if "update chat_runs" in sql:
            return _Result(self.run_rowcount)
        return _Result(1)


def _scope(fake):
    @contextmanager
    def _ctx(_tenant_id, _user_id):
        yield fake

    return _ctx


def _persist(fake, **over):
    kwargs = dict(
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        question="毛利率怎么样",
        answer="the answer",
        status="done",
        meta={"run_type": "chat"},
        evidences=[],
        tool_audits=[],
        llm_audits=[],
        usage={},
        elapsed_ms=1200,
        run_id=RUN,
        worker_id="worker-a",
        attempt=1,
        memory_epoch=0,
    )
    kwargs.update(over)
    return persist.persist_turn(**kwargs)


def _memory_inserts(fake):
    return [
        params
        for sql, params in fake.executed
        if "insert into conversation_memory_items" in sql
    ]


def test_successful_turn_writes_memory_items(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _state, finalized = _persist(
        fake, answer="## 核心结论\n毛利率同比提升 [E1-1]。\n"
    )

    assert finalized is True
    inserts = _memory_inserts(fake)
    assert len(inserts) == 1
    params = inserts[0]
    assert params["tenant_id"] == str(TENANT)
    assert params["user_id"] == str(USER)
    assert params["conversation_id"] == str(CONV)
    assert params["kind"] == "conclusion"
    assert params["source_message_id"] == str(MESSAGE)
    assert params["source_run_id"] == str(RUN)
    assert params["schema_version"] == 1
    assert len(params["dedupe_key"]) == 64
    assert fake.savepoints == 1

    memory_sql = [
        sql for sql, _ in fake.executed
        if "insert into conversation_memory_items" in sql
    ][0]
    assert "on conflict (conversation_id, dedupe_key)" in memory_sql.lower()


def test_memory_items_are_written_after_run_results(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake, answer="## 结论\n毛利率改善\n")

    sqls = [sql for sql, _ in fake.executed]
    results_at = next(i for i, sql in enumerate(sqls) if "insert into run_results" in sql)
    memory_at = next(
        i for i, sql in enumerate(sqls) if "insert into conversation_memory_items" in sql
    )
    assert memory_at > results_at


def test_fenced_turn_writes_no_memory_items(monkeypatch):
    fake = _FakeSession(run_rowcount=0)
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    with pytest.raises(RunFenced):
        _persist(fake, answer="## 结论\n毛利率改善\n")

    assert _memory_inserts(fake) == []
    assert fake.savepoints == 0


def test_failed_status_skips_memory_items(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake, status="failed", answer="## 结论\n毛利率改善\n")

    assert _memory_inserts(fake) == []
    assert fake.savepoints == 0


def test_answer_without_structure_skips_memory_items(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake, answer="这是一个完整但没有任何标题的回答。")

    assert _memory_inserts(fake) == []
    assert fake.savepoints == 0


def test_memory_failure_does_not_break_turn(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    def boom(*_args, **_kwargs):
        raise RuntimeError("memory db down")

    monkeypatch.setattr(persist, "upsert_items", boom)

    _state, finalized = _persist(fake, answer="## 结论\n毛利率改善\n")

    assert finalized is True
    assert any("insert into run_results" in sql for sql, _ in fake.executed)
    assert fake.nested_errors == 1

def test_epoch_mismatch_skips_memory_items_and_records_reason(monkeypatch):
    fake = _FakeSession(fence_ok=False)
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _state, finalized = _persist(fake, answer="## 结论\n毛利率改善\n")

    assert finalized is True
    assert _memory_inserts(fake) == []
    assert fake.savepoints == 0
    patches = [
        params
        for sql, params in fake.executed
        if "update run_results" in sql and "cast(:patch as jsonb)" in sql
    ]
    assert len(patches) == 1
    patch = json.loads(patches[0]["patch"])
    assert patch["memory_items_skipped_reason"] == "epoch_mismatch"
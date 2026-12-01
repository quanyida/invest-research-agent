# -*- coding: utf-8 -*-
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

from agentscope.state import AgentState

from agent_service.memory import agent_state_store as store_mod
from agent_service.memory.agent_state_store import AgentStateStore, save_state_in_session

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")


class _Mappings:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _Result:
    def __init__(self, row=None, rowcount=1):
        self._row = row
        self.rowcount = rowcount

    def mappings(self):
        return _Mappings(self._row)


class _FakeSession:
    def __init__(self, row=None, rowcount=1):
        self._row = row
        self._rowcount = rowcount
        self.calls = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        return _Result(self._row, self._rowcount)


def _store() -> AgentStateStore:
    return AgentStateStore(SimpleNamespace(agent_state_max_kb=512))


def _payload() -> dict:
    state = AgentState(session_id="origin")
    return {"schema_version": 1, "state": state.model_dump(mode="json")}


def _scope(fake: _FakeSession):
    @contextmanager
    def scope(tenant_id, user_id):
        yield fake

    return scope


def test_load_reads_conversation_memories(monkeypatch):
    fake = _FakeSession(
        row={
            "agent_state": _payload(),
            "agent_state_version": 4,
            "memory_epoch": 7,
        }
    )
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    state, version, epoch = _store().load(TENANT, USER, CONV)

    assert version == 4
    assert epoch == 7
    assert state is not None
    assert state.session_id == str(CONV)
    sql = fake.calls[0][0].lower()
    assert "from conversation_memories" in sql
    assert "memory_epoch" in sql
    assert "from conversations " not in sql


def test_load_returns_none_when_missing(monkeypatch):
    fake = _FakeSession(row=None)
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    assert _store().load(TENANT, USER, CONV) == (None, 0, 0)


def test_load_unreadable_state_fails_closed(monkeypatch):
    fake = _FakeSession(
        row={
            "agent_state": {"schema_version": 999},
            "agent_state_version": 1,
            "memory_epoch": 3,
        }
    )
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    state, version, epoch = _store().load(TENANT, USER, CONV)

    assert state is None
    assert version == 1
    assert epoch == -1


def test_save_upserts_with_version(monkeypatch):
    fake = _FakeSession(rowcount=1)
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    ok = _store().save(TENANT, USER, CONV, _payload(), 4)

    assert ok is True
    sql, params = fake.calls[-1]
    assert "insert into conversation_memories" in sql
    assert "on conflict (conversation_id) do update" in sql
    assert params["version"] == 4
    assert params["next_version"] == 5
    assert params["tenant_id"] == str(TENANT)
    assert params["user_id"] == str(USER)
    assert params["id"] == str(CONV)


def test_save_returns_false_on_version_conflict(monkeypatch):
    fake = _FakeSession(rowcount=0)
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    assert _store().save(TENANT, USER, CONV, _payload(), 4) is False


def test_save_state_in_session_shares_upsert():
    fake = _FakeSession(rowcount=1)

    ok = save_state_in_session(fake, TENANT, USER, CONV, _payload(), 0)

    assert ok is True
    sql, params = fake.calls[-1]
    assert "conversation_memories" in sql
    assert params["next_version"] == 1
def test_save_state_in_session_records_processed_cursor():
    fake = _FakeSession(rowcount=1)
    message_id = uuid.UUID("44444444-4444-4444-4444-444444444444")

    ok = save_state_in_session(
        fake,
        TENANT,
        USER,
        CONV,
        _payload(),
        4,
        processed_message_id=message_id,
    )

    assert ok is True
    _, params = fake.calls[-1]
    assert params["processed_message_id"] == str(message_id)


def test_save_state_in_session_without_cursor_keeps_existing_one():
    fake = _FakeSession(rowcount=1)

    save_state_in_session(fake, TENANT, USER, CONV, _payload(), 0)

    sql, params = fake.calls[-1]
    assert "coalesce(" in sql
    assert params["processed_message_id"] is None
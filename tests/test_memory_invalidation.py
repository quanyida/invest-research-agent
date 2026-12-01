# -*- coding: utf-8 -*-
"""记忆失效与修复：状态标记、DIRTY 拦截、删除通知与幂等保存。"""
from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from agentscope.state import AgentState

from agent_service.agents import agentscope_runtime
from agent_service.api import internal as internal_api
from agent_service.memory import agent_state_store as store_mod
from agent_service.memory.agent_state_store import (
    MEMORY_ACTIVE,
    MEMORY_DEGRADED,
    MEMORY_DIRTY,
    AgentStateStore,
    mark_memory_dirty,
    memory_status,
    memory_usable,
    set_memory_status,
)
from api_service.api.routes import conversations
from api_service.clients.agent_client.client import AgentClient, AgentServiceError
from packages.contracts import MemoryInvalidateRequest, RunCreateRequest

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
TOKEN = "unit-test-token"


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(
        internal_api,
        "get_settings",
        lambda: SimpleNamespace(agent_internal_token=TOKEN),
    )


def _state(status: str | None = None) -> AgentState:
    state = AgentState(session_id="origin")
    if status is not None:
        set_memory_status(state, status, reason="test")
    return state


def _payload(status: str | None = None) -> dict:
    return {"schema_version": 1, "state": _state(status).model_dump(mode="json")}


def test_legacy_state_defaults_active():
    state = AgentState(session_id="s")
    assert memory_status(state) == MEMORY_ACTIVE
    assert memory_usable(state) is True


def test_dirty_state_is_not_usable():
    state = _state(MEMORY_DIRTY)
    assert memory_status(state) == MEMORY_DIRTY
    assert memory_usable(state) is False


def test_unknown_status_rejected_and_active_clears_reason():
    state = AgentState(session_id="s")
    with pytest.raises(ValueError):
        set_memory_status(state, "WHATEVER")

    mark_memory_dirty(state, "deleted")
    assert state.middle_context["agent_memory_status_reason"] == "deleted"

    set_memory_status(state, MEMORY_ACTIVE)
    assert "agent_memory_status_reason" not in state.middle_context


class _Mappings:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _Result:
    def __init__(self, row=None, rowcount=0):
        self._row = row
        self.rowcount = rowcount

    def mappings(self):
        return _Mappings(self._row)


class _Session:
    def __init__(self, row, upsert_rowcount=1):
        self._row = row
        self._upsert_rowcount = upsert_rowcount
        self.calls = []

    def execute(self, stmt, params=None):
        sql = str(stmt)
        self.calls.append((sql, dict(params or {})))
        if "for update" in sql.lower():
            return _Result(self._row, rowcount=0)
        return _Result(row=None, rowcount=self._upsert_rowcount)


def _scope(fake):
    @contextmanager
    def scope(tenant_id, user_id):
        yield fake

    return scope


def _store() -> AgentStateStore:
    return AgentStateStore(SimpleNamespace(agent_state_max_kb=512))


def test_mark_dirty_bumps_version_and_sets_status(monkeypatch):
    fake = _Session({"agent_state": _payload(), "agent_state_version": 4})
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    assert _store().mark_dirty(TENANT, USER, CONV, "conversation_deleted") is True

    assert len(fake.calls) == 3
    select_sql = fake.calls[0][0].lower()
    assert "from conversation_memories" in select_sql
    assert "for update" in select_sql

    upsert_sql, params = fake.calls[1]
    assert "insert into conversation_memories" in upsert_sql.lower()
    assert params["version"] == 4
    assert params["next_version"] == 5
    stored = json.loads(params["state"])
    assert stored["state"]["middle_context"]["agent_memory_status"] == MEMORY_DIRTY

    epoch_sql, epoch_params = fake.calls[2]
    assert "update conversation_memories" in epoch_sql.lower()
    assert "memory_epoch = memory_epoch + 1" in epoch_sql
    assert epoch_params["id"] == str(CONV)


def test_mark_dirty_missing_row_creates_dirty_tombstone(monkeypatch):
    fake = _Session(None)
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    assert _store().mark_dirty(TENANT, USER, CONV, "deleted") is True

    # select -> insert DIRTY tombstone -> bump memory_epoch
    assert len(fake.calls) == 3
    insert_sql, insert_params = fake.calls[1]
    assert "insert into conversation_memories" in insert_sql.lower()
    stored = json.loads(insert_params["state"])
    assert stored["state"]["middle_context"]["agent_memory_status"] == MEMORY_DIRTY
    epoch_sql, epoch_params = fake.calls[2]
    assert "memory_epoch = memory_epoch + 1" in epoch_sql
    assert epoch_params["id"] == str(CONV)


def test_mark_dirty_already_dirty_still_advances_epoch(monkeypatch):
    fake = _Session({"agent_state": _payload(MEMORY_DIRTY), "agent_state_version": 2})
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    assert _store().mark_dirty(TENANT, USER, CONV, "deleted") is True
    assert len(fake.calls) == 2
    assert "memory_epoch = memory_epoch + 1" in fake.calls[1][0]


def test_mark_dirty_unreadable_state_still_advances_epoch(monkeypatch):
    fake = _Session({"agent_state": {"schema_version": 999}, "agent_state_version": 1})
    monkeypatch.setattr(store_mod, "tenant_scope", _scope(fake))

    assert _store().mark_dirty(TENANT, USER, CONV, "deleted") is True
    assert len(fake.calls) == 2
    assert "memory_epoch = memory_epoch + 1" in fake.calls[1][0]


class _Store:
    def serialize(self, state):
        return {"schema_version": 1, "state": state.model_dump(mode="json")}


def _run() -> SimpleNamespace:
    return SimpleNamespace(
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        request_id=REQUEST,
        message_id=MESSAGE,
        question="q",
        run_id=None,
        worker_id=None,
        attempt=None,
        history=[],
    )


def _ctx(turn: int = 3) -> SimpleNamespace:
    return SimpleNamespace(
        turn=turn,
        budget=SimpleNamespace(
            expired=lambda: False,
            elapsed_ms=lambda: 5,
            remaining=lambda: 100.0,
        ),
    )


def _persist(state, *, rebuild_failed, state_version, memory_epoch=0):
    runner = object.__new__(agentscope_runtime.AgentScopeRunner)
    runner.settings = SimpleNamespace(agent_state_save=True, history_turns=1)

    async def roll(*_args, **_kwargs):
        return {}, []

    runner._roll_summary = roll
    agent = SimpleNamespace(state=state)
    return asyncio.run(
        runner._persist(
            _run(),
            _ctx(),
            answer="a",
            status="done",
            meta={"agent_state_rebuild_failed": rebuild_failed},
            evidences=[],
            tool_audits=[],
            llm_audits=[],
            usage={},
            agent=agent,
            state_version=state_version,
            state_store=_Store(),
            memory_epoch=memory_epoch,
        )
    )


def test_successful_persist_restores_active(monkeypatch):
    monkeypatch.setattr(
        agentscope_runtime, "persist_turn", lambda **_kwargs: (True, False)
    )
    state = _state(MEMORY_DEGRADED)

    saved, skipped, _ = _persist(state, rebuild_failed=False, state_version=2)

    assert saved is True
    assert skipped is False
    assert memory_status(state) == MEMORY_ACTIVE


def test_rebuild_failed_persist_stays_non_active(monkeypatch):
    monkeypatch.setattr(
        agentscope_runtime, "persist_turn", lambda **_kwargs: (True, False)
    )
    state = _state(MEMORY_DEGRADED)

    saved, skipped, _ = _persist(state, rebuild_failed=True, state_version=0)

    assert skipped is False
    assert memory_status(state) != MEMORY_ACTIVE


def test_persist_forwards_memory_epoch(monkeypatch):
    seen = {}

    def fake_persist(**kwargs):
        seen.update(kwargs)
        return True, False

    monkeypatch.setattr(agentscope_runtime, "persist_turn", fake_persist)
    state = _state(MEMORY_ACTIVE)

    _persist(
        state,
        rebuild_failed=False,
        state_version=2,
        memory_epoch=7,
    )

    assert seen["memory_epoch"] == 7


def test_memory_invalidate_response_defaults_items_to_zero():
    from packages.contracts import MemoryInvalidateResponse

    response = MemoryInvalidateResponse(agent_state_invalidated=True)

    assert response.agent_state_invalidated is True
    assert response.items_invalidated == 0


def test_invalidate_endpoint_uses_one_transaction(monkeypatch):
    captured = {}
    fake_db = SimpleNamespace(name="agent-db")

    @contextmanager
    def scope(tenant_id, user_id):
        captured["scope"] = (tenant_id, user_id, fake_db)
        yield fake_db

    def _mark(db, tenant_id, user_id, conversation_id, reason):
        captured["mark"] = (db, tenant_id, user_id, conversation_id, reason)
        return True

    def _items(db, conversation_id, reason):
        captured["items"] = (db, conversation_id, reason)
        return 2

    monkeypatch.setattr(internal_api, "tenant_scope", scope)
    monkeypatch.setattr(internal_api, "mark_dirty_in_session", _mark)
    monkeypatch.setattr(internal_api, "invalidate_conversation_items", _items)
    request = SimpleNamespace(
        headers={
            "x-internal-token": TOKEN,
            "x-tenant-id": str(TENANT),
            "x-user-id": str(USER),
        }
    )

    result = internal_api.invalidate_conversation_memory(
        CONV,
        MemoryInvalidateRequest(reason="conversation_deleted"),
        request,
    )

    assert result.agent_state_invalidated is True
    assert result.items_invalidated == 2
    assert captured["scope"] == (TENANT, USER, fake_db)
    # Both writes must share the same session so tenant_scope commits or
    # rolls back them together.
    assert captured["mark"] == (fake_db, TENANT, USER, CONV, "conversation_deleted")
    assert captured["items"] == (fake_db, CONV, "conversation_deleted")


def test_invalidate_endpoint_fails_when_items_write_fails(monkeypatch):
    fake_db = SimpleNamespace(name="agent-db")

    @contextmanager
    def scope(tenant_id, user_id):
        yield fake_db

    monkeypatch.setattr(internal_api, "tenant_scope", scope)
    monkeypatch.setattr(internal_api, "mark_dirty_in_session", lambda *a, **k: True)

    def _items(*_args, **_kwargs):
        raise RuntimeError("items write failed")

    monkeypatch.setattr(internal_api, "invalidate_conversation_items", _items)
    request = SimpleNamespace(
        headers={
            "x-internal-token": TOKEN,
            "x-tenant-id": str(TENANT),
            "x-user-id": str(USER),
        }
    )

    with pytest.raises(HTTPException) as excinfo:
        internal_api.invalidate_conversation_memory(
            CONV,
            MemoryInvalidateRequest(reason="conversation_deleted"),
            request,
        )

    assert excinfo.value.status_code == 500
    assert excinfo.value.detail["code"] == "MEMORY_INVALIDATION_FAILED"


def test_agent_client_invalidate_memory_request():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["tenant"] = request.headers.get("x-tenant-id")
        seen["user"] = request.headers.get("x-user-id")
        seen["token"] = request.headers.get("x-internal-token")
        seen["body"] = json.loads(request.content or b"{}")
        return httpx.Response(
            200,
            json={"agent_state_invalidated": True, "items_invalidated": 2},
        )

    http = httpx.Client(
        base_url="http://agent",
        transport=httpx.MockTransport(handler),
        headers={"X-Internal-Token": TOKEN},
    )
    client = AgentClient("http://agent", TOKEN, client=http)

    result = client.invalidate_memory(
        TENANT, USER, CONV, reason="conversation_deleted"
    )

    assert result.agent_state_invalidated is True
    assert result.items_invalidated == 2

    assert seen["method"] == "POST"
    assert seen["url"].endswith(
        f"/internal/v1/conversations/{CONV}/memory/invalidate"
    )
    assert seen["tenant"] == str(TENANT)
    assert seen["user"] == str(USER)
    assert seen["token"] == TOKEN
    assert seen["body"] == {"reason": "conversation_deleted"}


def _principal() -> SimpleNamespace:
    return SimpleNamespace(tenant_id=TENANT, user_id=USER)


def _conversation_scope(conversation):
    db = SimpleNamespace(scalar=lambda _stmt: conversation)

    @contextmanager
    def scope(tenant_id, user_id):
        yield db

    return scope


def test_delete_conversation_invalidates_memory(monkeypatch):
    conversation = SimpleNamespace(deleted_at=None, updated_at=None)
    called = {}

    class Agent:
        def invalidate_memory(self, tenant_id, user_id, conversation_id, *, reason):
            called.update(
                tenant=tenant_id,
                user=user_id,
                conversation=conversation_id,
                reason=reason,
            )
            return True

    monkeypatch.setattr(conversations, "tenant_scope", _conversation_scope(conversation))
    monkeypatch.setattr(conversations, "check_origin", lambda _request: None)
    monkeypatch.setattr(conversations, "require_principal", lambda _request: _principal())
    monkeypatch.setattr(conversations, "get_agent_client", lambda: Agent())

    result = conversations.delete_conversation(CONV, SimpleNamespace())

    assert result == {"ok": True}
    assert conversation.deleted_at is not None
    assert called["reason"] == "conversation_deleted"
    assert called["conversation"] == CONV


def test_delete_conversation_tolerates_agent_outage(monkeypatch):
    conversation = SimpleNamespace(deleted_at=None, updated_at=None)

    class Agent:
        def invalidate_memory(self, *_args, **_kwargs):
            raise AgentServiceError(503, "AGENT_UNAVAILABLE", "down")

    monkeypatch.setattr(conversations, "tenant_scope", _conversation_scope(conversation))
    monkeypatch.setattr(conversations, "check_origin", lambda _request: None)
    monkeypatch.setattr(conversations, "require_principal", lambda _request: _principal())
    monkeypatch.setattr(conversations, "get_agent_client", lambda: Agent())

    assert conversations.delete_conversation(CONV, SimpleNamespace()) == {"ok": True}


def test_new_turn_does_not_invalidate_existing_memory(monkeypatch):
    # 产品规则：编辑历史问题等于追加新问题（new_turn），旧历史仍然有效。
    monkeypatch.setattr(internal_api.run_queue, "run_for_request", lambda *_a: None)
    monkeypatch.setattr(internal_api.run_queue, "run_for_message", lambda *_a: None)
    monkeypatch.setattr(internal_api.run_queue, "enqueue", lambda *_a, **_k: None)

    @contextmanager
    def scope(tenant_id, user_id):
        yield SimpleNamespace()

    monkeypatch.setattr(internal_api, "tenant_scope", scope)
    monkeypatch.setattr(
        internal_api,
        "mark_dirty_in_session",
        lambda *_a, **_k: pytest.fail("new turn must not invalidate memory"),
    )

    payload = RunCreateRequest(
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        question="编辑后追加的新问题",
        creation_reason="new_turn",
    )
    request = SimpleNamespace(
        headers={
            "x-internal-token": TOKEN,
            "x-tenant-id": str(TENANT),
            "x-user-id": str(USER),
        }
    )

    response = internal_api._create_run(request, payload, "chat")

    assert response.idempotent is False
class _ItemSession:
    def __init__(self, rowcount: int = 3) -> None:
        self.rowcount = rowcount
        self.calls: list[tuple[str, dict]] = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        return SimpleNamespace(rowcount=self.rowcount)

def _item_scope(fake):
    @contextmanager
    def scope(_tenant_id, _user_id):
        yield fake

    return scope

def test_summary_rebuild_invalidates_summary_derived_items(monkeypatch):
    fake = _ItemSession(rowcount=4)
    monkeypatch.setattr(
        agentscope_runtime, "agent_tenant_scope", _item_scope(fake)
    )

    count = agentscope_runtime._invalidate_summary_derived_memory(
        TENANT, USER, CONV, 7
    )

    assert count == 4
    sql, params = fake.calls[0]
    assert "conversation_memory_items" in sql
    assert "source_summary_version <= :through_turn" in sql
    assert params["through_turn"] == 7
    assert params["reason"] == "memory_rebuild"

def test_summary_rebuild_without_cursor_is_noop(monkeypatch):
    @contextmanager
    def unexpected(_tenant_id, _user_id):
        pytest.fail("no session expected for through_turn=0")
        yield

    monkeypatch.setattr(
        agentscope_runtime, "agent_tenant_scope", unexpected
    )

    assert agentscope_runtime._invalidate_summary_derived_memory(
        TENANT, USER, CONV, 0
    ) == 0
# -*- coding: utf-8 -*-
"""Agent 内部 HTTP 边界：鉴权、幂等、并发冲突与 SSE 代理。"""
from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from agent_service.api import internal as internal_api
from api_service.api.routes.chat import PreparedTurn, _watch_run
from api_service.clients.agent_client.client import AgentClient
from packages.contracts import RunCreateRequest, SseEvent

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")
TOKEN = "unit-test-token"

class _Req:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers

def _headers(**extra: str) -> dict[str, str]:
    return {
        "x-internal-token": TOKEN,
        "x-tenant-id": str(TENANT),
        "x-user-id": str(USER),
        **extra,
    }

def _payload(**overrides) -> RunCreateRequest:
    values = {
        "tenant_id": TENANT,
        "user_id": USER,
        "conversation_id": CONV,
        "message_id": MESSAGE,
        "request_id": REQUEST,
        "question": "英伟达最近财报怎么样",
        "creation_reason": "new_turn",
    }
    values.update(overrides)
    return RunCreateRequest(**values)

@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(
        internal_api,
        "get_settings",
        lambda: SimpleNamespace(agent_internal_token=TOKEN),
    )

def test_internal_token_required():
    with pytest.raises(HTTPException) as raised:
        internal_api._scope(_Req({"x-tenant-id": str(TENANT), "x-user-id": str(USER)}))
    assert raised.value.status_code == 401

    with pytest.raises(HTTPException) as raised:
        internal_api._scope(_Req({**_headers(), "x-internal-token": "wrong"}))
    assert raised.value.status_code == 401

def test_internal_scope_headers_required():
    with pytest.raises(HTTPException) as raised:
        internal_api._scope(_Req({"x-internal-token": TOKEN}))
    assert raised.value.status_code == 400
    assert raised.value.detail["code"] == "BAD_SCOPE"

def test_body_scope_must_match_headers():
    payload = _payload(tenant_id=uuid.uuid4())
    with pytest.raises(HTTPException) as raised:
        internal_api._create_run(_Req(_headers()), payload, "chat")
    assert raised.value.status_code == 403
    assert raised.value.detail["code"] == "SCOPE_MISMATCH"

def test_idempotency_key_must_match_request_id():
    payload = _payload()
    with pytest.raises(HTTPException) as raised:
        internal_api._create_run(
            _Req(_headers(**{"idempotency-key": str(uuid.uuid4())})),
            payload,
            "chat",
        )
    assert raised.value.status_code == 400
    assert raised.value.detail["code"] == "IDEMPOTENCY_MISMATCH"

def test_create_run_returns_existing_run_for_same_request(monkeypatch):
    existing = {
        "id": RUN,
        "tenant_id": TENANT,
        "user_id": USER,
        "conversation_id": CONV,
        "message_id": MESSAGE,
        "run_type": "chat",
        "status": "running",
        "attempt": 1,
        "error_code": None,
        "error_message": None,
    }
    monkeypatch.setattr(
        internal_api.run_queue,
        "run_for_request",
        lambda tenant_id, user_id, request_id: existing,
    )
    monkeypatch.setattr(
        internal_api.run_queue,
        "run_for_message",
        lambda *args: pytest.fail("idempotent replay must not validate a new run"),
    )

    response = internal_api._create_run(
        _Req(_headers(**{"idempotency-key": str(REQUEST)})),
        _payload(),
        "chat",
    )

    assert response.message_id == MESSAGE
    assert response.idempotent is True
    assert "run_id" not in response.model_dump()

def test_create_run_enqueues_with_stable_ids(monkeypatch):
    monkeypatch.setattr(
        internal_api.run_queue, "run_for_request", lambda *args: None
    )
    monkeypatch.setattr(
        internal_api.run_queue, "run_for_message", lambda *args: None
    )
    seen: dict[str, object] = {}

    @contextmanager
    def fake_scope(*_args, **_kwargs):
        yield object()

    def fake_enqueue(_db, **kwargs):
        seen.update(kwargs)
        return uuid.uuid4()

    monkeypatch.setattr(internal_api, "tenant_scope", fake_scope)
    monkeypatch.setattr(internal_api.run_queue, "enqueue", fake_enqueue)

    response = internal_api._create_run(
        _Req(_headers(**{"idempotency-key": str(REQUEST)})),
        _payload(),
        "research",
    )

    assert response.message_id == MESSAGE
    assert response.idempotent is False
    assert seen["run_type"] == "research"
    assert "run_id" not in seen
    assert seen["request_id"] == REQUEST
    assert seen["message_id"] == MESSAGE


@pytest.mark.parametrize(
    ("creation_reason", "latest_status"),
    [
        ("new_turn", "done"),
        ("user_retry", None),
        ("regenerate", None),
        ("regenerate", "failed"),
        ("user_retry", "degraded"),
    ],
)
def test_create_run_rejects_disallowed_transitions(
    monkeypatch, creation_reason, latest_status
):
    monkeypatch.setattr(internal_api.run_queue, "run_for_request", lambda *args: None)
    monkeypatch.setattr(
        internal_api.run_queue,
        "run_for_message",
        lambda *args: None if latest_status is None else {"status": latest_status},
    )
    monkeypatch.setattr(
        internal_api.run_queue,
        "enqueue",
        lambda *args, **kwargs: pytest.fail("disallowed transition must not enqueue"),
    )

    with pytest.raises(HTTPException) as raised:
        internal_api._create_run(
            _Req(_headers()),
            _payload(creation_reason=creation_reason),
            "chat",
        )

    assert raised.value.status_code == 409
    assert raised.value.detail["code"] == "RUN_CREATION_NOT_ALLOWED"


@pytest.mark.parametrize(
    ("creation_reason", "latest_status"),
    [
        ("user_retry", "failed"),
        ("user_retry", "done"),   # run 成功但结果未回填的孤儿态，允许重试重建
        ("regenerate", "done"),
        ("user_retry", "error"),
        ("user_retry", "cancelled"),
    ],
)
def test_create_run_allows_only_matching_terminal_transitions(
    monkeypatch, creation_reason, latest_status
):
    monkeypatch.setattr(internal_api.run_queue, "run_for_request", lambda *args: None)
    monkeypatch.setattr(
        internal_api.run_queue,
        "run_for_message",
        lambda *args: {"status": latest_status},
    )

    @contextmanager
    def fake_scope(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(internal_api, "tenant_scope", fake_scope)
    monkeypatch.setattr(internal_api.run_queue, "enqueue", lambda *_args, **_kwargs: RUN)

    response = internal_api._create_run(
        _Req(_headers()),
        _payload(creation_reason=creation_reason),
        "chat",
    )

    assert response.idempotent is False


def test_create_run_rejects_unknown_creation_reason(monkeypatch):
    monkeypatch.setattr(internal_api.run_queue, "run_for_request", lambda *args: None)
    monkeypatch.setattr(internal_api.run_queue, "run_for_message", lambda *args: None)

    with pytest.raises(ValueError):
        _payload(creation_reason="worker_retry")


def test_create_run_maps_one_active_to_busy(monkeypatch):
    monkeypatch.setattr(
        internal_api.run_queue, "run_for_request", lambda *args: None
    )
    monkeypatch.setattr(
        internal_api.run_queue, "run_for_message", lambda *args: None
    )

    @contextmanager
    def fake_scope(*_args, **_kwargs):
        yield object()

    def boom(*_args, **_kwargs):
        raise IntegrityError("insert", {}, Exception("chat_runs_one_active"))

    monkeypatch.setattr(internal_api, "tenant_scope", fake_scope)
    monkeypatch.setattr(internal_api.run_queue, "enqueue", boom)

    with pytest.raises(HTTPException) as raised:
        internal_api._create_run(_Req(_headers()), _payload(), "chat")

    assert raised.value.status_code == 409
    assert raised.value.detail["code"] == "CONVERSATION_BUSY"

def test_agent_client_sends_scope_and_idempotency_headers():
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(request.headers)
        return httpx.Response(
            200,
            json={
                "message_id": str(MESSAGE),
                "status": "queued",
                "idempotent": False,
            },
        )

    http_client = httpx.Client(
        base_url="http://agent",
        transport=httpx.MockTransport(handler),
        headers={"X-Internal-Token": TOKEN},
    )
    client = AgentClient("http://agent", TOKEN, client=http_client)

    response = client.create_run("chat", _payload())

    assert response.message_id == MESSAGE
    assert captured["x-internal-token"] == TOKEN
    assert captured["x-tenant-id"] == str(TENANT)
    assert captured["x-user-id"] == str(USER)
    assert captured["idempotency-key"] == str(REQUEST)

def test_watch_run_emits_detach_marker(monkeypatch):
    from api_service.api.routes import chat

    class _Agent:
        def run_for_message(self, tenant_id, user_id, message_id):
            return SimpleNamespace(status="running")

        async def stream_events_by_message(self, tenant_id, user_id, message_id, *, after_seq=0):
            yield SseEvent(id=None, event="meta", data={"run_id": str(RUN)})
            yield SseEvent(id=1, event="delta", data={"text": "a"})

    monkeypatch.setattr(chat, "get_agent_client", lambda: _Agent())
    principal = SimpleNamespace(tenant_id=TENANT, user_id=USER)
    prepared = PreparedTurn(
        conversation_id=CONV,
        message_id=MESSAGE,
        turn=1,
    )

    async def drain():
        return [chunk async for chunk in _watch_run(principal, prepared, -1)]

    chunks = asyncio.run(drain())

    assert chunks[0].startswith("event: meta")
    assert "run_id" not in chunks[0]
    assert "event: run_detached" in chunks[1]
    assert '"last_seq":0' in chunks[1]
    assert f"/api/v1/messages/{MESSAGE}/events" in chunks[1]

def test_cancel_scopes_attempt_and_rejects_stale_request(monkeypatch):
    calls = []
    def cancel(*args):
        calls.append(args)
        return len(calls) == 1

    monkeypatch.setattr(internal_api.run_queue, "cancel_run", cancel)
    assert internal_api.cancel_run(MESSAGE, REQUEST, _Req(_headers())) == {"status": "cancelled"}
    assert calls == [(TENANT, USER, MESSAGE, REQUEST)]
    with pytest.raises(HTTPException) as raised:
        internal_api.cancel_run(MESSAGE, REQUEST, _Req(_headers()))
    assert raised.value.status_code == 409

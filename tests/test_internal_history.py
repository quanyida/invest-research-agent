# -*- coding: utf-8 -*-
"""API 侧内部历史导出接口：鉴权、过滤、游标分页与租户隔离。"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api_service.api.routes import internal_history

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
TOKEN = "unit-test-token"
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


class _Req:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


class _Mappings:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _Result:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = list(rows or [])

    def mappings(self):
        return _Mappings(self._rows)


class _FakeSession:
    def __init__(self, results: list[_Result]) -> None:
        self._results = list(results)
        self.calls: list[tuple[str, dict]] = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        if self._results:
            return self._results.pop(0)
        return _Result()


def _headers(**extra: str) -> dict[str, str]:
    return {
        "x-internal-token": TOKEN,
        "x-tenant-id": str(TENANT),
        "x-user-id": str(USER),
        **extra,
    }


def _scope(fake: _FakeSession, seen: list[tuple[uuid.UUID, uuid.UUID]]):
    @contextmanager
    def scope(tenant_id, user_id):
        seen.append((tenant_id, user_id))
        yield fake

    return scope


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(
        internal_history,
        "get_settings",
        lambda: SimpleNamespace(agent_internal_token=TOKEN),
    )


def _row(message_id: uuid.UUID, role: str, content: str, turn: int | None = None):
    return {
        "id": message_id,
        "role": role,
        "content": content,
        "status": "done",
        "meta": {"turn": turn} if turn is not None else {},
        "created_at": NOW,
    }


def test_history_requires_internal_token():
    with pytest.raises(HTTPException) as raised:
        internal_history.conversation_history(
            CONV,
            _Req({"x-tenant-id": str(TENANT), "x-user-id": str(USER)}),
            limit=200,
        )

    assert raised.value.status_code == 401


def test_history_returns_completed_messages_with_turn_and_excludes_current(monkeypatch):
    fake = _FakeSession(
        [
            _Result(
                [
                    _row(uuid.uuid4(), "user", "Q1"),
                    _row(uuid.uuid4(), "assistant", "A1", turn=1),
                ]
            )
        ]
    )
    seen: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(internal_history, "tenant_scope", _scope(fake, seen))

    page = internal_history.conversation_history(
        CONV,
        _Req(_headers()),
        exclude_request_id=REQUEST,
        limit=200,
    )

    assert seen == [(TENANT, USER)]
    assert [item.role for item in page.items] == ["user", "assistant"]
    assert page.items[1].turn == 1
    assert page.has_more is False
    assert page.next_after_message_id is None
    sql, params = fake.calls[0]
    lowered = sql.lower()
    assert "from messages" in lowered
    assert "status in ('done', 'degraded')" in lowered
    assert "request_id <> :exclude_request_id" in lowered
    assert "order by created_at" in lowered
    assert params["exclude_request_id"] == REQUEST
    assert params["limit"] == 201


def test_history_pagination_uses_cursor_tuple_and_reports_more(monkeypatch):
    cursor = uuid.UUID("77777777-7777-7777-7777-777777777777")
    first = uuid.UUID("88888888-8888-8888-8888-888888888888")
    second = uuid.UUID("99999999-9999-9999-9999-999999999999")
    third = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    later = NOW + timedelta(seconds=1)
    fake = _FakeSession(
        [
            _Result([{"created_at": NOW, "role_rank": 0, "id": cursor}]),
            _Result(
                [
                    _row(first, "user", "Q2"),
                    _row(second, "assistant", "A2", turn=2),
                    _row(third, "user", "Q3"),
                ]
            ),
        ]
    )
    seen: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(internal_history, "tenant_scope", _scope(fake, seen))

    page = internal_history.conversation_history(
        CONV,
        _Req(_headers()),
        after_message_id=cursor,
        limit=2,
    )

    assert seen == [(TENANT, USER)]
    assert [item.message_id for item in page.items] == [first, second]
    assert page.has_more is True
    assert page.next_after_message_id == second
    cursor_sql, cursor_params = fake.calls[0]
    assert "from messages" in cursor_sql.lower()
    assert cursor_params == {"id": cursor, "conversation_id": CONV}
    sql, params = fake.calls[1]
    assert "(created_at, case when role = 'user' then 0 else 1 end, id)" in sql
    assert "> (:cursor_at, :cursor_rank, :cursor_id)" in sql
    assert params["cursor_at"] == NOW
    assert params["cursor_rank"] == 0
    assert params["cursor_id"] == cursor
    assert params["limit"] == 3
    del later


def test_history_rejects_cursor_from_another_conversation(monkeypatch):
    fake = _FakeSession([_Result([])])
    seen: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(internal_history, "tenant_scope", _scope(fake, seen))

    with pytest.raises(HTTPException) as raised:
        internal_history.conversation_history(
            CONV,
            _Req(_headers()),
            after_message_id=uuid.uuid4(),
            limit=200,
        )

    assert raised.value.status_code == 400
    assert raised.value.detail["code"] == "BAD_CURSOR"
    assert len(fake.calls) == 1


def test_history_limit_is_bounded_by_route_validation():
    app = FastAPI()
    app.include_router(internal_history.router)

    response = TestClient(app).get(
        f"/internal/v1/conversations/{CONV}/history",
        params={"limit": internal_history.MAX_LIMIT + 1},
    )

    assert response.status_code == 422
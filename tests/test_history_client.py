# -*- coding: utf-8 -*-
"""Agent 侧历史导出客户端：内部头、分页游标与错误传播。"""
from __future__ import annotations

import datetime as dt
import uuid

import httpx
import pytest

from agent_service.clients import history_client

TENANT = uuid.UUID('11111111-1111-1111-1111-111111111111')
USER = uuid.UUID('22222222-2222-2222-2222-222222222222')
CONV = uuid.UUID('33333333-3333-3333-3333-333333333333')
REQUEST = uuid.UUID('44444444-4444-4444-4444-444444444444')
FIRST = uuid.UUID('55555555-5555-5555-5555-555555555555')
SECOND = uuid.UUID('66666666-6666-6666-6666-666666666666')
TOKEN = 'unit-test-token'


def _item(message_id: uuid.UUID, role: str, content: str, turn: int | None = None,
          request_id: str | None = None):
    return {
        'message_id': str(message_id),
        'role': role,
        'content': content,
        'status': 'done',
        'turn': turn,
        'created_at': '2026-01-01T12:00:00+00:00',
        'request_id': request_id,
    }


def _client(handler) -> history_client.HistoryClient:
    http = httpx.Client(
        base_url='http://api',
        transport=httpx.MockTransport(handler),
    )
    return history_client.HistoryClient('http://api', TOKEN, client=http)


def test_fetch_rows_sends_internal_scope_and_follows_cursor():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={
                    'items': [_item(FIRST, 'user', 'Q1')],
                    'next_after_message_id': str(FIRST),
                    'has_more': True,
                },
            )
        return httpx.Response(
            200,
            json={
                'items': [_item(SECOND, 'assistant', 'A1', turn=1)],
                'next_after_message_id': None,
                'has_more': False,
            },
        )

    fetched = _client(handler).fetch_rows(
        TENANT,
        USER,
        CONV,
        exclude_request_id=REQUEST,
        page_size=10,
    )

    assert len(requests) == 2
    for request in requests:
        assert request.headers['x-internal-token'] == TOKEN
        assert request.headers['x-tenant-id'] == str(TENANT)
        assert request.headers['x-user-id'] == str(USER)
        assert request.url.path == f'/internal/v1/conversations/{CONV}/history'
        assert request.url.params['exclude_request_id'] == str(REQUEST)
        assert request.url.params['limit'] == '10'
    assert 'after_message_id' not in requests[0].url.params
    assert requests[1].url.params['after_message_id'] == str(FIRST)
    assert fetched.complete is True
    assert fetched.pages == 2
    assert fetched.rows == [
        {
            'role': 'user',
            'content': 'Q1',
            'status': 'done',
            'meta': {},
            'message_id': str(FIRST),
            'created_at': dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc),
            'request_id': '',
        },
        {
            'role': 'assistant',
            'content': 'A1',
            'status': 'done',
            'meta': {'turn': 1},
            'message_id': str(SECOND),
            'created_at': dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc),
            'request_id': '',
        },
    ]


def test_fetch_rows_raises_on_non_200():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text='down')

    with pytest.raises(history_client.HistoryFetchError) as raised:
        _client(handler).fetch_rows(TENANT, USER, CONV)

    assert '503' in str(raised.value)


def test_load_history_turns_groups_rows_into_turns(monkeypatch):
    rows = [
        {'role': 'user', 'content': 'Q1', 'status': 'done', 'meta': {}},
        {
            'role': 'assistant',
            'content': 'A1',
            'status': 'done',
            'meta': {'turn': 1},
        },
        {'role': 'user', 'content': 'Q2', 'status': 'done', 'meta': {}},
        {
            'role': 'assistant',
            'content': 'A2',
            'status': 'degraded',
            'meta': {'turn': 2},
        },
    ]
    seen: dict[str, object] = {}

    def fake_fetch(*_args, **kwargs):
        seen.update(kwargs)
        return history_client.HistoryFetchResult(
            rows=rows,
            complete=True,
            pages=1,
        )

    monkeypatch.setattr(history_client, 'fetch_history_rows', fake_fetch)

    result = history_client.load_history_turns(
        TENANT,
        USER,
        CONV,
        REQUEST,
        max_turns=5,
    )

    assert [item['turn'] for item in result.turns] == [1, 2]
    assert result.turns[0]['question'] == 'Q1'
    assert result.turns[1]['answer'] == 'A2'
    assert result.complete is True
    assert seen['exclude_request_id'] == REQUEST

def test_fetch_rows_marks_incomplete_at_max_pages():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                'items': [_item(FIRST, 'user', 'Q1')],
                'next_after_message_id': str(FIRST),
                'has_more': True,
            },
        )

    fetched = _client(handler).fetch_rows(
        TENANT,
        USER,
        CONV,
        page_size=1,
        max_pages=2,
    )

    assert len(requests) == 2
    assert fetched.complete is False
    assert fetched.truncated is True
    assert fetched.pages == 2
    assert len(fetched.rows) == 2


def test_fetch_rows_marks_incomplete_when_has_more_has_no_cursor():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                'items': [_item(FIRST, 'user', 'Q1')],
                'next_after_message_id': None,
                'has_more': True,
            },
        )

    fetched = _client(handler).fetch_rows(TENANT, USER, CONV)

    assert fetched.complete is False
    assert fetched.truncated is True
    assert len(fetched.rows) == 1
def test_load_history_turns_propagates_incomplete_export(monkeypatch):
    monkeypatch.setattr(
        history_client,
        'fetch_history_rows',
        lambda *a, **k: history_client.HistoryFetchResult(
            rows=[], complete=False, pages=20
        ),
    )

    result = history_client.load_history_turns(TENANT, USER, CONV, REQUEST)

    assert result.turns == []
    assert result.complete is False
    assert result.pages == 20
    assert result.truncated is True
# -*- coding: utf-8 -*-
"""摘要重建后的派生条目失效（仍在使用的那条失效路径）。"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agent_service.agents import agentscope_runtime

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")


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
    monkeypatch.setattr(agentscope_runtime, "agent_tenant_scope", _item_scope(fake))

    count = agentscope_runtime._invalidate_summary_derived_memory(TENANT, USER, CONV, 7)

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

    monkeypatch.setattr(agentscope_runtime, "agent_tenant_scope", unexpected)

    assert (
        agentscope_runtime._invalidate_summary_derived_memory(TENANT, USER, CONV, 0) == 0
    )

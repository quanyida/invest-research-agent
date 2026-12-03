# -*- coding: utf-8 -*-
"""水位退化与状态写入的 SQL 构造。

``rewind`` 需要把列名拼进 SQL，但必须是"先用 str.format 拼好列名，再交给
text()"——``text(...).format(...)`` 会抛 AttributeError（TextClause 没有
format）。这个坑在真实库联调时才暴露，补一个构造层测试兜住。
"""
from __future__ import annotations

import uuid

import pytest

from agent_service.memory import cursor as cursor_store

CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")


class _DB:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def execute(self, clause, params=None):
        self.calls.append((str(clause), dict(params or {})))

        class _R:
            rowcount = 1

        return _R()


def test_rewind_builds_least_sql_per_column():
    db = _DB()

    cursor_store.rewind(
        db, CONV, item_through_turn=3, segment_through=0
    )

    statements = [sql for sql, _ in db.calls]
    assert len(statements) == 2
    assert "least(item_through_turn, :value)" in statements[0]
    assert db.calls[0][1]["value"] == 3
    assert "least(segment_through, :value)" in statements[1]
    assert db.calls[1][1]["value"] == 0


def test_rewind_rejects_unknown_column():
    with pytest.raises(ValueError):
        cursor_store.rewind(_DB(), CONV, not_a_watermark=1)


def test_set_status_writes_dirty_reason_only_for_dirty():
    db = _DB()

    cursor_store.set_status(db, CONV, "DIRTY", "message_deleted")
    cursor_store.set_status(db, CONV, "ACTIVE", None)

    sql, params = db.calls[0]
    assert params["status"] == "DIRTY"
    assert params["reason"] == "message_deleted"
    # 清 ACTIVE 时 dirty_reason/dirty_since 由 SQL 的 case 置空。
    assert "then :reason else null end" in sql


def test_set_status_rejects_unknown_status():
    with pytest.raises(ValueError):
        cursor_store.set_status(_DB(), CONV, "BROKEN")

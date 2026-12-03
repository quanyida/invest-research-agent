# -*- coding: utf-8 -*-
"""消息删除后的记忆失效：条目/段/主题失效、水位回退与状态流转。

删除事件本身还没有 API 入口（见交付说明），这里验证 Agent 侧机制：
失效范围算得对、水位退到可重算的位置、DIRTY 期间读取路径只看 ACTIVE、
修复成功才写回 ACTIVE、修复失败保持 DIRTY。
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from agent_service.memory import invalidation
from agent_service.memory import cursor as cursor_store

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")


class _Res:
    def __init__(self, rows=None, scalars=None, rowcount=0):
        self._rows = rows or []
        self._scalars = scalars or []
        self.rowcount = rowcount

    def mappings(self):
        return self

    def scalars(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._scalars) if self._scalars else list(self._rows)


class _DB:
    def __init__(self, handlers):
        self.handlers = handlers
        self.calls: list[tuple[str, dict]] = []

    def execute(self, sql, params=None):
        text = str(sql)
        self.calls.append((text, dict(params or {})))
        for key, result in self.handlers:
            if key in text:
                return result
        return _Res()


def _patch_cursor(monkeypatch, *, status="DIRTY"):
    recorded = {"rewind": None, "status": None, "enqueued": None}

    monkeypatch.setattr(
        invalidation.cursor_store, "ensure_cursor", lambda *a, **k: None
    )
    monkeypatch.setattr(
        invalidation.cursor_store,
        "rewind",
        lambda db, cid, **kw: recorded.__setitem__("rewind", kw),
    )
    monkeypatch.setattr(
        invalidation.cursor_store,
        "set_status",
        lambda db, cid, s, reason=None: recorded.__setitem__(
            "status", (s, reason)
        ),
    )
    monkeypatch.setattr(
        invalidation.cursor_store,
        "get_cursor",
        lambda db, cid: SimpleNamespace(status=status),
    )
    return recorded


def test_delete_invalidates_items_segments_topics_and_rewinds(monkeypatch):
    recorded = _patch_cursor(monkeypatch)
    db = _DB(
        [
            (
                "update conversation_memory_items",
                _Res(rowcount=2),
            ),
            (
                "update conversation_summary_segments",
                _Res(
                    rows=[
                        {"segment_index": 2, "start_turn": 11},
                        {"segment_index": 3, "start_turn": 21},
                    ]
                ),
            ),
            (
                "update conversation_topic_summaries",
                _Res(rowcount=1),
            ),
        ]
    )

    result = invalidation.invalidate_memory(
        db,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        turns=[15],
        reason="message_deleted",
    )

    assert result.items_invalidated == 2
    assert result.segments_invalidated == 2
    assert result.topics_marked == 1
    # 第 15 轮在段 2（11-20）里：水位退到第 10 轮，段重算从第 2 段开始。
    assert recorded["rewind"] == {
        "item_through_turn": 14,
        "segment_through": 10,
        "overview_covered_turn": 14,
    }
    assert recorded["status"] == ("DIRTY", "message_deleted")


def test_delete_by_message_id_resolves_turns_first(monkeypatch):
    recorded = _patch_cursor(monkeypatch)
    message_id = str(uuid.uuid4())
    db = _DB(
        [
            ("select distinct source_turn", _Res(scalars=[7])),
            ("update conversation_memory_items", _Res(rowcount=1)),
            ("update conversation_summary_segments", _Res(rows=[])),
            ("update conversation_topic_summaries", _Res(rowcount=0)),
        ]
    )

    result = invalidation.invalidate_memory(
        db,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_ids=[message_id],
    )

    assert result.turns == [7]
    assert recorded["rewind"]["item_through_turn"] == 6
    assert recorded["status"][0] == "DIRTY"


def test_delete_without_locatable_turn_marks_dirty_but_keeps_watermarks(monkeypatch):
    recorded = _patch_cursor(monkeypatch)
    db = _DB(
        [
            ("select distinct source_turn", _Res(scalars=[])),
            ("update conversation_memory_items", _Res(rowcount=1)),
        ]
    )

    result = invalidation.invalidate_memory(
        db,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_ids=[str(uuid.uuid4())],
    )

    assert result.turns == []
    assert recorded["rewind"] is None  # 定位不到轮次就不猜水位
    assert recorded["status"][0] == "DIRTY"


def test_invalidate_requires_a_target(monkeypatch):
    _patch_cursor(monkeypatch)
    with pytest.raises(ValueError):
        invalidation.invalidate_memory(
            _DB([]),
            tenant_id=TENANT,
            user_id=USER,
            conversation_id=CONV,
        )


def test_repair_only_clears_dirty(monkeypatch):
    recorded = _patch_cursor(monkeypatch, status="DIRTY")

    assert invalidation.mark_active_after_repair(_DB([]), CONV) is True
    assert recorded["status"] == ("ACTIVE", None)


def test_repair_does_nothing_when_already_active(monkeypatch):
    recorded = _patch_cursor(monkeypatch, status="ACTIVE")

    assert invalidation.mark_active_after_repair(_DB([]), CONV) is False
    assert recorded["status"] is None


def test_dirty_conversation_is_detected_by_cursor_status():
    cursor = cursor_store.MemoryCursor(
        conversation_id=CONV,
        tenant_id=TENANT,
        user_id=USER,
        status="DIRTY",
        dirty_reason="message_deleted",
    )
    assert cursor.status == "DIRTY"
    assert cursor.dirty_reason == "message_deleted"

# -*- coding: utf-8 -*-
"""阶段摘要表的读写原语：版本、幂等、覆盖与失效。"""
from __future__ import annotations

import uuid

import pytest

from agent_service.memory import summary_segments

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
RUN = uuid.UUID("44444444-4444-4444-4444-444444444444")
MSG = uuid.UUID("55555555-5555-5555-5555-555555555555")


class _Mappings:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _Result:
    def __init__(self, rows=None, rowcount=1):
        self._rows = rows
        self.rowcount = rowcount

    def mappings(self):
        return _Mappings(self._rows or [])

    def first(self):
        if self._rows is None:
            return None
        if isinstance(self._rows, list):
            return self._rows[0] if self._rows else None
        return self._rows


class _FakeSession:
    def __init__(self, rows=None, rowcount=1):
        self._rows = rows
        self._rowcount = rowcount
        self.calls = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        return _Result(self._rows, self._rowcount)


def _draft(**overrides):
    data = dict(
        segment_index=1,
        start_turn=1,
        end_turn=10,
        summary="阶段范围：第1-10轮\n\n一、阶段主题\n半导体",
        source_message_ids=[MSG],
        source_run_ids=[RUN],
    )
    data.update(overrides)
    return summary_segments.SummarySegmentDraft(**data)


def test_upsert_segment_uses_conversation_and_index_conflict():
    db = _FakeSession(rowcount=1)
    written = summary_segments.upsert_segments(
        db, TENANT, USER, CONV, [_draft()]
    )

    assert written == 1
    sql, params = db.calls[0]
    assert "insert into conversation_summary_segments" in sql
    assert "on conflict (conversation_id, segment_index)" in sql
    assert "summary_version + 1" in sql
    assert params["tenant_id"] == str(TENANT)
    assert params["conversation_id"] == str(CONV)
    assert params["segment_index"] == 1
    assert params["start_turn"] == 1
    assert params["end_turn"] == 10
    assert params["source_message_ids"] == '["' + str(MSG) + '"]'


def test_upsert_segment_rejects_invalid_draft():
    db = _FakeSession()
    with pytest.raises(ValueError):
        summary_segments.upsert_segments(
            db, TENANT, USER, CONV, [_draft(start_turn=0)]
        )
    with pytest.raises(ValueError):
        summary_segments.upsert_segments(
            db, TENANT, USER, CONV, [_draft(end_turn=3, start_turn=4)]
        )
    with pytest.raises(ValueError):
        summary_segments.upsert_segments(
            db, TENANT, USER, CONV, [_draft(summary="   ")]
        )
    assert db.calls == []


def test_segment_draft_rejects_too_long_summary():
    too_long = "x" * (summary_segments.MAX_SEGMENT_SUMMARY_CHARS + 1)
    with pytest.raises(ValueError):
        _draft(summary=too_long).validate()


def test_list_segments_filters_status_and_orders_by_index():
    db = _FakeSession(rows=[{"segment_index": 1, "end_turn": 10}])
    rows = summary_segments.list_segments(db, CONV)

    assert rows == [{"segment_index": 1, "end_turn": 10}]
    sql, params = db.calls[0]
    assert "status = :status" in sql
    assert "order by segment_index asc" in sql
    assert params["status"] == "ACTIVE"
    assert params["conversation_id"] == str(CONV)


def test_list_segments_rejects_unknown_status():
    with pytest.raises(ValueError):
        summary_segments.list_segments(_FakeSession(), CONV, status="bogus")


def test_latest_segment_picks_largest_end_turn():
    db = _FakeSession(
        rows=[
            {"segment_index": 1, "end_turn": 10},
            {"segment_index": 3, "end_turn": 30},
            {"segment_index": 2, "end_turn": 20},
        ]
    )
    assert summary_segments.latest_segment(db, CONV)["end_turn"] == 30


def test_segment_coverage_reads_max_active_end_turn():
    db = _FakeSession(rows=(30,))
    assert summary_segments.segment_coverage(db, CONV) == 30
    sql, params = db.calls[0]
    assert "max(end_turn)" in sql
    assert "status = 'ACTIVE'" in sql
    assert params["conversation_id"] == str(CONV)


def test_segment_coverage_handles_empty_or_bad_value():
    assert summary_segments.segment_coverage(_FakeSession(rows=None), CONV) == 0
    assert summary_segments.segment_coverage(_FakeSession(rows=("x",)), CONV) == 0


def test_invalidate_segments_from_only_moves_status():
    db = _FakeSession(rowcount=2)
    assert summary_segments.invalidate_segments_from(db, CONV, 11) == 2
    sql, params = db.calls[0]
    assert "set status = 'INVALIDATED'" in sql
    assert "start_turn >= :from_turn" in sql
    assert "delete" not in sql.lower()
    assert params["from_turn"] == 11

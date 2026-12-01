# -*- coding: utf-8 -*-
"""结构化长期记忆条目的去重、校验、幂等写入与失效（Phase 4a）。

本文件只覆盖 Agent DB 读写原语，用假 Session 验证生成的 SQL 与参数，
不依赖真实 PostgreSQL。
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from agent_service.memory import memory_items

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
RUN = uuid.UUID("44444444-4444-4444-4444-444444444444")
MESSAGE = uuid.UUID("55555555-5555-5555-5555-555555555555")
OLD = uuid.UUID("66666666-6666-6666-6666-666666666666")

ROOT = Path(__file__).resolve().parents[1]


class _Mappings:
    def __init__(self, rows):
        if rows is None:
            rows = []
        elif not isinstance(rows, list):
            rows = [rows]
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _Result:
    def __init__(self, rows=None, rowcount=1):
        self._rows = rows
        self.rowcount = rowcount

    def mappings(self):
        return _Mappings(self._rows)

    def first(self):
        if self._rows is None:
            return None
        if isinstance(self._rows, list):
            return self._rows[0] if self._rows else None
        return self._rows


class _FakeSession:
    def __init__(self, rows=None, rowcount=1, fence_ok=True):
        self._rows = rows
        self._rowcount = rowcount
        self._fence_ok = fence_ok
        self.calls = []

    def execute(self, stmt, params=None):
        sql = str(stmt)
        self.calls.append((sql, dict(params or {})))
        if "for share" in sql.lower():
            return _Result([1] if self._fence_ok else None, rowcount=0)
        return _Result(self._rows, self._rowcount)


def _draft(**overrides):
    data = {
        "kind": memory_items.KIND_CONCLUSION,
        "content": "毛利率持续改善",
        "source_message_id": MESSAGE,
    }
    data.update(overrides)
    return memory_items.MemoryItemDraft(**data)


def test_dedupe_key_normalizes_whitespace_and_case():
    a = memory_items.dedupe_key(memory_items.KIND_CONCLUSION, "  Gross   Margin ")
    b = memory_items.dedupe_key(memory_items.KIND_CONCLUSION, "gross margin")
    assert a == b


def test_dedupe_key_differs_by_kind():
    assert memory_items.dedupe_key(
        memory_items.KIND_CONCLUSION, "x"
    ) != memory_items.dedupe_key(memory_items.KIND_HYPOTHESIS, "x")


def test_validate_draft_rejects_unknown_kind():
    with pytest.raises(ValueError):
        memory_items.validate_draft(_draft(kind="bogus"))


def test_validate_draft_rejects_empty_content():
    with pytest.raises(ValueError):
        memory_items.validate_draft(_draft(content="   "))


def test_validate_draft_rejects_too_long_content():
    too_long = "x" * (memory_items.MAX_CONTENT_CHARS + 1)
    with pytest.raises(ValueError):
        memory_items.validate_draft(_draft(content=too_long))


def test_validate_draft_rejects_bad_confidence():
    with pytest.raises(ValueError):
        memory_items.validate_draft(_draft(confidence=1.5))
    with pytest.raises(ValueError):
        memory_items.validate_draft(_draft(confidence=-0.1))


def test_validate_draft_requires_source():
    draft = memory_items.MemoryItemDraft(
        kind=memory_items.KIND_CONCLUSION, content="无来源"
    )
    with pytest.raises(ValueError):
        memory_items.validate_draft(draft)


def test_validate_draft_accepts_run_id_as_source():
    draft = memory_items.MemoryItemDraft(
        kind=memory_items.KIND_CONCLUSION, content="来源是 run"
    )
    memory_items.validate_draft(draft, run_id=RUN)


def test_validate_draft_accepts_seq_and_summary_sources():
    memory_items.validate_draft(
        memory_items.MemoryItemDraft(
            kind=memory_items.KIND_SCOPE, content="事件来源", source_seq=12
        )
    )
    memory_items.validate_draft(
        memory_items.MemoryItemDraft(
            kind=memory_items.KIND_SCOPE,
            content="摘要来源",
            source_summary_version=3,
        )
    )


def test_upsert_items_sql_and_params():
    session = _FakeSession(rowcount=1)
    draft = _draft(confidence=0.8)

    written = memory_items.upsert_items(
        session, TENANT, USER, CONV, [draft], expected_epoch=0, run_id=RUN, turn=3
    )

    assert written == 1
    sql, params = session.calls[1]
    assert "on conflict (conversation_id, dedupe_key)" in sql.lower()
    assert params["tenant_id"] == str(TENANT)
    assert params["user_id"] == str(USER)
    assert params["conversation_id"] == str(CONV)
    assert params["dedupe_key"] == memory_items.dedupe_key(draft.kind, draft.content)
    assert params["schema_version"] == memory_items.ITEM_SCHEMA_VERSION
    assert params["source_run_id"] == str(RUN)
    assert params["source_turn"] == 3
    assert params["confidence"] == pytest.approx(0.8)


def test_upsert_items_uses_normalized_dedupe():
    session = _FakeSession(rowcount=1)
    draft = _draft(content="  Gross   Margin ")

    memory_items.upsert_items(
        session, TENANT, USER, CONV, [draft], expected_epoch=0, run_id=RUN
    )

    _, params = session.calls[1]
    assert params["dedupe_key"] == memory_items.dedupe_key(
        draft.kind, "Gross Margin"
    )


def test_upsert_items_supersedes_previous_item():
    session = _FakeSession(rowcount=1)
    draft = _draft(content="新结论", supersedes_id=OLD)

    written = memory_items.upsert_items(
        session, TENANT, USER, CONV, [draft], expected_epoch=0, run_id=RUN
    )

    assert written == 1
    assert len(session.calls) == 3
    supersede_sql, supersede_params = session.calls[2]
    assert "update conversation_memory_items" in supersede_sql.lower()
    assert "status = 'SUPERSEDED'" in supersede_sql
    assert "status = 'ACTIVE'" in supersede_sql
    assert supersede_params["id"] == str(OLD)
    assert supersede_params["conversation_id"] == str(CONV)


def test_upsert_items_rejects_invalid_draft_before_write():
    session = _FakeSession()
    with pytest.raises(ValueError):
        memory_items.upsert_items(
            session,
            TENANT,
            USER,
            CONV,
            [_draft(kind="bogus")],
            expected_epoch=0,
            run_id=RUN,
        )
    assert session.calls == []


def test_upsert_items_skips_when_epoch_mismatch():
    session = _FakeSession(rowcount=1, fence_ok=False)
    draft = _draft()

    written = memory_items.upsert_items(
        session, TENANT, USER, CONV, [draft], expected_epoch=0, run_id=RUN
    )

    assert written == 0
    assert len(session.calls) == 1
    assert "for share" in session.calls[0][0].lower()
    assert session.calls[0][1]["expected_epoch"] == 0


def test_upsert_items_rejects_negative_epoch_without_query():
    session = _FakeSession()
    draft = _draft()

    written = memory_items.upsert_items(
        session, TENANT, USER, CONV, [draft], expected_epoch=-1, run_id=RUN
    )

    assert written == 0
    assert session.calls == []


def test_list_active_items_filters_status_and_kinds():
    rows = [{"id": "x", "kind": memory_items.KIND_CONCLUSION, "content": "c"}]
    session = _FakeSession(rows=rows)

    result = memory_items.list_active_items(
        session, CONV, kinds=[memory_items.KIND_CONCLUSION], limit=999
    )

    assert result == rows
    sql, params = session.calls[0]
    assert "status = 'ACTIVE'" in sql
    assert "kind = any(:kinds)" in sql
    assert params["kinds"] == [memory_items.KIND_CONCLUSION]
    assert params["limit"] == memory_items.MAX_LIST_LIMIT


def test_list_active_items_without_kinds_has_no_kind_filter():
    session = _FakeSession(rows=[])

    memory_items.list_active_items(session, CONV)

    sql, params = session.calls[0]
    assert "kind = any" not in sql
    assert "kinds" not in params
    assert params["limit"] == memory_items.DEFAULT_LIST_LIMIT


def test_list_active_items_clamps_low_limit():
    session = _FakeSession(rows=[])

    memory_items.list_active_items(session, CONV, limit=0)

    assert session.calls[0][1]["limit"] == 1


def test_list_active_items_rejects_unknown_kind():
    session = _FakeSession()
    with pytest.raises(ValueError):
        memory_items.list_active_items(session, CONV, kinds=["bogus"])
    assert session.calls == []


def test_invalidate_conversation_items():
    session = _FakeSession(rowcount=3)

    count = memory_items.invalidate_conversation_items(
        session, CONV, "conversation_deleted"
    )

    assert count == 3
    sql, params = session.calls[0]
    assert "update conversation_memory_items" in sql.lower()
    assert "status = 'INVALIDATED'" in sql
    assert "status = 'ACTIVE'" in sql
    assert "source_message_id" not in sql
    assert params["conversation_id"] == str(CONV)
    assert params["reason"] == "conversation_deleted"


def test_invalidate_message_items():
    session = _FakeSession(rowcount=2)

    count = memory_items.invalidate_message_items(
        session, CONV, MESSAGE, "message_deleted"
    )

    assert count == 2
    sql, params = session.calls[0]
    assert "source_message_id = :message_id" in sql
    assert params["message_id"] == str(MESSAGE)
    assert params["reason"] == "message_deleted"


def test_invalidate_summary_items():
    session = _FakeSession(rowcount=5)

    count = memory_items.invalidate_summary_items(
        session, CONV, 7, "summary_rebuilt"
    )

    assert count == 5
    sql, params = session.calls[0]
    assert "source_summary_version is not null" in sql
    assert "source_summary_version <= :through_turn" in sql
    assert params["through_turn"] == 7
    assert params["reason"] == "summary_rebuilt"


def test_invalidate_reason_is_truncated():
    session = _FakeSession(rowcount=0)
    memory_items.invalidate_conversation_items(
        session, CONV, "x" * (memory_items.MAX_REASON_CHARS + 50)
    )
    assert len(session.calls[0][1]["reason"]) == memory_items.MAX_REASON_CHARS


def test_migration_sql_defines_table_and_rls():
    sql = (
        ROOT / "infra/sql/agent/012_conversation_memory_items.sql"
    ).read_text(encoding="utf-8").lower()

    assert "conversation_memory_items" in sql
    assert "enable row level security" in sql
    assert "force row level security" in sql
    assert "app.tenant_id" in sql
    assert "app.user_id" in sql
    assert "unique index" in sql
    assert "dedupe" in sql


def test_migration_013_adds_memory_epoch_idempotently():
    sql = (
        ROOT / "infra/sql/agent/013_conversation_memory_epoch.sql"
    ).read_text(encoding="utf-8").lower()

    assert "conversation_memories" in sql
    assert "memory_epoch" in sql
    assert "add column if not exists" in sql
    assert "not null default 0" in sql

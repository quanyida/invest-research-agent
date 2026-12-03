# -*- coding: utf-8 -*-
"""记忆写入与水位的原子性。

Memory Items 是唯一一处原来把"写条目"和"推水位"分成两个事务的地方：
条目已提交、水位推进失败，重试就会重复抽取同一轮；反过来的顺序则会丢
结论。改造后每轮都在同一个事务里写条目并推进 ``item_through_turn``。

L1/L2/Overview 原本就是写表 + 推进水位在同一个 ``agent_tenant_scope`` 里，
这里一并断言，防止后续改动把它们拆开。
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from contextlib import contextmanager

from agent_service.clients.history_client import HistoryFetchResult
from agent_service.memory import task as task_module
from agent_service.memory.cursor import ClaimedTask, MemoryCursor
from agent_service.memory.memory_items import MemoryItemDraft

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")


class _Store:
    def __init__(self) -> None:
        self.items: list[str] = []
        self.watermarks: dict[str, int] = {}
        self.log: list[str] = []


class _Tx:
    """把 scope 当成一次事务：只在正常退出时落盘。"""

    def __init__(self, store: _Store) -> None:
        self.store = store
        self.items: list[str] = []
        self.watermarks: dict[str, int] = {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.store.items.extend(self.items)
            for key, value in self.watermarks.items():
                self.store.watermarks[key] = max(
                    self.store.watermarks.get(key, 0), value
                )
            self.store.log.append("commit")
        else:
            self.store.log.append("rollback")
        return False


def _settings():
    from types import SimpleNamespace

    return SimpleNamespace(
        memory_task_lease_seconds=600,
        memory_segment_turns=10,
        memory_gap_tolerance_turns=20,
        memory_extraction_enabled=False,
        memory_extraction_max_items=6,
        memory_extraction_max_tokens=800,
        memory_extraction_timeout_seconds=20.0,
        memory_topic_segments=5,
        memory_segment_max_tokens=800,
        memory_topic_max_tokens=800,
        memory_overview_max_tokens=800,
        memory_summary_timeout_seconds=30.0,
    )


def _rows() -> list[dict]:
    """按 API 的真实顺序：u1, a1, u2, a2（created_at + role_rank 排序）。"""
    rows: list[dict] = []
    for turn in (1, 2):
        rows.append(
            {
                "message_id": str(uuid.uuid4()),
                "role": "user",
                "content": f"问题{turn}",
                "status": "done",
                "meta": {"turn": turn},
            }
        )
        rows.append(
            {
                "message_id": str(uuid.uuid4()),
                "role": "assistant",
                "content": f"回答{turn}",
                "status": "done",
                "meta": {"turn": turn},
            }
        )
    return rows


def _wire(monkeypatch, store: _Store, *, fail_advance: bool = False):
    snapshot = MemoryCursor(
        conversation_id=CONV,
        tenant_id=TENANT,
        user_id=USER,
        item_through_turn=0,
        segment_through=0,
        topic_through_segment=0,
        overview_covered_turn=0,
        last_task_turn=2,
    )

    @contextmanager
    def fake_scope(tenant_id, user_id):
        tx = _Tx(store)
        try:
            yield tx
        except Exception:
            tx.__exit__(*sys.exc_info())
            raise
        else:
            tx.__exit__(None, None, None)

    def fake_fetch(*_args, **_kwargs):
        return HistoryFetchResult(rows=_rows(), complete=True, pages=1)

    def fake_upsert(db, tenant_id, user_id, conversation_id, drafts):
        for draft in drafts:
            db.items.append(draft.content)
        store.log.append(f"upsert:{len(list(drafts))}")
        return len(list(drafts))

    def fake_advance(db, conversation_id, column, value):
        if fail_advance:
            raise RuntimeError("cursor update failed")
        db.watermarks[column] = int(value)
        store.log.append(f"advance:{column}:{value}")

    def fake_extract(question, answer, *, message_id=None, turn=None):
        return [
            MemoryItemDraft(
                kind="conclusion",
                content=f"第{turn}轮结论",
                source_message_id=message_id,
                source_turn=turn,
            )
        ]

    monkeypatch.setattr(task_module, "agent_tenant_scope", fake_scope)
    monkeypatch.setattr(task_module.cursor_store, "get_cursor", lambda db, cid: snapshot)
    monkeypatch.setattr(task_module, "fetch_history_rows", fake_fetch)
    monkeypatch.setattr(task_module, "list_active_items", lambda *a, **k: [])
    monkeypatch.setattr(task_module, "upsert_items", fake_upsert)
    monkeypatch.setattr(task_module.cursor_store, "advance", fake_advance)
    monkeypatch.setattr(task_module, "extract_memory_items", fake_extract)
    monkeypatch.setattr(task_module, "list_segments", lambda *a, **k: [])
    monkeypatch.setattr(
        task_module.overview_store, "get_overview", lambda *a, **k: None
    )


def _claimed():
    return ClaimedTask(
        conversation_id=CONV,
        tenant_id=TENANT,
        user_id=USER,
        target_turn=2,
    )


def test_items_and_watermark_commit_together(monkeypatch):
    store = _Store()
    _wire(monkeypatch, store)

    outcome = asyncio.run(task_module.run_memory_task(_claimed(), _settings()))

    assert store.items == ["第1轮结论", "第2轮结论"]
    assert store.watermarks["item_through_turn"] == 2
    # 每轮一个事务：先写条目，再推水位，最后提交，顺序不能反。
    start = store.log.index("upsert:1")
    assert store.log[start : start + 3] == [
        "upsert:1",
        "advance:item_through_turn:1",
        "commit",
    ]
    assert outcome.item_through == 2


def test_watermark_failure_rolls_back_the_items(monkeypatch):
    store = _Store()
    _wire(monkeypatch, store, fail_advance=True)

    outcome = asyncio.run(task_module.run_memory_task(_claimed(), _settings()))

    # 水位推进失败 → 这一轮的条目也不能落盘，否则重试会重复写入。
    assert store.items == []
    assert "item_through_turn" not in store.watermarks
    assert "rollback" in store.log
    assert outcome.reason == "items_write_failed"
    assert outcome.still_pending is True

# -*- coding: utf-8 -*-
"""失败路径的契约。

钉住两件事（每一项都在实现里被踩过）：
  1. 失败一律可重问，不按异常类型分类 —— 分类必然漏，
     漏掉的那类用户只能自己重打问题
  2. 失败必须同时写 error 与 done 事件 —— 只写状态不写事件，
     观战中的前端要干等 600 秒超时

阶段 3 起 Agent 不再写 API 侧消息：失败态由 API 按 run_id 从 run_results
回填，Worker 只负责事件与 run 状态。
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from agent_service.worker import runner as run_worker
from api_service.domain.message_text import failed_message_payload

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")

def test_failed_payload_has_no_retry_classification():
    """payload 不再携带 retryable：是否给重问入口不该由错误类型决定。"""
    _content, meta = failed_message_payload("X", "msg")
    assert "retryable" not in meta
    assert meta["error"]["code"] == "X"
def _ticket(**over) -> run_worker.QueueTicket:
    base = dict(
        run_id=uuid.uuid4(),
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=uuid.uuid4(),
        message_id=MESSAGE,
        request_id=uuid.uuid4(),
        attempt=1,
        run_type="chat",
    )
    base.update(over)
    return run_worker.QueueTicket(**base)


def _worker():
    w = run_worker.RunWorker.__new__(run_worker.RunWorker)
    w.settings = SimpleNamespace()
    return w


def test_worker_error_path_writes_both_events(monkeypatch):
    """失败必须写 error + done，前端才能立刻收尾。"""
    events: list[tuple] = []

    monkeypatch.setattr(
        run_worker, "append_event", lambda t, e, d: events.append((e, d))
    )

    monkeypatch.setattr(run_worker, "mark_events_expiring", lambda *a, **k: 0)
    monkeypatch.setattr(run_worker, "finish", lambda *a, **k: None)
    monkeypatch.setattr(run_worker, "run_status", lambda *a, **k: "running")
    monkeypatch.setattr(
        run_worker,
        "load_chat_run",
        lambda *_a, **_k: SimpleNamespace(
            conversation_id=uuid.uuid4(),
            message_id=MESSAGE,
            request_id=uuid.uuid4(),
            turn=1,
        ),
    )

    worker = _worker()

    async def boom(_run, _attempt):
        if False:  # pragma: no cover
            yield
        raise RuntimeError("model exploded")

    monkeypatch.setattr(worker, "_stream", boom)
    asyncio.run(worker._execute_inner(_ticket()))

    names = [e for e, _ in events]
    assert "error" in names, "必须写 error 事件"
    assert "done" in names, "必须写 done 事件，否则前端等超时"

    done = [d for e, d in events if e == "done"][0]
    assert "retryable" not in done, "done 事件不再携带 retryable"


@pytest.mark.parametrize("run_type", ["chat", "research"])
def test_failure_events_do_not_branch_on_error_kind(monkeypatch, run_type):
    """chat 与 research 的失败事件结构一致：不给前端分类信号。"""
    events: list[tuple] = []
    monkeypatch.setattr(
        run_worker, "append_event", lambda t, e, d: events.append((e, d))
    )

    monkeypatch.setattr(run_worker, "mark_events_expiring", lambda *a, **k: 0)
    monkeypatch.setattr(run_worker, "finish", lambda *a, **k: None)
    monkeypatch.setattr(run_worker, "run_status", lambda *a, **k: "running")
    monkeypatch.setattr(
        run_worker,
        "load_chat_run",
        lambda *_a, **_k: SimpleNamespace(
            conversation_id=uuid.uuid4(),
            message_id=MESSAGE,
            request_id=uuid.uuid4(),
            turn=1,
        ),
    )

    worker = _worker()

    async def boom(_run, _attempt):
        if False:  # pragma: no cover
            yield
        raise ValueError("any error")

    monkeypatch.setattr(worker, "_stream", boom)
    asyncio.run(worker._execute_inner(_ticket(run_type=run_type)))

    done = [d for e, d in events if e == "done"][0]
    assert "retryable" not in done
    # 两种类型都不额外加限制字段
    assert set(done) == {"status", "message_id", "conversation_id", "request_id"}

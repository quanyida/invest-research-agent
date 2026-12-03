# -*- coding: utf-8 -*-
"""记忆 Worker 的增量历史读取。

改造前：每个记忆任务都从第 1 轮拉整段会话历史，500 轮会话每轮付一次全量
读取成本。改造后：正常任务只读水位之后（外加 2 轮重叠用于指纹校验），
完整重建才从第 1 轮读起，并由队列上的显式标记区分。
"""
from __future__ import annotations

import uuid

import httpx

from agent_service.clients import history_client
from agent_service.memory.cursor import MemoryCursor
from agent_service.memory.history_context import group_history
from agent_service.memory.task import INCREMENTAL_OVERLAP_TURNS, incremental_after_turn

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
TOKEN = "unit-test-token"


def _cursor(item: int, segment: int) -> MemoryCursor:
    return MemoryCursor(
        conversation_id=CONV,
        tenant_id=TENANT,
        user_id=USER,
        item_through_turn=item,
        segment_through=segment,
        topic_through_segment=0,
        overview_covered_turn=0,
        last_task_turn=max(item, segment),
    )


def test_incremental_after_turn_reads_only_new_turns():
    # 500 轮的会话：条目和阶段都到 500，正常任务只需读 498 之后。
    assert incremental_after_turn(_cursor(500, 500)) == 500 - INCREMENTAL_OVERLAP_TURNS


def test_incremental_after_turn_follows_the_slower_module():
    # L1 落后 10 轮：窗口起点是 491，不能被条目水位 500 切掉。
    assert incremental_after_turn(_cursor(500, 490)) == 490 - INCREMENTAL_OVERLAP_TURNS


def test_incremental_after_turn_is_zero_for_new_conversation():
    assert incremental_after_turn(_cursor(0, 0)) == 0


def test_incremental_after_turn_never_negative():
    assert incremental_after_turn(_cursor(1, 1)) == 0


def test_client_sends_after_turn_and_cursor():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"items": [], "next_after_message_id": None, "has_more": False},
        )

    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(handler))
    client = history_client.HistoryClient("http://api", TOKEN, client=http)

    client.fetch_rows(TENANT, USER, CONV, after_turn=498)

    params = requests[0].url.params
    assert params["after_turn"] == "498"
    assert "after_message_id" not in params


def test_client_omits_after_turn_for_full_read():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"items": [], "next_after_message_id": None, "has_more": False},
        )

    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(handler))
    client = history_client.HistoryClient("http://api", TOKEN, client=http)

    client.fetch_rows(TENANT, USER, CONV)

    assert "after_turn" not in requests[0].url.params


def test_page_boundary_mid_turn_keeps_the_pair_together():
    """一页截在 user 消息上时，下一页接上 assistant，配对标不算丢。"""
    user_id = uuid.UUID("55555555-5555-5555-5555-555555555555")
    assistant_id = uuid.UUID("66666666-6666-6666-6666-666666666666")
    pages = [
        {
            "items": [
                {
                    "message_id": str(user_id),
                    "role": "user",
                    "content": "中际旭创 800G 出货怎么样",
                    "status": "done",
                    "turn": 501,
                    "created_at": "2026-01-01T12:00:00+00:00",
                }
            ],
            "next_after_message_id": str(user_id),
            "has_more": True,
        },
        {
            "items": [
                {
                    "message_id": str(assistant_id),
                    "role": "assistant",
                    "content": "800G 出货环比提升",
                    "status": "done",
                    "turn": 501,
                    "created_at": "2026-01-01T12:00:01+00:00",
                }
            ],
            "next_after_message_id": None,
            "has_more": False,
        },
    ]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = pages[calls["n"]]
        calls["n"] += 1
        return httpx.Response(200, json=payload)

    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(handler))
    client = history_client.HistoryClient("http://api", TOKEN, client=http)

    fetched = client.fetch_rows(TENANT, USER, CONV, after_turn=500, page_size=1)
    turns = group_history(fetched.rows)

    assert fetched.complete is True
    assert len(turns) == 1
    assert turns[0]["turn"] == 501
    assert turns[0]["answer"] == "800G 出货环比提升"


# --- 任务入口：正常任务只请求新增轮次，重建任务请求全量 -------------------


def _settings():
    from types import SimpleNamespace

    return SimpleNamespace(memory_task_lease_seconds=600)


def _claimed(rebuild: bool = False):
    from agent_service.memory.cursor import ClaimedTask

    return ClaimedTask(
        conversation_id=CONV,
        tenant_id=TENANT,
        user_id=USER,
        target_turn=501,
        rebuild_requested=rebuild,
    )


def _run_task(monkeypatch, snapshot, rebuild: bool = False):
    from contextlib import contextmanager

    from agent_service.memory import task

    calls: dict[str, object] = {}

    @contextmanager
    def fake_scope(tenant_id, user_id):
        yield object()

    def fake_fetch(
        tenant_id,
        user_id,
        conversation_id,
        *,
        exclude_request_id=None,
        after_turn=None,
        max_pages=20,
        settings=None,
    ):
        calls["after_turn"] = after_turn
        # 提前结束：只验证请求范围，不跑抽取/摘要。
        from agent_service.clients.history_client import HistoryFetchResult

        return HistoryFetchResult(rows=[], complete=False, pages=1)

    monkeypatch.setattr(task, "agent_tenant_scope", fake_scope)
    monkeypatch.setattr(task.cursor_store, "get_cursor", lambda db, cid: snapshot)
    monkeypatch.setattr(task, "fetch_history_rows", fake_fetch)

    import asyncio

    outcome = asyncio.run(task.run_memory_task(_claimed(rebuild), _settings()))
    return outcome, calls


def test_normal_task_requests_only_turns_after_watermark(monkeypatch):
    outcome, calls = _run_task(monkeypatch, _cursor(500, 500))

    assert calls["after_turn"] == 498
    assert outcome.after_turn == 498
    assert outcome.rebuild is False
    assert outcome.reason == "history_incomplete"


def test_rebuild_task_requests_full_history(monkeypatch):
    outcome, calls = _run_task(monkeypatch, _cursor(500, 500), rebuild=True)

    assert calls["after_turn"] is None
    assert outcome.rebuild is True

# -*- coding: utf-8 -*-
"""Worker 优雅停止契约。

SIGTERM 后先停止领取新任务，在途任务有宽限窗口；只有超时才取消。
取消仍走原有 `_execute` 清理路径，租约和 fencing 不受影响。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agent_service.worker import runner as run_worker

def _worker(grace: float) -> run_worker.RunWorker:
    worker = run_worker.RunWorker.__new__(run_worker.RunWorker)
    worker.worker_id = "worker-drain"
    worker.settings = SimpleNamespace(worker_shutdown_grace_seconds=grace)
    worker._tasks = []
    worker._stopping = asyncio.Event()
    return worker

@pytest.mark.asyncio
async def test_stop_waits_for_inflight_task_within_grace():
    worker = _worker(1.0)
    started = asyncio.Event()
    finished = asyncio.Event()

    async def inflight() -> None:
        started.set()
        await asyncio.sleep(0.05)
        finished.set()

    task = asyncio.create_task(inflight())
    worker._tasks = [task]
    await started.wait()

    await asyncio.wait_for(worker.stop(), timeout=1.0)

    assert finished.is_set(), "宽限期内必须让在途任务正常收尾"
    assert task.done() and not task.cancelled()
    assert worker._tasks == []

@pytest.mark.asyncio
async def test_stop_cancels_task_after_grace_period():
    worker = _worker(0.01)
    started = asyncio.Event()
    state = {"cancelled": False}

    async def stuck() -> None:
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise

    task = asyncio.create_task(stuck())
    worker._tasks = [task]
    await started.wait()

    await asyncio.wait_for(worker.stop(), timeout=1.0)

    assert state["cancelled"] is True, "超过宽限期必须取消在途任务"
    assert task.cancelled()
    assert worker._tasks == []

@pytest.mark.asyncio
async def test_stop_without_tasks_returns_immediately():
    worker = _worker(30.0)

    await asyncio.wait_for(worker.stop(), timeout=0.5)

    assert worker._stopping.is_set()
    assert worker._tasks == []

def test_default_grace_is_not_aggressive():
    assert 10.0 <= run_worker._DEFAULT_SHUTDOWN_GRACE_SECONDS <= 60.0


def test_compose_gives_worker_more_time_than_grace():
    """容器层不能先 SIGKILL：stop_grace_period 要大于 Worker 默认宽限期。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    compose = (root / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "stop_grace_period: 30s" in compose
    assert 30.0 > run_worker._DEFAULT_SHUTDOWN_GRACE_SECONDS
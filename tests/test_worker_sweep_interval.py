# -*- coding: utf-8 -*-
"""Worker 维护任务的执行间隔契约。

sweep 是跨租户 `for update skip locked` 扫描，必须与 50ms 的 claim 轮询解耦；
过期事件清理保持自己的 600s 间隔。两条路径互不牵连。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_service.worker import runner as run_worker

class Clock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

def _worker(monkeypatch, clock: Clock, *, sweep_interval: float = 5.0,
            purge_interval: float = 600.0):
    calls = {"sweep": 0, "purge": 0}

    def fake_sweep(*_args, **_kwargs):
        calls["sweep"] += 1
        return []

    def fake_purge(*_args, **_kwargs):
        calls["purge"] += 1
        return 0

    monkeypatch.setattr(run_worker, "sweep", fake_sweep)
    monkeypatch.setattr(run_worker, "purge_expired_events", fake_purge)
    monkeypatch.setattr(
        run_worker, "time", SimpleNamespace(monotonic=clock.monotonic)
    )

    worker = run_worker.RunWorker.__new__(run_worker.RunWorker)
    worker.settings = SimpleNamespace(
        run_max_attempts=2,
        run_sweep_interval_seconds=sweep_interval,
        event_purge_interval_seconds=purge_interval,
    )
    return worker, calls

@pytest.mark.asyncio
async def test_first_round_runs_both_maintenance_tasks(monkeypatch):
    clock = Clock()
    worker, calls = _worker(monkeypatch, clock)
    timers: dict[str, float] = {}

    await worker._maintain(timers)

    assert calls == {"sweep": 1, "purge": 1}
    assert timers == {"sweep": 1000.0, "purge": 1000.0}

@pytest.mark.asyncio
async def test_sweep_waits_for_its_own_interval(monkeypatch):
    clock = Clock()
    worker, calls = _worker(monkeypatch, clock)
    timers: dict[str, float] = {}

    await worker._maintain(timers)
    clock.advance(1.0)
    await worker._maintain(timers)
    assert calls["sweep"] == 1, "1s 内不能重复扫租约"

    clock.advance(4.0)  # 距上次 5s
    await worker._maintain(timers)
    assert calls["sweep"] == 2

    clock.advance(4.9)
    await worker._maintain(timers)
    assert calls["sweep"] == 2
    clock.advance(0.1)
    await worker._maintain(timers)
    assert calls["sweep"] == 3

@pytest.mark.asyncio
async def test_purge_keeps_its_own_interval(monkeypatch):
    clock = Clock()
    worker, calls = _worker(monkeypatch, clock)
    timers: dict[str, float] = {}

    await worker._maintain(timers)
    for _ in range(10):
        clock.advance(5.0)
        await worker._maintain(timers)
    assert calls["sweep"] == 11
    assert calls["purge"] == 1, "600s 内只清理一次"

    clock.advance(550.0)
    await worker._maintain(timers)
    assert calls["purge"] == 2

@pytest.mark.asyncio
async def test_missing_setting_falls_back_to_default_interval(monkeypatch):
    """旧 settings / 测试假对象没有新字段时用模块默认值，不能抛 AttributeError。"""
    clock = Clock()
    worker, calls = _worker(monkeypatch, clock)
    del worker.settings.run_sweep_interval_seconds
    timers: dict[str, float] = {}

    await worker._maintain(timers)
    clock.advance(1.0)
    await worker._maintain(timers)
    assert calls["sweep"] == 1
    clock.advance(run_worker.RUN_SWEEP_INTERVAL_SECONDS)
    await worker._maintain(timers)
    assert calls["sweep"] == 2

@pytest.mark.asyncio
async def test_loop_does_not_sweep_every_poll(monkeypatch):
    """三次 1s 轮询内 sweep 只跑一次，计时跨迭代保持。"""
    import asyncio

    clock = Clock()
    worker, calls = _worker(monkeypatch, clock)
    worker.worker_id = "worker-a"
    worker.settings.run_queue_poll_seconds = 1.0
    worker._stopping = asyncio.Event()
    worker._tasks = [asyncio.current_task()]  # 让本协程成为维护协程

    monkeypatch.setattr(run_worker, "claim", lambda *a, **k: None)

    iterations = {"n": 0}

    async def fake_sleep(_seconds):
        iterations["n"] += 1
        clock.advance(1.0)
        if iterations["n"] >= 3:
            worker._stopping.set()

    monkeypatch.setattr(worker, "_sleep", fake_sleep)

    await worker._loop("chat")

    assert iterations["n"] == 3
    assert calls["sweep"] == 1
    assert calls["purge"] == 1

def test_default_sweep_interval_is_low_frequency():
    assert 5.0 <= run_worker.RUN_SWEEP_INTERVAL_SECONDS <= 10.0
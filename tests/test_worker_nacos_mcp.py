# -*- coding: utf-8 -*-
"""Worker 启动时必须把本地 Nacos 快照里的 MCP 应用到空 Manager。

`refresh(force=True)` 返回 False 只代表远端目录没有变化，不代表运行中的
MCPManager 已经加载过这些配置。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agent_service.core import nacos_source
from agent_service.worker import runner as run_worker


class _FakeSource:
    enabled = True

    def __init__(self) -> None:
        self.refreshed = False
        self._configs = [object()]

    def refresh(self, *, force: bool = False) -> bool:
        self.refreshed = True
        return False

    def mcp_configs(self) -> list[object]:
        return list(self._configs)


class _FakeManager:
    def __init__(self) -> None:
        self.calls: list[list[object]] = []

    async def apply_configs(self, configs: list[object]) -> dict[str, int]:
        self.calls.append(list(configs))
        return {"added": len(configs), "removed": 0, "changed": 0}


def test_apply_nacos_mcp_runs_even_when_refresh_reports_no_change(monkeypatch) -> None:
    source = _FakeSource()
    manager = _FakeManager()
    monkeypatch.setattr(nacos_source, "get_capability_source", lambda settings: source)

    worker = run_worker.RunWorker.__new__(run_worker.RunWorker)
    worker.settings = SimpleNamespace()
    worker._mcp_manager = manager

    asyncio.run(worker._apply_nacos_mcp(force=True))

    assert source.refreshed is True
    assert manager.calls == [source.mcp_configs()]
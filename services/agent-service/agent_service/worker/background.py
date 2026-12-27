"""Lifecycle for Agent service background jobs, independent of RunWorker."""
import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


class BackgroundWorkerSupervisor:
    def __init__(self) -> None:
        self._workers: dict[str, Callable[[asyncio.Event], Awaitable[None]]] = {}
        self._tasks: list[asyncio.Task] = []
        self._stopping = asyncio.Event()

    def register(self, name: str, worker: Callable[[asyncio.Event], Awaitable[None]]) -> None:
        if name in self._workers or self._tasks:
            raise ValueError(f"Cannot register background worker {name!r}")
        self._workers[name] = worker

    async def _run(self, name, worker) -> None:
        while not self._stopping.is_set():
            try:
                await worker(self._stopping)
                if self._stopping.is_set():
                    return
                logger.error("background worker %s exited unexpectedly", name)
            except Exception as exc:
                logger.error("background worker %s crashed (%s)", name, type(exc).__name__)
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=2)
            except TimeoutError:
                pass

    async def start(self) -> None:
        if self._tasks:
            return
        self._stopping.clear()
        self._tasks = [
            asyncio.create_task(self._run(name, worker), name=name)
            for name, worker in self._workers.items()
        ]

    async def stop(self, grace: float = 30) -> None:
        self._stopping.set()
        if not self._tasks:
            return
        _, pending = await asyncio.wait(self._tasks, timeout=max(0, grace))
        for task in pending:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

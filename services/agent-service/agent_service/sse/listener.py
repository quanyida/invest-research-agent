"""session_events 的 PostgreSQL LISTEN 唤醒器。

Worker 批量写入事件时，``010_session_events_notify.sql`` 里的语句级触发器在
事务提交时发 ``pg_notify('run_events', run_id)``。这里用一个后台线程常驻
``LISTEN``，收到 run_id 后唤醒对应的事件循环等待者。

可靠性约束：

- 通知只是加速手段。Gateway 每次被唤醒后仍然回表读取 ``session_events``，
  通知丢失、重复或进程重启都不会造成事件缺失；Gateway 同时保留低频轮询。
- LISTEN 连接断开后按指数退避重连，不影响已经建立的 SSE 流。
- 线程是 daemon 且所有异常都被吞掉并记录，数据库不可用时 Gateway 继续走轮询。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections import deque
from typing import Deque

from sqlalchemy.engine import make_url

from agent_service.core.config import get_settings

logger = logging.getLogger(__name__)

CHANNEL = "run_events"
_LISTEN_TIMEOUT_SECONDS = 1.0
_RECONNECT_MAX_SECONDS = 30.0
_PENDING_MAX = 2048

def dsn_from_url(url: str) -> str:
    """把 SQLAlchemy URL 转成 psycopg 直连 DSN（保留账号、参数）。"""
    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql":
        raise ValueError(f"event listener requires postgresql, got {parsed.drivername}")
    return parsed.set(drivername="postgresql").render_as_string(hide_password=False)

class RunEventListener:
    """进程内单例：后台线程 LISTEN，事件循环侧 ``wait()``。"""

    def __init__(self, dsn: str, *, reconnect_seconds: float = 2.0) -> None:
        self._dsn = dsn
        self._reconnect_seconds = max(0.2, float(reconnect_seconds))
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        # 通知先于等待者到达时暂存 run_id；deque 有界，最坏情况只是多读一次表。
        self._pending: Deque[str] = deque(maxlen=_PENDING_MAX)
        # 同一个 run 可能有多个 SSE 客户端同时追尾，通知要唤醒全部等待者。
        self._waiters: dict[str, set[asyncio.Event]] = {}
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._thread is not None:
            return
        self._loop = loop
        thread = threading.Thread(
            target=self._thread_main, name="run-events-listen", daemon=True
        )
        self._thread = thread
        thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _deliver(self, run_id: str) -> None:
        """只在事件循环线程执行。"""
        waiters = self._waiters.get(run_id)
        if waiters:
            for waiter in waiters:
                waiter.set()
        else:
            self._pending.append(run_id)

    def _thread_main(self) -> None:
        try:
            import psycopg
        except Exception:
            logger.warning("psycopg unavailable; event listener disabled", exc_info=True)
            return
        delay = self._reconnect_seconds
        while not self._stop.is_set():
            try:
                with psycopg.connect(
                    self._dsn, autocommit=True, connect_timeout=5
                ) as conn:
                    conn.execute(f"listen {CHANNEL}")
                    self._connected = True
                    delay = self._reconnect_seconds
                    logger.info("listening for %s notifications", CHANNEL)
                    while not self._stop.is_set():
                        for notify in conn.notifies(timeout=_LISTEN_TIMEOUT_SECONDS):
                            payload = str(notify.payload or "").strip()
                            if not payload or self._loop is None:
                                continue
                            self._loop.call_soon_threadsafe(self._deliver, payload)
            except Exception as exc:
                self._connected = False
                if self._stop.is_set():
                    break
                logger.warning(
                    "run_events LISTEN failed (%s); polling fallback continues", exc
                )
                self._stop.wait(delay)
                delay = min(_RECONNECT_MAX_SECONDS, delay * 2)
        self._connected = False

    async def wait(self, run_id: str, timeout: float) -> bool:
        """等到该 run 的插入通知，或超时；返回是否被通知唤醒。"""
        key = str(run_id)
        if key in self._pending:
            with contextlib.suppress(ValueError):
                self._pending.remove(key)
            return True
        waiter = asyncio.Event()
        waiters = self._waiters.setdefault(key, set())
        waiters.add(waiter)
        try:
            await asyncio.wait_for(waiter.wait(), timeout=max(0.01, float(timeout)))
            return True
        except (asyncio.TimeoutError, TimeoutError):
            return False
        finally:
            waiters.discard(waiter)
            if not waiters:
                self._waiters.pop(key, None)

_listener: RunEventListener | None = None
_listener_loop: asyncio.AbstractEventLoop | None = None

def ensure_listener() -> RunEventListener | None:
    """获取（首次调用时启动）监听器；配置关闭或初始化失败返回 None。"""
    global _listener, _listener_loop
    settings = get_settings()
    if not getattr(settings, "event_listen_enabled", True):
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    if _listener is not None and _listener_loop is loop:
        return _listener
    if _listener is not None:
        # 事件循环换了（热重载/测试）：旧线程的 call_soon_threadsafe 已不可用。
        _listener.stop()
    try:
        dsn = dsn_from_url(get_settings().agent_database_url)
    except Exception:
        logger.warning("cannot build LISTEN dsn; polling fallback only", exc_info=True)
        return None
    reconnect = float(getattr(settings, "event_listen_reconnect_seconds", 2.0))
    listener = RunEventListener(dsn, reconnect_seconds=reconnect)
    listener.start(loop)
    _listener = listener
    _listener_loop = loop
    return listener

def stop_listener() -> None:
    global _listener, _listener_loop
    if _listener is not None:
        _listener.stop()
    _listener = None
    _listener_loop = None
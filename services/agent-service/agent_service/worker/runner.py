from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import time
import uuid
from typing import Any, AsyncIterator

from sqlalchemy import text

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.clients.history_client import fetch_history_rows
from agent_service.agents.loop import AgentLoop, ChatRun
from agent_service.infrastructure.events.persist import RunFenced
from agent_service.infrastructure.queue.run_queue import (
    QueueTicket,
    append_event,
    append_events,
    claim,
    finish,
    mark_events_expiring,
    owns_run,
    purge_expired_events,
    renew_lease,
    run_status,
    sweep,
)
from agent_service.core.config import Settings, get_settings
from agent_service.infrastructure.database.session import agent_tenant_scope as tenant_scope

logger = logging.getLogger(__name__)

_LEGACY_DONE = object()
EVENT_PURGE_INTERVAL_SECONDS = 600.0
# 租约回收是跨租户的 `for update skip locked` 扫描，不能跟着 50ms 的 claim
# 轮询每轮执行；独立成低频间隔，兼顾故障恢复延迟与数据库开销。
RUN_SWEEP_INTERVAL_SECONDS = 5.0
# SIGTERM 后先停止领取新任务，给在途 Chat/Research 留出收尾窗口；
# 超过宽限期仍未完成才取消，租约与 fencing 继续保证接管安全。
_DEFAULT_SHUTDOWN_GRACE_SECONDS = 20.0
# 真流式下 delta 很密，落事件表前合并成小块，避免一轮产生上千行。
_DELTA_FLUSH_CHARS = 200
# 时间阈值：低速生成时也要按这个间隔落一次，否则正文长时间只在内存里，
# 观战的 SSE 看不到进度，进程被杀时丢的内容也更多。
_DELTA_FLUSH_INTERVAL_SECONDS = 1.0

_DEFAULT_EVENT_RETENTION_HOURS = 24

def _retention_hours(settings: Settings, run_type: str) -> int:
    """按任务类型取事件保留时长；假 settings 缺字段时回退默认值。"""
    attr = (
        "event_retention_chat_hours"
        if run_type == "chat"
        else "event_retention_research_hours"
    )
    return int(getattr(settings, attr, _DEFAULT_EVENT_RETENTION_HOURS))

def _next_event(iterator: Any) -> Any:
    try:
        return next(iterator)
    except StopIteration:
        return _LEGACY_DONE

async def _drain(*tasks: asyncio.Task[Any]) -> None:
    """取消未结束的子任务并回收，避免悬挂任务与「异常未取回」警告。"""
    for task in tasks:
        if not task.done():
            task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)

def load_chat_run(ticket: QueueTicket, settings: Settings | None = None) -> ChatRun | None:
    """还原本轮对话；消息状态由 API 侧按 run_id 回填。

    阶段 2 增量 B 起不再回查 ``messages``：问题和轮次在创建 run 时写入
    ``chat_runs.question/turn``。``settings`` 参数保留，兼容既有调用方。
    """
    del settings
    with tenant_scope(ticket.tenant_id, ticket.user_id) as db:
        row = db.execute(
            text(
                "select question, turn from chat_runs"
                " where id = :id and tenant_id = :tenant_id and user_id = :user_id"
            ),
            {
                "id": str(ticket.run_id),
                "tenant_id": str(ticket.tenant_id),
                "user_id": str(ticket.user_id),
            },
        ).mappings().first()
        question = str(row.get("question") or "").strip() if row is not None else ""
        if not question:
            return None

        turn = int(row.get("turn") or 1)

    return ChatRun(
        tenant_id=ticket.tenant_id,
        user_id=ticket.user_id,
        conversation_id=ticket.conversation_id,
        message_id=ticket.message_id,
        request_id=ticket.request_id,
        question=question,
        history=[],
        turn=max(1, turn),
        run_id=ticket.run_id,
        worker_id=ticket.worker_id,
        attempt=ticket.attempt,
    )
class RunWorker:
    """单进程内的 durable queue worker；多实例靠 SKIP LOCKED 协作。

    分两组协程消费：chat 快进快出、research 长跑。两组额度独立，
    一个 40 分钟的深度研究占满自己的槽，不会挡住普通聊天。
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._tasks: list[asyncio.Task[None]] = []
        self._stopping = asyncio.Event()
        self._mcp_manager: Any = None

    async def _start_mcp(self) -> None:
        try:
            from agent_service.mcp.manager import get_mcp_manager

            self._mcp_manager = get_mcp_manager(self.settings)
            await self._mcp_manager.start()
        except Exception:  # noqa: BLE001 - MCP 不可用不能阻止 Worker 执行
            logger.exception("mcp manager start failed; continuing without mcp")
            self._mcp_manager = None

    async def _stop_mcp(self) -> None:
        manager = getattr(self, "_mcp_manager", None)
        self._mcp_manager = None
        if manager is None:
            return
        try:
            await manager.stop()
        except Exception:  # noqa: BLE001
            logger.exception("mcp manager stop failed")

    async def start(self) -> None:
        if self._tasks:
            return
        await self._start_mcp()
        chat_n = max(1, int(self.settings.chat_concurrency))
        research_n = max(1, int(self.settings.research_concurrency))
        for i in range(chat_n):
            self._tasks.append(
                asyncio.create_task(self._loop("chat"), name=f"worker-chat-{i}")
            )
        for i in range(research_n):
            self._tasks.append(
                asyncio.create_task(self._loop("research"), name=f"worker-research-{i}")
            )
        memory_n = 0
        if bool(getattr(self.settings, "memory_async_write", False)):
            from agent_service.memory.task import memory_loop

            memory_n = 2
            for i in range(memory_n):
                self._tasks.append(
                    asyncio.create_task(
                        memory_loop(self.settings, self._stopping),
                        name=f"worker-memory-{i}",
                    )
                )
        logger.info(
            "run worker started: %s (chat=%s research=%s memory=%s)",
            self.worker_id,
            chat_n,
            research_n,
            memory_n,
        )

    async def stop(self) -> None:
        """先停止领取新任务，给在途任务留出收尾窗口，超时才取消。"""
        self._stopping.set()
        tasks = list(self._tasks)
        if not tasks:
            self._tasks = []
            await self._stop_mcp()
            logger.info("run worker stopped: %s", self.worker_id)
            return

        grace = max(
            0.0,
            float(
                getattr(
                    self.settings,
                    "worker_shutdown_grace_seconds",
                    _DEFAULT_SHUTDOWN_GRACE_SECONDS,
                )
            ),
        )
        if grace > 0:
            _done, pending = await asyncio.wait(tasks, timeout=grace)
        else:
            pending = set(tasks)
        for task in pending:
            task.cancel()
        # 取消后再收一遍；return_exceptions 防止把正常取消当成未取回异常。
        await asyncio.gather(*tasks, return_exceptions=True)
        if pending:
            logger.warning(
                "run worker forced shutdown after %.1fs grace: %s",
                grace,
                self.worker_id,
            )
        self._tasks = []
        await self._stop_mcp()
        logger.info("run worker stopped: %s", self.worker_id)

    async def _sleep(self, seconds: float) -> None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._stopping.wait(), timeout=max(0.05, seconds))

    async def _maintain(self, timers: dict[str, float]) -> None:
        """按各自间隔执行租约回收与过期事件清理。

        ``timers`` 由调用方的轮询循环持有；首次进入时两个计时都是 0，
        因此启动后第一轮就会执行一次维护。
        """
        now = time.monotonic()

        sweep_interval = float(
            getattr(
                self.settings,
                "run_sweep_interval_seconds",
                RUN_SWEEP_INTERVAL_SECONDS,
            )
        )
        if now - timers.get("sweep", 0.0) >= sweep_interval:
            timers["sweep"] = now
            recovered = await asyncio.to_thread(
                sweep,
                self.settings.run_max_attempts,
                chat_retention_hours=_retention_hours(self.settings, "chat"),
                research_retention_hours=_retention_hours(self.settings, "research"),
            )
            for ticket, state in recovered:
                logger.warning(
                    "run %s recovered by lease sweep (type=%s attempt=%s state=%s)",
                    ticket.run_id,
                    ticket.run_type,
                    ticket.attempt,
                    state,
                )

        purge_interval = float(
            getattr(
                self.settings,
                "event_purge_interval_seconds",
                EVENT_PURGE_INTERVAL_SECONDS,
            )
        )
        if now - timers.get("purge", 0.0) >= purge_interval:
            timers["purge"] = now
            purged = await asyncio.to_thread(purge_expired_events)
            if purged:
                logger.info("purged %s expired session event(s)", purged)

    async def _loop(self, run_type: str) -> None:
        # 维护类任务只让 chat 组的第 0 个协程做，避免 N 个协程重复扫库。
        is_maintenance = run_type == "chat" and asyncio.current_task() is self._tasks[0]
        timers: dict[str, float] = {}
        while not self._stopping.is_set():
            try:
                if is_maintenance:
                    await self._maintain(timers)

                ticket = await asyncio.to_thread(
                    claim,
                    self.worker_id,
                    self.settings.run_lease_seconds,
                    run_type,
                )
                if ticket is None:
                    await self._sleep(self.settings.run_queue_poll_seconds)
                    continue
                await self._execute(ticket)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("run worker loop failed (%s)", run_type)
                await self._sleep(1.0)

    async def _execute(self, ticket: QueueTicket) -> None:
        """执行一条任务；心跳与执行互为守卫。

        心跳续租失败意味着任务已被别的 Worker 接管，必须立刻取消执行协程，
        否则旧 Worker 会继续发起工具调用、继续往同一个 message 写事件。
        反过来执行先结束时先停心跳，避免它在终态之后续租失败刷告警。
        """
        execution = asyncio.create_task(
            self._execute_inner(ticket), name=f"execute-{ticket.run_id}"
        )
        heartbeat = asyncio.create_task(
            self._heartbeat(ticket), name=f"heartbeat-{ticket.run_id}"
        )
        try:
            waiting: set[asyncio.Task[Any]] = {execution, heartbeat}
            while True:
                done, waiting = await asyncio.wait(
                    waiting, return_when=asyncio.FIRST_COMPLETED
                )
                if execution in done:
                    break
                exc = None if heartbeat.cancelled() else heartbeat.exception()
                if exc is None:
                    # 正常退场：run 已由本 Worker 收尾，等执行写完尾事件即可
                    continue
                await _drain(execution)
                if isinstance(exc, RunFenced):
                    logger.warning(
                        "run %s fenced (attempt=%s worker=%s); execution stopped",
                        ticket.run_id,
                        ticket.attempt,
                        ticket.worker_id,
                    )
                    return
                raise exc
        except asyncio.CancelledError:
            # 外部取消：两个子任务都要收掉，原样抛出，不伪装成 RunFenced。
            await _drain(execution, heartbeat)
            raise
        finally:
            await _drain(heartbeat)
            if not execution.done():
                await _drain(execution)

        if not execution.cancelled():
            exc = execution.exception()
            if exc is not None:
                raise exc

    async def _execute_inner(self, ticket: QueueTicket) -> None:
        run = await asyncio.to_thread(load_chat_run, ticket, self.settings)
        if run is None:
            await asyncio.to_thread(
                finish, ticket.run_id, "failed", error_code="RUN_NOT_FOUND",
                error_message="message or conversation missing",
            )
            return

        done = False
        run_finalized = False
        retention_hours = _retention_hours(self.settings, ticket.run_type)
        pending: list[str] = []
        pending_chars = 0
        last_flush_at = time.monotonic()
        # 重试复用同一个 run_id，上一次尝试的 delta 还留在事件表里。
        # 第一次真正写事件时顺带落一条 reset，回放才不会把两次文本拼起来；
        # 若流在写出任何内容前就被 fence，则一条都不写。
        retry_reset_pending = ticket.attempt > 1

        def take_pending() -> str:
            """取走缓冲区里的正文；reset 与正常落库都走这里，避免重复清空。"""
            nonlocal pending_chars
            text = "".join(pending)
            pending.clear()
            pending_chars = 0
            return text

        def with_retry_reset(
            items: list[tuple[str, dict[str, Any]]],
        ) -> list[tuple[str, dict[str, Any]]]:
            nonlocal retry_reset_pending
            if not retry_reset_pending:
                return items
            retry_reset_pending = False
            return [("delta_reset", {"reason": "retry"}), *items]

        async def flush_delta(force: bool = False) -> None:
            """字符数或时间任一达标就落一条合并后的 delta。"""
            nonlocal last_flush_at
            if not pending:
                return
            now = time.monotonic()
            if (
                not force
                and pending_chars < _DELTA_FLUSH_CHARS
                and now - last_flush_at < _DELTA_FLUSH_INTERVAL_SECONDS
            ):
                return
            text = take_pending()
            last_flush_at = now
            await asyncio.to_thread(
                append_events, ticket, with_retry_reset([("delta", {"text": text})])
            )

        async def write_event(event: str, data: dict[str, Any]) -> None:
            """单条关键事件；需要时把重试用的 reset 一起带上（同一事务）。"""
            if retry_reset_pending:
                await asyncio.to_thread(
                    append_events, ticket, with_retry_reset([(event, data)])
                )
                return
            await asyncio.to_thread(append_event, ticket, event, data)

        async def write_after_pending(event: str, data: dict[str, Any]) -> None:
            """关键事件前先把正文写完；两条塞进同一个事务，顺序由事件 id 保证。"""
            nonlocal last_flush_at
            if not pending:
                await write_event(event, data)
                return
            text = take_pending()
            last_flush_at = time.monotonic()
            await asyncio.to_thread(
                append_events,
                ticket,
                with_retry_reset([("delta", {"text": text}), (event, data)]),
            )

        # 租约只有 120 秒，长任务必须靠心跳续租，否则会被 sweep 误判崩溃。
        # 心跳由 _execute 统一启停，这里只管执行。

        try:
            async for event, data in self._stream(run, ticket.attempt):
                if event == "delta":
                    text = str(data.get("text") or "")
                    if text:
                        pending.append(text)
                        pending_chars += len(text)
                        await flush_delta()
                    continue
                if event == "delta_reset":
                    # 模型重开一段（工具调用打断），缓冲区里的旧文本作废
                    take_pending()
                    await write_event(event, data)
                    continue
                if event == "done":
                    done = True
                    run_finalized = bool(data.get("run_finalized"))
                await write_after_pending(event, data)
            await flush_delta(force=True)
        except asyncio.CancelledError:
            raise
        except RunFenced:
            # 本 Worker 已被租约回收，新的持有者会继续；不要写任何失败状态。
            logger.warning("run %s fenced; another worker owns it now", ticket.run_id)
            return
        except Exception as exc:
            if await asyncio.to_thread(run_status, ticket.tenant_id, ticket.run_id) == "done":
                logger.warning(
                    "run %s already finalized; ignoring late error", ticket.run_id
                )
                return
            logger.exception("run %s failed", ticket.run_id)
            error = {
                "code": type(exc).__name__,
                "message": "回答生成失败，可在原位置重试。",
            }
            # 所有权校验在 append_event 里：被接管后第一条写入就被拒绝，
            # 后面的失败标记全部跳过，不会覆盖新持有者的状态。
            try:
                # 已经生成的半截正文先落库，再报错，用户至少能看到停在哪。
                await flush_delta(force=True)
                await write_event("error", error)
                await write_event(
                    "done",
                    {
                        "status": "error",
                        "message_id": str(ticket.message_id),
                        "conversation_id": str(ticket.conversation_id),
                        "request_id": str(ticket.request_id),
                    },
                )

                await asyncio.to_thread(
                    mark_events_expiring,
                    ticket.tenant_id,
                    ticket.user_id,
                    ticket.message_id,
                    run_id=ticket.run_id,
                    worker_id=ticket.worker_id,
                    attempt=ticket.attempt,
                    hours=retention_hours,
                )
                await asyncio.to_thread(
                    finish, ticket.run_id, "failed",
                    error_code=type(exc).__name__, error_message=str(exc),
                    worker_id=ticket.worker_id, attempt=ticket.attempt,
                )
            except RunFenced:
                logger.warning(
                    "run %s lost ownership while failing; new owner keeps its state",
                    ticket.run_id,
                )
            return

        await asyncio.to_thread(
            mark_events_expiring,
            ticket.tenant_id,
            ticket.user_id,
            ticket.message_id,
            run_id=ticket.run_id,
            worker_id=ticket.worker_id,
            attempt=ticket.attempt,
            hours=retention_hours,
        )
        if run_finalized:
            return
        if not done:
            try:
                await write_event(
                    "done",
                    {
                        "status": "error",
                        "message_id": str(ticket.message_id),
                        "conversation_id": str(ticket.conversation_id),
                        "request_id": str(ticket.request_id),
                    },
                )

                await asyncio.to_thread(
                    mark_events_expiring,
                    ticket.tenant_id,
                    ticket.user_id,
                    ticket.message_id,
                    run_id=ticket.run_id,
                    worker_id=ticket.worker_id,
                    attempt=ticket.attempt,
                    hours=retention_hours,
                )
                await asyncio.to_thread(
                    finish,
                    ticket.run_id,
                    "failed",
                    error_code="PERSIST_FAILED",
                    error_message="turn persistence did not complete",
                    worker_id=ticket.worker_id,
                    attempt=ticket.attempt,
                )
            except RunFenced:
                logger.warning(
                    "run %s lost ownership before finalize; new owner keeps its state",
                    ticket.run_id,
                )
            return
        await asyncio.to_thread(
            finish,
            ticket.run_id,
            "done",
            worker_id=ticket.worker_id,
            attempt=ticket.attempt,
        )

    async def _heartbeat(self, ticket: QueueTicket) -> None:
        """执行期间定期续租；续租失败说明 run 已被回收，主动退出。

        只有 RunFenced 会终止心跳。偶发的数据库错误不能停掉续租循环，
        否则一次抖动就会让活着的 Worker 被 sweep 误判成崩溃；而 run 已经
        由本 Worker 收尾（不再是 running）属于正常退场，返回即可。
        """
        lease = float(self.settings.run_lease_seconds)
        interval = max(5.0, lease / 3)
        worker_id = ticket.worker_id or self.worker_id
        while True:
            await asyncio.sleep(interval)
            try:
                ok = await asyncio.to_thread(
                    renew_lease,
                    ticket.run_id,
                    worker_id,
                    ticket.attempt,
                    lease,
                )
                if ok:
                    continue
                if await asyncio.to_thread(
                    owns_run, ticket.run_id, worker_id, ticket.attempt
                ):
                    logger.info(
                        "run %s already finalized by this worker; heartbeat stops",
                        ticket.run_id,
                    )
                    return
                raise RunFenced(
                    f"run {ticket.run_id} is no longer owned by {worker_id}"
                )
            except asyncio.CancelledError:
                raise
            except RunFenced:
                logger.warning(
                    "run %s heartbeat lost; another worker owns it", ticket.run_id
                )
                raise
            except Exception:
                logger.exception("heartbeat failed for run %s; retrying", ticket.run_id)

    async def _stream(
        self,
        run: ChatRun,
        attempt: int,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        if self.settings.agent_engine == "legacy":
            # legacy 引擎直接用 run.history 组装提示词；它不读 AgentState，
            # 所以这里按需补一次历史，避免拆掉 messages 读取后上下文变空。
            if not run.history:
                try:
                    export = await asyncio.to_thread(
                        fetch_history_rows,
                        run.tenant_id,
                        run.user_id,
                        run.conversation_id,
                        exclude_request_id=run.request_id,
                        settings=self.settings,
                    )
                    rows = export.rows
                    if not export.complete:
                        logger.warning(
                            "history export incomplete for conversation %s; "
                            "legacy context uses the partial window",
                            run.conversation_id,
                        )
                except Exception:
                    logger.exception(
                        "history export failed for conversation %s",
                        run.conversation_id,
                    )
                    rows = []
                limit = max(2, int(self.settings.history_turns) * 2)
                run.history = [
                    {"role": item["role"], "content": item["content"]}
                    for item in rows[-limit:]
                    if item.get("content")
                ]
            yield (
                "meta",
                {
                    "conversation_id": str(run.conversation_id),
                    "message_id": str(run.message_id),
                    "request_id": str(run.request_id),
                    "timeout_seconds": self.settings.task_timeout_seconds,
                    "engine": "legacy",
                    "turn": run.turn,
                    "attempt": attempt,
                },
            )
            iterator = AgentLoop().stream(run)
            while True:
                item = await asyncio.to_thread(_next_event, iterator)
                if item is _LEGACY_DONE:
                    return
                yield item
            return

        async for event, data in AgentScopeRunner().stream(run):
            if event == "meta":
                data = {**data, "attempt": attempt}
            yield event, data

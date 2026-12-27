"""Application boundary between an Agent runtime and durable Run completion."""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

from agent_service.domain.run_result import RunResult
from agent_service.infrastructure.events.persist import persist_turn


async def _await_write(task: asyncio.Task[Any]) -> Any:
    """Let an in-flight fenced DB transaction finish before propagating cancellation."""
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


async def finalize_run(run: Any, result: RunResult) -> bool:
    if run.run_id != result.run_id:
        raise ValueError("Runtime result belongs to a different run")
    return await _await_write(asyncio.create_task(asyncio.to_thread(
        persist_turn,
        tenant_id=run.tenant_id, user_id=run.user_id,
        conversation_id=run.conversation_id, message_id=run.message_id,
        request_id=run.request_id, question=run.question, answer=result.answer,
        status=result.status, meta=result.meta, evidences=result.evidences,
        tool_audits=result.tool_audits, llm_audits=result.llm_audits,
        usage=result.usage, elapsed_ms=result.elapsed_ms, run_id=result.run_id,
        worker_id=getattr(run, "worker_id", None), attempt=getattr(run, "attempt", None),
    )))


async def dispatch_stream(
    run: Any,
    settings: Any = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    from agent_service.agents.agentscope_runtime import AgentScopeRunner

    async def deliver(result: RunResult) -> bool:
        return await finalize_run(run, result)

    async for item in AgentScopeRunner().stream(run, deliver_result=deliver):
        yield item

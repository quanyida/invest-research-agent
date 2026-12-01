"""统一 Tool Runtime。

所有内置工具和 MCP 工具都从这里执行：权限校验、参数 JSON Schema 校验、
单工具超时、异常捕获、统一结果格式与执行日志。Runtime 不关心具体数据源，
只依赖 ``ToolDefinition`` 和执行器。
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from agent_service.tools.definitions import ToolDefinition
from agent_service.tools.ifind_gateway import ToolOutcome

try:  # jsonschema 是 Agent Service 的直接依赖；缺失时降级为语义校验。
    import jsonschema
except ImportError:  # pragma: no cover - 依赖安装异常时的兜底
    jsonschema = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

Executor = Callable[[dict[str, Any]], Any]

class ToolRuntimeError(RuntimeError):
    code = "TOOL_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code

class ToolPermissionError(ToolRuntimeError):
    code = "TOOL_FORBIDDEN"

class ToolValidationError(ToolRuntimeError):
    code = "BAD_REQUEST"

class ToolTimeoutError(ToolRuntimeError):
    code = "TOOL_TIMEOUT"

@dataclass
class ToolResult:
    """统一结果格式；``outcome`` 保留既有证据采集链路需要的原始结构。"""

    success: bool
    data: Any
    error: str | None
    source: dict[str, Any]
    metadata: dict[str, Any]
    outcome: ToolOutcome | None = None
    error_code: str | None = None

    @property
    def ok(self) -> bool:
        return self.success

class ToolRuntime:
    def __init__(self, *, default_timeout: float = 30.0) -> None:
        self.default_timeout = max(0.1, float(default_timeout or 30.0))

    def authorize(self, definition: ToolDefinition, ctx: Any) -> None:
        if not definition.enabled:
            raise ToolPermissionError(
                f"tool {definition.name} is disabled", code="TOOL_DISABLED"
            )
        allowed = getattr(ctx, "allowed_tools", None)
        if allowed is not None:
            values = {str(item) for item in allowed}
            if definition.name not in values and definition.agent_name not in values:
                raise ToolPermissionError(
                    f"tool {definition.name} is not available in this turn"
                )
        if not definition.is_read_only:
            permissions = {
                str(item)
                for item in (getattr(ctx, "allowed_permissions", None) or [])
            }
            if "write" not in permissions:
                raise ToolPermissionError(
                    f"tool {definition.name} requires write permission",
                    code="TOOL_PERMISSION_REQUIRED",
                )

    def validate(self, definition: ToolDefinition, args: dict[str, Any]) -> None:
        if not isinstance(args, dict):
            raise ToolValidationError("args must be an object")
        forbidden = {"__proto__", "prototype", "constructor"}
        if forbidden.intersection(args):
            raise ToolValidationError("args contains blocked field")
        if jsonschema is None:
            return
        try:
            jsonschema.validate(instance=args, schema=definition.schema)
        except jsonschema.ValidationError as exc:
            path = ".".join(str(item) for item in exc.absolute_path)
            detail = f"{path}: {exc.message}" if path else str(exc.message)
            raise ToolValidationError(detail[:300]) from exc
        except jsonschema.SchemaError as exc:
            raise ToolValidationError(
                f"invalid tool schema: {exc.message}"[:300]
            ) from exc

    async def execute(
        self,
        definition: ToolDefinition,
        args: dict[str, Any],
        ctx: Any,
        executor: Executor,
        *,
        validated: bool = False,
    ) -> ToolResult:
        if not validated:
            try:
                self.authorize(definition, ctx)
                self.validate(definition, args)
            except ToolRuntimeError as exc:
                return self._failure(definition, exc, 0)

        timeout = max(0.1, float(definition.timeout_seconds or self.default_timeout))
        started = time.monotonic()
        try:
            if inspect.iscoroutinefunction(executor):
                outcome = await asyncio.wait_for(executor(args), timeout=timeout)
            else:
                outcome = await asyncio.wait_for(
                    asyncio.to_thread(executor, args), timeout=timeout
                )
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            latency = int((time.monotonic() - started) * 1000)
            return self._failure(
                definition,
                ToolTimeoutError(f"tool {definition.name} timed out"),
                latency,
            )
        except ToolRuntimeError as exc:
            latency = int((time.monotonic() - started) * 1000)
            return self._failure(definition, exc, latency)
        except Exception as exc:  # noqa: BLE001 - 工具边界必须兜住所有异常
            latency = int((time.monotonic() - started) * 1000)
            logger.warning(
                "tool_exec_exception tool=%s type=%s latency_ms=%s",
                definition.name,
                type(exc).__name__,
                latency,
            )
            return self._failure(
                definition,
                ToolRuntimeError(
                    f"{type(exc).__name__}: {str(exc)[:200]}",
                    code="TOOL_ERROR",
                ),
                latency,
            )

        latency = int(getattr(outcome, "latency_ms", 0) or 0)
        if latency <= 0:
            latency = int((time.monotonic() - started) * 1000)
        result = self._success(definition, outcome, latency)
        logger.info(
            "tool_exec tool=%s source=%s status=%s latency_ms=%s",
            definition.name,
            definition.source_type,
            "ok" if result.success else (result.error_code or "error"),
            latency,
        )
        return result

    def _success(
        self,
        definition: ToolDefinition,
        outcome: Any,
        latency: int,
    ) -> ToolResult:
        status = str(getattr(outcome, "status", "ok") or "ok")
        evidence = getattr(outcome, "evidence", None)
        raw_text = getattr(outcome, "raw_text", None)
        data = evidence if evidence is not None else raw_text
        success = status == "ok"
        return ToolResult(
            success=success,
            data=data,
            error=None if success else str(getattr(outcome, "error_code", "") or status),
            error_code=None if success else str(getattr(outcome, "error_code", "") or status),
            source={
                "source_type": definition.source_type,
                "source_id": definition.source_id,
                **definition.source_info(),
            },
            metadata={
                "tool_id": definition.tool_id,
                "status": status,
                "latency_ms": latency,
                "cached": bool(getattr(outcome, "cached", False)),
                "query_text": str(getattr(outcome, "query_text", "") or ""),
                "upstream_calls": list(getattr(outcome, "upstream_calls", None) or []),
            },
            outcome=outcome if isinstance(outcome, ToolOutcome) else None,
        )

    def _failure(
        self,
        definition: ToolDefinition,
        exc: ToolRuntimeError,
        latency: int,
    ) -> ToolResult:
        logger.warning(
            "tool_exec_failed tool=%s source=%s code=%s latency_ms=%s error=%s",
            definition.name,
            definition.source_type,
            exc.code,
            latency,
            str(exc)[:200],
        )
        return ToolResult(
            success=False,
            data=None,
            error=str(exc),
            error_code=exc.code,
            source={
                "source_type": definition.source_type,
                "source_id": definition.source_id,
                **definition.source_info(),
            },
            metadata={"tool_id": definition.tool_id, "latency_ms": latency},
        )
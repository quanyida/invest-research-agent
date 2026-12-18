from __future__ import annotations

import time
from typing import Any

from agentscope.event import (
    ModelCallEndEvent,
    ModelCallStartEvent,
    TextBlockDeltaEvent,
    ThinkingBlockDeltaEvent,
    ToolCallStartEvent,
    ToolResultEndEvent,
)
from agentscope.message import ToolResultState

from agent_service.agents.budget import Budget
from agent_service.agents.evidence_collector import EvidenceCollector, ToolRecord, public_evidence_payload
from agent_service.tools.agentscope_tools import pretty_name

def _public_evidence(record: ToolRecord) -> dict[str, Any]:
    return public_evidence_payload(record.evidence or {})

def _state_label(state: Any) -> str:
    """把 AgentScope 工具状态归一到前端约定的 ok/error/running。

    审计链工具（AuditedTool）的 ``record.status`` 用 ``ok``/``error``，而框架
    内置工具（如 Skill、ConversationRead）走 ``ToolResultState``，其枚举名
    ``success``/``error`` 原本被原样下发。前端只认 ``ok``，导致内置工具成功
    也被显示成"取数失败"。这里统一口径，避免前端为每种状态做特判。
    """
    try:
        name = ToolResultState(state).name.lower()
    except Exception:
        name = str(getattr(state, "name", state) or "").lower()
    # success -> ok，其余保持（error/interrupted/denied/running 语义不变）
    return "ok" if name == "success" else name

def _source_fields(registry: Any, name: str) -> dict[str, Any]:
    if registry is None:
        return {}
    try:
        definition = registry.get(name)
    except Exception:  # noqa: BLE001 - 事件扩展不能影响主流程
        return {}
    if definition is None:
        return {}
    return {
        "source_type": definition.source_type,
        "tool_id": definition.tool_id,
        "source_kind": definition.source_kind,
        "source_kind_label": definition.source_kind_label,
    }

class EventBridge:
    """Translate AgentScope events into the existing SSE vocabulary."""

    def __init__(
        self,
        collector: EvidenceCollector,
        budget: Budget | None = None,
        tool_registry: Any = None,
    ) -> None:
        self.collector = collector
        self.budget = budget
        self.tool_registry = tool_registry
        self.tool_names: dict[str, str] = {}
        self.model_starts: dict[str, float] = {}
        self.streamed_replies: set[str] = set()
        self.llm_audits: list[dict[str, Any]] = []
        self.prompt_tokens = 0
        self.completion_tokens = 0
        # 推理模型（如 GLM-5.3-Flash-Event）会先思考 10-30 秒再出正文。
        # 思考不走 TextBlockDelta，前端原本整段时间收不到任何事件，表现为白屏。
        self.thinking_chars = 0
        self.thinking_active = False
        self.thinking_emitted_at = 0.0

    def _thinking_stop(self) -> tuple[str, dict[str, Any]]:
        self.thinking_active = False
        return ("thinking", {"active": False, "chars": self.thinking_chars})

    def record_events(self, record: ToolRecord) -> list[tuple[str, dict[str, Any]]]:
        """Publish a record created outside AgentScope's tool-call lifecycle."""
        group = getattr(record, "split_group", "") or ""
        records = (
            [
                item
                for item in self.collector.records
                if getattr(item, "split_group", "") == group
            ]
            if group
            else [record]
        )
        for item in records:
            item.emitted = True
        out: list[tuple[str, dict[str, Any]]] = [
            (
                "tool_start",
                {
                    "tool": pretty_name(record.tool),
                    "tool_call_id": f"bridge-{record.seq}",
                    "source_type": getattr(record, "source_type", "builtin"),
                    "tool_id": getattr(record, "tool_id", ""),
                    "source_kind": getattr(record, "source_kind", "unknown"),
                    "source_kind_label": getattr(record, "source_kind_label", "未知来源"),
                },
            )
        ]
        for item in records:
            if item.evidence is not None:
                out.append(("evidence", {"evidence": _public_evidence(item)}))
        out.append(
            (
                "tool_end",
                {
                    "tool": pretty_name(record.tool),
                    "status": record.status,
                    "latency_ms": record.latency_ms,
                    "cached": record.cached,
                    "error_code": record.error_code,
                    "duration_ms": record.latency_ms,
                    "error": record.error_code,
                    "source_type": getattr(record, "source_type", "builtin"),
                    "tool_id": getattr(record, "tool_id", ""),
                    "source_kind": getattr(record, "source_kind", "unknown"),
                    "source_kind_label": getattr(record, "source_kind_label", "未知来源"),
                },
            )
        )
        return out

    def handle(self, event: Any) -> list[tuple[str, dict[str, Any]]]:
        out: list[tuple[str, dict[str, Any]]] = []
        if isinstance(event, ThinkingBlockDeltaEvent):
            delta = getattr(event, "delta", "") or ""
            if not delta:
                return out
            self.thinking_chars += len(delta)
            now = time.monotonic()
            # 只关心累加字数，所以节流到 ~1.2s 一条，避免事件表被逐字灌满。
            if not self.thinking_active or now - self.thinking_emitted_at >= 1.2:
                self.thinking_active = True
                self.thinking_emitted_at = now
                out.append(
                    ("thinking", {"active": True, "chars": self.thinking_chars})
                )
            return out

        if isinstance(event, TextBlockDeltaEvent):
            if self.thinking_active:
                out.append(self._thinking_stop())
            delta = getattr(event, "delta", "") or ""
            if delta:
                self.streamed_replies.add(str(getattr(event, "reply_id", "") or ""))
                out.append(("delta", {"text": delta}))
            return out

        if isinstance(event, ToolCallStartEvent):
            reply_id = str(getattr(event, "reply_id", "") or "")
            if reply_id and reply_id in self.streamed_replies:
                self.streamed_replies.discard(reply_id)
                out.append(("delta_reset", {"reason": "tool_call"}))
            self.tool_names[event.tool_call_id] = event.tool_call_name
            out.append(
                (
                    "tool_start",
                    {
                        "tool": pretty_name(event.tool_call_name),
                        "tool_call_id": event.tool_call_id,
                        **_source_fields(self.tool_registry, event.tool_call_name),
                    },
                )
            )
            return out

        if isinstance(event, ToolResultEndEvent):
            display = self.tool_names.pop(event.tool_call_id, "")
            records = self.collector.drain()
            if records:
                for record in records:
                    if record.evidence is not None and not record.evidence.get(
                        "empty_result"
                    ):
                        out.append(("evidence", {"evidence": _public_evidence(record)}))
                for record in records:
                    if not getattr(record, "is_primary", True):
                        continue
                    out.append(
                        (
                            "tool_end",
                            {
                                "tool": pretty_name(record.tool),
                                "status": record.status,
                                "latency_ms": record.latency_ms,
                                "cached": record.cached,
                                "error_code": record.error_code,
                                "duration_ms": record.latency_ms,
                                "error": record.error_code,
                                "source_type": getattr(record, "source_type", "builtin"),
                                "tool_id": getattr(record, "tool_id", ""),
                                "source_kind": getattr(record, "source_kind", "unknown"),
                                "source_kind_label": getattr(record, "source_kind_label", "未知来源"),
                            },
                        )
                    )
            else:
                out.append(
                    (
                        "tool_end",
                        {
                            "tool": pretty_name(display) if display else "tool",
                            "status": _state_label(event.state),
                            "latency_ms": 0,
                            "cached": False,
                            "error_code": None,
                            "duration_ms": 0,
                            "error": None,
                            **_source_fields(self.tool_registry, display),
                        },
                    )
                )
            return out

        if isinstance(event, ModelCallStartEvent):
            self.model_starts[getattr(event, "reply_id", "")] = time.monotonic()
            # 每步模型调用重新计数，思考字数不要跨步累加。
            self.thinking_chars = 0
            self.thinking_emitted_at = 0.0
            return out

        if isinstance(event, ModelCallEndEvent):
            if self.thinking_active:
                out.append(self._thinking_stop())
            started = self.model_starts.pop(getattr(event, "reply_id", ""), None)
            latency = int((time.monotonic() - started) * 1000) if started else 0
            prompt = int(event.input_tokens or 0)
            completion = int(event.output_tokens or 0)
            if self.budget is not None:
                self.budget.take_model()
            self.prompt_tokens += prompt
            self.completion_tokens += completion
            self.llm_audits.append(
                {
                    "kind": "llm",
                    "purpose": "agentscope",
                    "model": str(getattr(event, "model_name", "") or ""),
                    "temperature": 0,
                    "max_tokens": 0,
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "reasoning_tokens": 0,
                    "finish_reason": str(getattr(event, "finished_reason", "") or ""),
                    "latency_ms": latency,
                    "status": "ok",
                    "attempts": 1,
                }
            )
            return out

        return out

    def usage(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "llm_calls": len(self.llm_audits),
        }

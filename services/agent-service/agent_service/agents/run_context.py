from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_service.agents.budget import Budget
from agent_service.agents.capability import discover_capabilities
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.router import Plan
from agent_service.core.config import Settings
from agent_service.tools.ifind_gateway import IfindGateway
from agent_service.tools.runtime import ToolRuntime
from agent_service.tools.tool_registry import (
    build_builtin_registry,
    register_mcp_definitions,
)

@dataclass
class RunContext:
    run: Any
    settings: Settings
    gateway: IfindGateway
    plan: Plan
    domain: str
    entities: list[str]
    turn: int
    allowed_tools: list[str]
    budget: Budget
    collector: EvidenceCollector
    memory_items_block: str = ""
    memory_context_block: str = ""
    memory_suppressed: bool = False
    runtime: Any = None
    tool_registry: Any = None
    allowed_skills: list[str] = field(default_factory=list)
    skill_paths: list[str] = field(default_factory=list)
    skill_context_block: str = ""
    tool_context_block: str = ""

def build_run_context(run: Any, settings: Settings, gateway: IfindGateway) -> RunContext:
    plan = Plan(
        "agentscope_auto",
        note="AgentScope 根据问题和工具说明自主选择工具",
    )
    entities: list[str] = []
    turn = max(1, int(getattr(run, "turn", 1) or 1))
    registry = build_builtin_registry(settings)
    register_mcp_definitions(registry, settings)
    selection = discover_capabilities(
        str(getattr(run, "question", "") or ""),
        settings,
        registry=registry,
    )
    timeout = float(getattr(settings, "tool_timeout_seconds", 30.0) or 30.0)
    limits = [
        value
        for value in (
            int(getattr(settings, "tool_max_calls_per_turn", 0) or 0),
            int(getattr(settings, "tool_max_calls_per_run", 0) or 0),
        )
        if value > 0
    ]
    budget = Budget(
        timeout_seconds=float(getattr(run, "timeout_seconds", None) or settings.task_timeout_seconds),
        max_tools=min(limits) if limits else None,
        max_models=max(4, settings.max_steps * 2),
        convergence_seconds=getattr(run, "convergence_seconds", None),
    )
    return RunContext(
        run=run,
        settings=settings,
        gateway=gateway,
        plan=plan,
        domain=selection.domain,
        entities=entities,
        turn=turn,
        allowed_tools=selection.tools,
        budget=budget,
        collector=EvidenceCollector(turn=turn),
        runtime=ToolRuntime(default_timeout=timeout),
        tool_registry=registry,
        allowed_skills=selection.skills,
        skill_paths=selection.skill_paths,
        skill_context_block=selection.skill_catalog,
        tool_context_block=selection.tool_catalog,
    )

def plan_payload(ctx: RunContext) -> dict[str, Any]:
    plan = ctx.plan
    return {
        "mode": "agentscope_auto",
        "intent": plan.intent,
        "tools": [],
        "allowed": list(ctx.allowed_tools),
        "skills": list(getattr(ctx, "allowed_skills", []) or []),
        "note": plan.note,
        "unsupported": plan.unsupported,
        "domain": ctx.domain,
        "entities": list(ctx.entities),
        "turn": ctx.turn,
        "engine": "agentscope",
    }
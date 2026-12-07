from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_service.agents.budget import Budget
from agent_service.agents.capability import discover_capabilities
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.profiles import get_profile
from agent_service.core.config import Settings
from agent_service.tools.runtime import ToolRuntime
from agent_service.tools.tool_registry import build_tool_registry

@dataclass
class Plan:
    """Minimal plan metadata; tool selection is delegated to MCP discovery."""

    intent: str
    note: str = ""
    unsupported: bool = False

@dataclass
class RunContext:
    run: Any
    settings: Settings
    plan: Plan
    domain: str
    entities: list[str]
    turn: int
    allowed_tools: list[str]
    budget: Budget
    collector: EvidenceCollector
    runtime: Any = None
    tool_registry: Any = None
    allowed_skills: list[str] = field(default_factory=list)
    skill_paths: list[str] = field(default_factory=list)
    allowed_permissions: tuple[str, ...] = ("read", "write")
    profile: Any = None

def build_run_context(run: Any, settings: Settings) -> RunContext:
    plan = Plan(
        "agentscope_auto",
        note="AgentScope 根据问题和工具说明自主选择工具",
    )
    entities: list[str] = []
    turn = max(1, int(getattr(run, "turn", 1) or 1))
    registry = build_tool_registry(settings)
    timeout = float(getattr(settings, "tool_timeout_seconds", 30.0) or 30.0)
    limits = [
        value
        for value in (
            int(getattr(settings, "tool_max_calls_per_turn", 0) or 0),
            int(getattr(settings, "tool_max_calls_per_run", 0) or 0),
        )
        if value > 0
    ]
    run_type = str(getattr(run, "run_type", "chat") or "chat")
    profile = get_profile(run_type)
    steps = profile.steps(settings)
    # 注册即能力：暴露 Nacos 里的全部工具与 Skill，不做关键词裁剪；
    # 单轮调用次数由下面的 Budget.max_tools 兜底。
    selection = discover_capabilities(
        str(getattr(run, "question", "") or ""),
        settings,
        registry=registry,
    )
    budget = Budget(
        timeout_seconds=profile.timeout_seconds(settings, run),
        # 工具不再按关键词裁剪，次数上限就只在这里兜底：显式配置优先，否则用 profile 的档位。
        max_tools=min(limits) if limits else profile.max_tools(settings),
        max_models=max(4, steps * 2),
        convergence_seconds=profile.convergence_seconds(settings, run),
    )
    return RunContext(
        run=run,
        settings=settings,
        plan=plan,
        profile=profile,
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
        allowed_permissions=tuple(
            getattr(settings, "tool_allowed_permissions", None) or ("read", "write")
        ),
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
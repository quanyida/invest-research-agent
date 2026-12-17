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
    # 能力（工具注册表 + 能力发现）是否已经装配。快路的 answer_only 不需要
    # 任何工具，构造时就别建注册表——49 个工具的 schema 和 runtime 都不是白来的。
    capabilities_ready: bool = True
    annual_year: str = ""

    def ensure_capabilities(self) -> "RunContext":
        """按需装配工具注册表与能力发现；已装配则直接返回自己。"""

        if self.capabilities_ready and self.tool_registry is not None:
            return self
        registry = build_tool_registry(self.settings)
        selection = discover_capabilities(
            str(getattr(self.run, "question", "") or ""),
            self.settings,
            registry=registry,
        )
        self.tool_registry = registry
        self.domain = selection.domain
        self.allowed_tools = selection.tools
        self.allowed_skills = selection.skills
        self.skill_paths = selection.skill_paths
        self.capabilities_ready = True
        return self


def build_run_context(
    run: Any,
    settings: Settings,
    *,
    with_capabilities: bool = True,
) -> RunContext:
    """构造 RunContext。

    ``with_capabilities=False`` 时只建"执行必需"的部分（预算、证据收集器、
    tool runtime），工具注册表与能力发现留到真正要取数时再 ``ensure_capabilities``。
    深度研究与 AgentScope 路径保持默认值，语义不变。
    """

    plan = Plan(
        "agentscope_auto",
        note="AgentScope 根据问题和工具说明自主选择工具",
    )
    entities: list[str] = []
    turn = max(1, int(getattr(run, "turn", 1) or 1))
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
    budget = Budget(
        timeout_seconds=profile.timeout_seconds(settings, run),
        # 工具不再按关键词裁剪，次数上限就只在这里兜底：显式配置优先，否则用 profile 的档位。
        max_tools=min(limits) if limits else profile.max_tools(settings),
        max_models=max(4, steps * 2),
        convergence_seconds=profile.convergence_seconds(settings, run),
    )
    ctx = RunContext(
        run=run,
        settings=settings,
        plan=plan,
        profile=profile,
        domain="auto",
        entities=entities,
        turn=turn,
        allowed_tools=[],
        budget=budget,
        collector=EvidenceCollector(turn=turn),
        runtime=ToolRuntime(default_timeout=timeout),
        tool_registry=None,
        allowed_skills=[],
        skill_paths=[],
        allowed_permissions=tuple(
            getattr(settings, "tool_allowed_permissions", None) or ("read", "write")
        ),
        capabilities_ready=False,
    )
    if with_capabilities:
        # 注册即能力：暴露 Nacos 里的全部工具与 Skill，不做关键词裁剪；
        # 单轮调用次数由 Budget.max_tools 兜底。
        ctx.ensure_capabilities()
    return ctx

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

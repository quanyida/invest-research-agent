from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_service.agents.budget import Budget
from agent_service.agents.capability import discover_capabilities
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.profiles import get_profile
from agent_service.core.config import Settings
@dataclass
class Plan:
    """Minimal plan metadata; tool selection is delegated to Skill discovery."""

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
    operations: dict = field(default_factory=dict)
    memory_hits: int = 0
    mcp_policies: dict[str, dict[str, Any]] = field(default_factory=dict)
    mcp_tool_names: frozenset[str] = field(default_factory=frozenset)
    allowed_skills: list[str] = field(default_factory=list)
    skill_paths: list[str] = field(default_factory=list)
    allowed_permissions: tuple[str, ...] = ("read",)
    profile: Any = None
    capabilities_ready: bool = True
    selector_history: tuple[str, ...] = ()
    selector_trace_context: Any = None

    def ensure_capabilities(self) -> "RunContext":
        if self.capabilities_ready:
            return self
        selection = discover_capabilities(self.settings)
        self.operations = selection.operations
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

    ``with_capabilities=False`` 时只建"执行必需"的部分（预算、证据收集器），Skill 发现留到真正要取数时再 ``ensure_capabilities``。
    深度研究与 AgentScope 路径保持默认值，语义不变。
    """

    plan = Plan(
        "agentscope_auto",
        note="AgentScope 根据问题和工具说明自主选择工具",
    )
    entities: list[str] = []
    turn = max(1, int(getattr(run, "turn", 1) or 1))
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
        collector=EvidenceCollector(
            turn=turn, run_id=getattr(run, "run_id", None),
            source_scope=tuple(getattr(run, key, None) for key in ("tenant_id", "user_id", "conversation_id")),
        ),
        allowed_skills=[],
        skill_paths=[],
        allowed_permissions=tuple(
            getattr(settings, "tool_allowed_permissions", ("read",))
        ),
        capabilities_ready=False,
    )
    if with_capabilities:
        # 暴露本地目录里的全部工具与 Skill，不做关键词裁剪；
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

"""两类 Agent 的配置：普通对话与深度研究。

两条入口（``/chat`` 与 ``/research``）共用同一套执行引擎，但产品上是两个
Agent：提示词、工具面、步数预算、超时时间都不一样，后续换工具也各自演进。
这里只放结构性配置，具体数值可以通过 Settings 覆盖。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AgentProfile:
    """一个 Agent 的静态配置。"""

    key: str
    agent_name: str
    default_steps: int
    default_max_tools: int
    default_timeout_seconds: float
    default_convergence_seconds: float

    def steps(self, settings: Any) -> int:
        field = "max_steps" if self.key == "chat" else f"{self.key}_max_steps"
        return max(1, int(getattr(settings, field, self.default_steps) or self.default_steps))

    def max_tools(self, settings: Any) -> int | None:
        field = f"{self.key}_max_tools"
        value = getattr(settings, field, None)
        limit = int(self.default_max_tools if value is None else value)
        return limit if limit > 0 else None

    def timeout_seconds(self, settings: Any, run: Any = None) -> float:
        explicit = getattr(run, "timeout_seconds", None)
        if explicit:
            return float(explicit)
        field = f"{self.key}_timeout_seconds"
        return float(
            getattr(settings, field, None) or self.default_timeout_seconds
        )

    def convergence_seconds(self, settings: Any, run: Any = None) -> float:
        explicit = getattr(run, "convergence_seconds", None)
        if explicit:
            return float(explicit)
        field = f"{self.key}_convergence_seconds"
        return float(
            getattr(settings, field, None) or self.default_convergence_seconds
        )


DEFAULT_CHAT_MAX_STEPS = 50  # AgentScope 默认值，保留异常循环兜底。


CHAT_PROFILE = AgentProfile(
    key="chat",
    agent_name="invest_chat_agent",
    default_steps=DEFAULT_CHAT_MAX_STEPS,
    default_max_tools=0,
    default_timeout_seconds=180.0,
    default_convergence_seconds=60.0,
)

RESEARCH_PROFILE = AgentProfile(
    key="research",
    agent_name="invest_research_agent",
    default_steps=10,
    default_max_tools=15,
    default_timeout_seconds=600.0,
    default_convergence_seconds=120.0,
)

PROFILES: dict[str, AgentProfile] = {
    CHAT_PROFILE.key: CHAT_PROFILE,
    RESEARCH_PROFILE.key: RESEARCH_PROFILE,
}


def get_profile(run_type: str | None) -> AgentProfile:
    """按 run_type 取 Agent 配置，未知类型按普通对话处理。"""

    return PROFILES.get(str(run_type or "chat"), CHAT_PROFILE)


def profile_of(ctx: Any) -> AgentProfile:
    """从 RunContext 上取已经选定的 profile。"""

    profile = getattr(ctx, "profile", None)
    if isinstance(profile, AgentProfile):
        return profile
    run = getattr(ctx, "run", None)
    return get_profile(getattr(run, "run_type", None))
"""Agent Service 配置。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

from agent_service.agents.profiles import DEFAULT_CHAT_MAX_STEPS
from packages.env import (
    ROOT,
    database_url,
    env_bool,
    env_float,
    env_int,
    env_optional_bool,
    load_dotenv,
    sanitize_no_proxy,
)

_DEV_ENVIRONMENTS = {"dev", "local", "test"}
_DEV_INTERNAL_TOKEN = "dev-internal-token"

DEFAULT_CONTEXT_BUDGET = 131072
DEFAULT_CONTEXT_COMPRESSION_THRESHOLD = 0.9
# Verified gateway metadata, not the theoretical capability of other routes.
_VERIFIED_CONTEXT_CAPS = {
    ("router.shengsuanyun.com", "deepseek/deepseek-v4.1-flash-1214"): 1_000_000,
}


def compression_threshold() -> float:
    value = env_float("CONTEXT_COMPRESSION_THRESHOLD", DEFAULT_CONTEXT_COMPRESSION_THRESHOLD)
    if not 0.25 <= value <= DEFAULT_CONTEXT_COMPRESSION_THRESHOLD:
        raise ValueError("CONTEXT_COMPRESSION_THRESHOLD must be between 0.25 and 0.9")
    return value


DEFAULT_AGENT_DATABASE_URL = (
    "postgresql+psycopg://invest_agent:ira_dev_9f3c@127.0.0.1:55432/invest_agent"
)

@dataclass(frozen=True)
class Settings:
    app_env: str
    log_level: str
    agent_database_url: str
    api_service_url: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_temperature: float
    llm_max_tokens: int
    llm_timeout_seconds: float
    llm_context_size: int
    llm_fallback_base_url: str
    llm_fallback_api_key: str
    llm_fallback_model: str
    redis_url: str
    redis_prefix: str
    max_steps: int
    research_max_steps: int
    chat_max_tools: int
    research_max_tools: int
    chat_timeout_seconds: float
    research_timeout_seconds: float
    research_convergence_seconds: float
    task_timeout_seconds: float
    model_max_attempts: int
    agent_engine: str
    answer_stream_mode: str
    history_turns: int
    raw_passthrough: bool
    tool_result_limit: int
    tool_timeout_seconds: float
    tool_max_calls_per_turn: int
    tool_max_calls_per_run: int
    tool_allowed_permissions: tuple[str, ...]
    skill_context_enabled: bool
    run_queue_poll_seconds: float
    run_lease_seconds: float
    run_max_attempts: int
    chat_concurrency: int
    research_concurrency: int
    event_poll_seconds: float
    event_poll_fallback_seconds: float
    event_listen_enabled: bool
    event_listen_reconnect_seconds: float
    event_tail_timeout_seconds: float
    run_sweep_interval_seconds: float
    worker_shutdown_grace_seconds: float
    agent_internal_token: str
    event_retention_chat_hours: int
    event_retention_research_hours: int
    event_purge_interval_seconds: float
    # 外部记忆服务（pgvector + bge-m3）。地址为空则整条链路不挂载。
    memory_service_url: str
    # 用户投资画像注入（读 API 侧 /internal/v1，只读）
    user_profile_enabled: bool
    user_profile_cache_ttl_seconds: int
    # 混合推理模型（Qwen3 等）的思考开关：None 表示不干预，交厂商默认。
    llm_enable_thinking: bool | None = None
    context_handoff_enabled: bool = True
    memory_service_enabled: bool = True
    file_workspace_root: str = ""
    file_workspace_ttl_seconds: int = 86400

    context_compression_threshold: float = DEFAULT_CONTEXT_COMPRESSION_THRESHOLD
    llm_model_context_limit: int = 0
    filing_mineru_python: str = ""
    filing_mineru_tier: str = "flash"
    investment_tool_selector_enabled: bool = False
    investment_tool_selector_model: str = "typesafe/jev-latest"
    investment_tool_selector_timeout: float = 5.0
    investment_tool_selector_candidates: int = 20
    investment_tool_selector_top_k: int = 5
    investment_tool_selector_min_score: int = 70
    investment_tool_selector_max_tokens: int = 16384

    @property
    def effective_llm_context_size(self) -> int:
        known = _VERIFIED_CONTEXT_CAPS.get((urlsplit(self.llm_base_url).hostname, self.llm_model))
        bounds = [n for n in (known, self.llm_model_context_limit) if n and n > 0]
        return min(self.llm_context_size, *bounds) if bounds else self.llm_context_size

    @property
    def is_dev(self) -> bool:
        return self.app_env.strip().lower() in _DEV_ENVIRONMENTS


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    sanitize_no_proxy()
    app_env = os.getenv("APP_ENV", "dev")
    token = os.getenv("AGENT_INTERNAL_TOKEN")
    if app_env.strip().lower() in _DEV_ENVIRONMENTS:
        if token is None:
            token = _DEV_INTERNAL_TOKEN
    elif not token or not token.strip() or token.strip() == _DEV_INTERNAL_TOKEN:
        raise ValueError(
            "AGENT_INTERNAL_TOKEN must be set to a non-development value "
            "outside dev/local/test (check APP_ENV)"
        )
    return Settings(
        file_workspace_root=os.getenv("FILE_WORKSPACE_ROOT", "").strip(),
        file_workspace_ttl_seconds=max(60, env_int("FILE_WORKSPACE_TTL_SECONDS", 86400)),
        filing_mineru_python=os.getenv("FILING_MINERU_PYTHON", "").strip(),
        filing_mineru_tier=os.getenv("FILING_MINERU_TIER", "flash").strip().lower(),
        investment_tool_selector_enabled=env_bool("INVESTMENT_TOOL_SELECTOR_ENABLED", False),
        investment_tool_selector_model=os.getenv("INVESTMENT_TOOL_SELECTOR_MODEL", "typesafe/jev-latest").strip() or "typesafe/jev-latest",
        investment_tool_selector_timeout=max(1.0, min(60.0, env_float("INVESTMENT_TOOL_SELECTOR_TIMEOUT", 5.0))),
        investment_tool_selector_candidates=max(1, min(20, env_int("INVESTMENT_TOOL_SELECTOR_CANDIDATES", 20))),
        investment_tool_selector_top_k=max(1, min(5, env_int("INVESTMENT_TOOL_SELECTOR_TOP_K", 5))),
        investment_tool_selector_min_score=max(0, min(100, env_int("INVESTMENT_TOOL_SELECTOR_MIN_SCORE", 70))),
        investment_tool_selector_max_tokens=max(1024, min(32768, env_int("INVESTMENT_TOOL_SELECTOR_MAX_TOKENS", 16384))),
        app_env=app_env,
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        agent_database_url=database_url("AGENT_DATABASE_URL", DEFAULT_AGENT_DATABASE_URL),
        api_service_url=os.getenv("API_SERVICE_URL", "http://127.0.0.1:8000").rstrip("/"),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.scnet.cn/api/llm/v1").rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "GLM-5.3-Flash-Event"),
        llm_temperature=env_float("LLM_TEMPERATURE", 0.2),
        llm_max_tokens=env_int("LLM_MAX_TOKENS", 2048),
        llm_timeout_seconds=env_float("LLM_TIMEOUT_SECONDS", 60.0),
        llm_context_size=max(4096, env_int("LLM_CONTEXT_SIZE", DEFAULT_CONTEXT_BUDGET)),
        context_compression_threshold=compression_threshold(),
        llm_model_context_limit=max(0, env_int("LLM_MODEL_CONTEXT_LIMIT", 0)),
        # 三态：不填按厂商默认；填 false 表示显式关闭思考（Qwen3 等混合推理模型）。
        llm_enable_thinking=env_optional_bool("LLM_ENABLE_THINKING"),
        llm_fallback_base_url=os.getenv("LLM_FALLBACK_BASE_URL", "").rstrip("/"),
        llm_fallback_api_key=os.getenv("LLM_FALLBACK_API_KEY", ""),
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", ""),
        redis_url=os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"),
        redis_prefix=os.getenv("REDIS_PREFIX", "ira"),
        max_steps=env_int("MAX_STEPS", DEFAULT_CHAT_MAX_STEPS),
        # 共用执行引擎，分别控制聊天和深度研究的迭代、超时和工具预算。
        research_max_steps=max(1, env_int("RESEARCH_MAX_STEPS", 10)),
        # 工具面：聊天只给少量高相关工具，研究允许更宽。
        chat_max_tools=max(0, env_int("CHAT_MAX_TOOLS", 0)),
        research_max_tools=max(1, env_int("RESEARCH_MAX_TOOLS", 15)),
        # 预算：聊天快进快出，研究允许长跑。
        chat_timeout_seconds=max(30.0, env_float("CHAT_TIMEOUT_SECONDS", 180.0)),
        research_timeout_seconds=max(60.0, env_float("RESEARCH_TIMEOUT_SECONDS", 600.0)),
        research_convergence_seconds=max(10.0, env_float("RESEARCH_CONVERGENCE_SECONDS", 120.0)),
        task_timeout_seconds=env_float("TASK_TIMEOUT_SECONDS", 180.0),
        model_max_attempts=env_int("MODEL_MAX_ATTEMPTS", 4),
        agent_engine=os.getenv("AGENT_ENGINE", "agentscope").strip().lower(),
        answer_stream_mode=os.getenv("ANSWER_STREAM_MODE", "verified").strip().lower(),
        history_turns=max(1, env_int("HISTORY_TURNS", 3)),
        context_handoff_enabled=env_bool("CONTEXT_HANDOFF_ENABLED", True),
        raw_passthrough=env_bool("RAW_PASSTHROUGH", True),
        tool_result_limit=env_int("TOOL_RESULT_LIMIT", 32000),
        tool_timeout_seconds=max(1.0, env_float("TOOL_TIMEOUT_SECONDS", 30.0)),
        tool_max_calls_per_turn=max(0, env_int("TOOL_MAX_CALLS_PER_TURN", 0)),
        tool_max_calls_per_run=max(0, env_int("TOOL_MAX_CALLS_PER_RUN", 0)),
        tool_allowed_permissions=tuple(
            item.strip() for item in os.getenv("TOOL_ALLOWED_PERMISSIONS", "read").split(",")
            if item.strip()
        ),
        skill_context_enabled=env_bool("SKILL_CONTEXT_ENABLED", True),
        run_queue_poll_seconds=env_float("RUN_QUEUE_POLL_SECONDS", 0.05),
        run_lease_seconds=env_float("RUN_LEASE_SECONDS", 120.0),
        run_max_attempts=env_int("RUN_MAX_ATTEMPTS", 2),
        chat_concurrency=env_int("CHAT_CONCURRENCY", 8),
        research_concurrency=env_int("RESEARCH_CONCURRENCY", 2),
        event_poll_seconds=env_float("EVENT_POLL_SECONDS", 0.05),
        event_poll_fallback_seconds=max(0.1, env_float("EVENT_POLL_FALLBACK_SECONDS", 1.0)),
        event_listen_enabled=env_bool("EVENT_LISTEN_ENABLED", True),
        event_listen_reconnect_seconds=max(0.2, env_float("EVENT_LISTEN_RECONNECT_SECONDS", 2.0)),
        event_tail_timeout_seconds=env_float("EVENT_TAIL_TIMEOUT_SECONDS", 600.0),
        run_sweep_interval_seconds=max(1.0, env_float("RUN_SWEEP_INTERVAL_SECONDS", 5.0)),
        worker_shutdown_grace_seconds=max(0.0, env_float("WORKER_SHUTDOWN_GRACE_SECONDS", 20.0)),
        agent_internal_token=token,
        event_retention_chat_hours=max(1, env_int("EVENT_RETENTION_CHAT_HOURS", 24)),
        event_retention_research_hours=max(1, env_int("EVENT_RETENTION_RESEARCH_HOURS", 24)),
        event_purge_interval_seconds=max(1.0, env_float("EVENT_PURGE_INTERVAL_SECONDS", 600.0)),
        memory_service_url=os.getenv("MEMORY_SERVICE_URL", "").strip(),
        memory_service_enabled=env_bool("MEMORY_SERVICE_ENABLED", True),
        user_profile_enabled=env_bool("USER_PROFILE_ENABLED", True),
        user_profile_cache_ttl_seconds=max(0, env_int("USER_PROFILE_CACHE_TTL_SECONDS", 60)),
    )
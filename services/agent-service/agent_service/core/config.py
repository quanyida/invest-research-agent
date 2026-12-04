"""Agent Service 配置。只包含执行侧需要的字段，不读取 API 业务配置。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

from packages.env import ROOT, database_url, env_bool, env_float, env_int, load_dotenv, sanitize_no_proxy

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
    ifind_mcp_base: str
    ifind_mcp_url: str
    ifind_mcp_token: str
    ifind_mcp_timeout_seconds: float
    ifind_mcp_max_retries: int
    redis_url: str
    redis_prefix: str
    max_steps: int
    task_timeout_seconds: float
    model_max_attempts: int
    agent_engine: str
    answer_stream_mode: str
    history_turns: int
    ifind_raw_passthrough: bool
    tool_result_limit: int
    tool_timeout_seconds: float
    tool_max_calls_per_turn: int
    tool_max_calls_per_run: int
    tool_context_max_items: int
    skill_context_enabled: bool
    skill_context_max_chars: int
    skill_context_max_items: int
    mcp_enabled: bool
    mcp_servers_json: str
    mcp_connect_timeout_seconds: float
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
    web_search_enabled: bool
    web_search_provider: str
    web_search_base_url: str
    web_search_api_key: str
    web_search_timeout_seconds: float
    web_search_max_results: int
    web_search_cache_ttl_seconds: int
    # 外部记忆服务（pgvector + bge-m3）。地址为空则整条链路不挂载。
    memory_service_url: str
    memory_service_top_k: int
    memory_service_min_score: float

    @property
    def is_dev(self) -> bool:
        return self.app_env.lower() in {"dev", "local", "test"}

    @property
    def web_search_ready(self) -> bool:
        return self.web_search_enabled and bool(self.web_search_api_key)

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    sanitize_no_proxy()
    return Settings(
        app_env=os.getenv("APP_ENV", "dev"),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        agent_database_url=database_url("AGENT_DATABASE_URL", DEFAULT_AGENT_DATABASE_URL),
        api_service_url=os.getenv("API_SERVICE_URL", "http://127.0.0.1:8000").rstrip("/"),
        llm_base_url=os.getenv("LLM_BASE_URL", "http://localhost:20128/v1").rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "scnet/SCNet-Max"),
        llm_temperature=env_float("LLM_TEMPERATURE", 0.2),
        llm_max_tokens=env_int("LLM_MAX_TOKENS", 2048),
        llm_timeout_seconds=env_float("LLM_TIMEOUT_SECONDS", 60.0),
        llm_context_size=max(4096, env_int("LLM_CONTEXT_SIZE", 1000000)),
        llm_fallback_base_url=os.getenv("LLM_FALLBACK_BASE_URL", "").rstrip("/"),
        llm_fallback_api_key=os.getenv("LLM_FALLBACK_API_KEY", ""),
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", ""),
        ifind_mcp_base=os.getenv(
            "IFIND_MCP_BASE", "https://api-mcp.51ifind.com:8643/ds-mcp-servers"
        ).rstrip("/"),
        ifind_mcp_url=os.getenv("IFIND_MCP_URL", "").rstrip("/"),
        ifind_mcp_token=os.getenv("IFIND_MCP_TOKEN", ""),
        ifind_mcp_timeout_seconds=env_float("IFIND_MCP_TIMEOUT_SECONDS", 12.0),
        ifind_mcp_max_retries=env_int("IFIND_MCP_MAX_RETRIES", 1),
        redis_url=os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"),
        redis_prefix=os.getenv("REDIS_PREFIX", "ira"),
        max_steps=env_int("MAX_STEPS", 6),
        task_timeout_seconds=env_float("TASK_TIMEOUT_SECONDS", 180.0),
        model_max_attempts=env_int("MODEL_MAX_ATTEMPTS", 4),
        agent_engine=os.getenv("AGENT_ENGINE", "agentscope").strip().lower(),
        answer_stream_mode=os.getenv("ANSWER_STREAM_MODE", "verified").strip().lower(),
        history_turns=max(1, env_int("HISTORY_TURNS", 3)),
        ifind_raw_passthrough=env_bool("IFIND_RAW_PASSTHROUGH", True),
        tool_result_limit=env_int("TOOL_RESULT_LIMIT", 32000),
        tool_timeout_seconds=max(1.0, env_float("TOOL_TIMEOUT_SECONDS", 30.0)),
        tool_max_calls_per_turn=max(0, env_int("TOOL_MAX_CALLS_PER_TURN", 0)),
        tool_max_calls_per_run=max(0, env_int("TOOL_MAX_CALLS_PER_RUN", 0)),
        tool_context_max_items=max(0, env_int("TOOL_CONTEXT_MAX_ITEMS", 24)),
        skill_context_enabled=env_bool("SKILL_CONTEXT_ENABLED", True),
        skill_context_max_chars=max(0, env_int("SKILL_CONTEXT_MAX_CHARS", 1200)),
        skill_context_max_items=max(0, env_int("SKILL_CONTEXT_MAX_ITEMS", 3)),
        mcp_enabled=env_bool("MCP_ENABLED", False),
        mcp_servers_json=os.getenv("MCP_SERVERS_JSON", "").strip(),
        mcp_connect_timeout_seconds=max(1.0, env_float("MCP_CONNECT_TIMEOUT_SECONDS", 10.0)),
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
        agent_internal_token=os.getenv("AGENT_INTERNAL_TOKEN", "dev-internal-token"),
        event_retention_chat_hours=max(1, env_int("EVENT_RETENTION_CHAT_HOURS", 24)),
        event_retention_research_hours=max(1, env_int("EVENT_RETENTION_RESEARCH_HOURS", 24)),
        event_purge_interval_seconds=max(1.0, env_float("EVENT_PURGE_INTERVAL_SECONDS", 600.0)),
        web_search_enabled=env_bool("WEB_SEARCH_ENABLED", True),
        web_search_provider=os.getenv("WEB_SEARCH_PROVIDER", "tavily").strip().lower(),
        web_search_base_url=os.getenv(
            "WEB_SEARCH_BASE_URL", "https://api.tavily.com/search"
        ).strip(),
        web_search_api_key=os.getenv("WEB_SEARCH_API_KEY", "").strip(),
        web_search_timeout_seconds=env_float("WEB_SEARCH_TIMEOUT_SECONDS", 12.0),
        web_search_max_results=env_int("WEB_SEARCH_MAX_RESULTS", 10),
        web_search_cache_ttl_seconds=env_int("WEB_SEARCH_CACHE_TTL_SECONDS", 600),
        memory_service_url=os.getenv("MEMORY_SERVICE_URL", "").strip(),
        memory_service_top_k=max(1, env_int("MEMORY_SERVICE_TOP_K", 5)),
        memory_service_min_score=env_float("MEMORY_SERVICE_MIN_SCORE", 0.45),
    )

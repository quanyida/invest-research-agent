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
    agent_state_save: bool
    agent_state_max_kb: int
    history_turns: int
    memory_summary_trigger_turns: int
    memory_summary_max_chars: int
    memory_segments_enabled: bool
    memory_segment_turns: int
    memory_segment_max_chars: int
    memory_overview_max_chars: int
    memory_segment_timeout_seconds: float
    memory_overview_timeout_seconds: float
    memory_extraction_enabled: bool
    memory_extraction_max_items: int
    memory_extraction_max_tokens: int
    memory_extraction_timeout_seconds: float
    memory_items_max_items: int
    memory_items_max_chars: int
    memory_topics_enabled: bool
    memory_topic_segments: int
    memory_topic_max_chars: int
    memory_topic_timeout_seconds: float
    memory_async_write: bool
    memory_gap_tolerance_turns: int
    memory_task_poll_seconds: float
    memory_task_lease_seconds: float
    memory_backfill_scan_seconds: float
    memory_compaction_rewrite: bool
    memory_context_enabled: bool
    memory_context_max_tokens: int
    memory_context_overview_tokens: int
    memory_context_items_tokens: int
    memory_context_topic_tokens: int
    memory_context_segment_tokens: int
    memory_context_recent_tokens: int
    memory_context_max_topics: int
    memory_context_max_segments: int
    memory_context_topic_candidates: int
    memory_context_recall_turns: int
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
        agent_state_save=env_bool("AGENT_STATE_SAVE", True),
        agent_state_max_kb=env_int("AGENT_STATE_MAX_KB", 512),
        history_turns=max(1, env_int("HISTORY_TURNS", 3)),
        memory_summary_trigger_turns=max(
            1, env_int("MEMORY_SUMMARY_TRIGGER_TURNS", 10)
        ),
        memory_summary_max_chars=max(
            1000, env_int("MEMORY_SUMMARY_MAX_CHARS", 4000)
        ),
        memory_segments_enabled=env_bool("MEMORY_SEGMENTS_ENABLED", True),
        memory_segment_turns=max(1, env_int("MEMORY_SEGMENT_TURNS", 10)),
        memory_segment_max_chars=max(
            1000, env_int("MEMORY_SEGMENT_MAX_CHARS", 6000)
        ),
        memory_overview_max_chars=max(
            500, env_int("MEMORY_OVERVIEW_MAX_CHARS", 2000)
        ),
        memory_segment_timeout_seconds=max(
            5.0, env_float("MEMORY_SEGMENT_TIMEOUT_SECONDS", 90.0)
        ),
        memory_overview_timeout_seconds=max(
            5.0, env_float("MEMORY_OVERVIEW_TIMEOUT_SECONDS", 90.0)
        ),
        memory_extraction_enabled=env_bool("MEMORY_EXTRACTION_ENABLED", True),
        memory_extraction_max_items=max(
            1, env_int("MEMORY_EXTRACTION_MAX_ITEMS", 8)
        ),
        memory_extraction_max_tokens=max(
            256, env_int("MEMORY_EXTRACTION_MAX_TOKENS", 2000)
        ),
        memory_extraction_timeout_seconds=max(
            5.0, env_float("MEMORY_EXTRACTION_TIMEOUT_SECONDS", 30.0)
        ),
        memory_items_max_items=max(0, env_int("MEMORY_ITEMS_MAX_ITEMS", 20)),
        memory_items_max_chars=max(0, env_int("MEMORY_ITEMS_MAX_CHARS", 1500)),
        memory_topics_enabled=env_bool("MEMORY_TOPICS_ENABLED", True),
        memory_topic_segments=max(1, env_int("MEMORY_TOPIC_SEGMENTS", 5)),
        memory_topic_max_chars=max(
            1000, env_int("MEMORY_TOPIC_MAX_CHARS", 8000)
        ),
        memory_topic_timeout_seconds=max(
            5.0, env_float("MEMORY_TOPIC_TIMEOUT_SECONDS", 90.0)
        ),
        memory_async_write=env_bool("MEMORY_ASYNC_WRITE", False),
        memory_gap_tolerance_turns=max(
            1, env_int("MEMORY_GAP_TOLERANCE_TURNS", 20)
        ),
        memory_task_poll_seconds=max(
            0.5, env_float("MEMORY_TASK_POLL_SECONDS", 2.0)
        ),
        memory_task_lease_seconds=max(
            30.0, env_float("MEMORY_TASK_LEASE_SECONDS", 600.0)
        ),
        memory_backfill_scan_seconds=max(
            0.0, env_float("MEMORY_BACKFILL_SCAN_SECONDS", 120.0)
        ),
        memory_compaction_rewrite=env_bool("MEMORY_COMPACTION_REWRITE", True),
        memory_context_enabled=env_bool("MEMORY_CONTEXT_ENABLED", True),
        memory_context_max_tokens=max(
            500, env_int("MEMORY_CONTEXT_MAX_TOKENS", 3000)
        ),
        memory_context_overview_tokens=max(
            100, env_int("MEMORY_CONTEXT_OVERVIEW_TOKENS", 600)
        ),
        memory_context_items_tokens=max(
            0, env_int("MEMORY_CONTEXT_ITEMS_TOKENS", 900)
        ),
        memory_context_topic_tokens=max(
            0, env_int("MEMORY_CONTEXT_TOPIC_TOKENS", 700)
        ),
        memory_context_segment_tokens=max(
            0, env_int("MEMORY_CONTEXT_SEGMENT_TOKENS", 500)
        ),
        memory_context_recent_tokens=max(
            0, env_int("MEMORY_CONTEXT_RECENT_TOKENS", 1200)
        ),
        memory_context_max_topics=max(
            0, env_int("MEMORY_CONTEXT_MAX_TOPICS", 2)
        ),
        memory_context_max_segments=max(
            0, env_int("MEMORY_CONTEXT_MAX_SEGMENTS", 2)
        ),
        memory_context_topic_candidates=max(
            1, env_int("MEMORY_CONTEXT_TOPIC_CANDIDATES", 40)
        ),
        memory_context_recall_turns=max(
            0, env_int("MEMORY_CONTEXT_RECALL_TURNS", 6)
        ),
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
    )

"""Agent Service 配置。

能力目录只来自 Nacos：Skill 用 ZIP 分发，工具全部通过 MCP 执行。进程内不再
保存 iFinD / Tushare / Web 的地址、token 或工具白名单。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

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
    # 快路：chat 走"路由 → 单跳取数 → 成文"，research 侧行为不变。
    # 关掉即整条回退到原来的 ReAct loop，不需要回滚代码。
    fast_path_enabled: bool
    fast_path_answer_max_tokens: int
    fast_path_max_tools: int
    # 快路规划：先让模型决定调哪些工具，失败退回规则路由。
    fast_path_planner_enabled: bool
    fast_path_plan_max_tokens: int
    fast_path_plan_timeout_seconds: float
    fast_path_plan_workers: int
    tool_result_limit: int
    tool_timeout_seconds: float
    tool_max_calls_per_turn: int
    tool_max_calls_per_run: int
    tool_allowed_permissions: tuple[str, ...]
    skill_context_enabled: bool
    skill_context_max_chars: int
    skill_context_max_items: int
    mcp_connect_timeout_seconds: float
    # Nacos 3.3 AI Registry：Skill 与 MCP 的唯一控制面。
    nacos_enabled: bool
    nacos_server_addr: str
    nacos_context_path: str
    nacos_namespace: str
    nacos_username: str
    nacos_password: str
    nacos_access_token: str
    nacos_catalog_ttl_seconds: float
    nacos_detail_ttl_seconds: float
    nacos_timeout_seconds: float
    nacos_detail_timeout_seconds: float
    nacos_cache_dir: str
    nacos_skill_max_bytes: int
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
    memory_service_top_k: int
    memory_service_min_score: float
    # 用户投资画像注入（读 API 侧 /internal/v1，只读）
    user_profile_enabled: bool
    user_profile_cache_ttl_seconds: int
    # 记忆写入：extract=规则过滤+LLM 结构化抽取（默认），raw=旧的问答原文写入
    memory_extract_mode: str = "extract"
    memory_extract_max_items: int = 3
    memory_extract_timeout_seconds: float = 25.0
    # 混合推理模型（Qwen3 等）的思考开关：None 表示不干预，交厂商默认。
    llm_enable_thinking: bool | None = None
    # 记忆服务 MCP 工具面（读链路）。为空则用默认 http://127.0.0.1:8766/mcp
    memory_mcp_url: str = ""
    memory_mcp_timeout_seconds: float = 30.0

    @property
    def is_dev(self) -> bool:
        return self.app_env.lower() in {"dev", "local", "test"}

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    sanitize_no_proxy()
    return Settings(
        app_env=os.getenv("APP_ENV", "dev"),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        agent_database_url=database_url("AGENT_DATABASE_URL", DEFAULT_AGENT_DATABASE_URL),
        api_service_url=os.getenv("API_SERVICE_URL", "http://127.0.0.1:8000").rstrip("/"),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.scnet.cn/api/llm/v1").rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "GLM-5.3-Flash-Event"),
        llm_temperature=env_float("LLM_TEMPERATURE", 0.2),
        llm_max_tokens=env_int("LLM_MAX_TOKENS", 2048),
        llm_timeout_seconds=env_float("LLM_TIMEOUT_SECONDS", 60.0),
        llm_context_size=max(4096, env_int("LLM_CONTEXT_SIZE", 1000000)),
        # 三态：不填按厂商默认；填 false 表示显式关闭思考（Qwen3 等混合推理模型）。
        llm_enable_thinking=env_optional_bool("LLM_ENABLE_THINKING"),
        llm_fallback_base_url=os.getenv("LLM_FALLBACK_BASE_URL", "").rstrip("/"),
        llm_fallback_api_key=os.getenv("LLM_FALLBACK_API_KEY", ""),
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", ""),
        redis_url=os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"),
        redis_prefix=os.getenv("REDIS_PREFIX", "ira"),
        max_steps=env_int("MAX_STEPS", 6),
        # 普通聊天和深度研究共用同一个 Agent，但预算必须分开：
        # 聊天要快（3 次迭代内成文），研究要够深（默认 10 次迭代）。
        research_max_steps=max(1, env_int("RESEARCH_MAX_STEPS", 10)),
        # 工具面：聊天只给少量高相关工具，研究允许更宽。
        chat_max_tools=max(1, env_int("CHAT_MAX_TOOLS", 8)),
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
        raw_passthrough=env_bool("RAW_PASSTHROUGH", True),
        fast_path_enabled=env_bool("FAST_PATH_ENABLED", True),
        fast_path_answer_max_tokens=max(
            256, env_int("FAST_PATH_ANSWER_MAX_TOKENS", 2048)
        ),
        fast_path_max_tools=max(1, env_int("FAST_PATH_MAX_TOOLS", 5)),
        # 规划默认关：当前主力模型是推理模型，规划一次要 30-45 秒，
        # 且长时间挂起容易被网关 503。接入非推理小模型后再打开。
        fast_path_planner_enabled=env_bool("FAST_PATH_PLANNER_ENABLED", False),
        fast_path_plan_max_tokens=max(256, env_int("FAST_PATH_PLAN_MAX_TOKENS", 2048)),
        fast_path_plan_timeout_seconds=max(
            5.0, env_float("FAST_PATH_PLAN_TIMEOUT_SECONDS", 45.0)
        ),
        fast_path_plan_workers=max(1, env_int("FAST_PATH_PLAN_WORKERS", 3)),
        tool_result_limit=env_int("TOOL_RESULT_LIMIT", 32000),
        tool_timeout_seconds=max(1.0, env_float("TOOL_TIMEOUT_SECONDS", 30.0)),
        tool_max_calls_per_turn=max(0, env_int("TOOL_MAX_CALLS_PER_TURN", 0)),
        tool_max_calls_per_run=max(0, env_int("TOOL_MAX_CALLS_PER_RUN", 0)),
    # MCP 数据源在 Nacos 里没有声明 read_only_tools，工具定义会被标成 write；
    # 不放开这里，所有 iFinD 取数工具都会被权限检查拒绝，只剩网页搜索可用。
    tool_allowed_permissions=tuple(
        item.strip()
        for item in os.getenv("TOOL_ALLOWED_PERMISSIONS", "read,write").split(",")
        if item.strip()
    ),
        skill_context_enabled=env_bool("SKILL_CONTEXT_ENABLED", True),
        skill_context_max_chars=max(0, env_int("SKILL_CONTEXT_MAX_CHARS", 1200)),
        skill_context_max_items=max(0, env_int("SKILL_CONTEXT_MAX_ITEMS", 3)),
        mcp_connect_timeout_seconds=max(1.0, env_float("MCP_CONNECT_TIMEOUT_SECONDS", 10.0)),
        nacos_enabled=env_bool("NACOS_ENABLED", True),
        nacos_server_addr=os.getenv("NACOS_SERVER_ADDR", "127.0.0.1:8848").strip()
        or "127.0.0.1:8848",
        nacos_context_path=os.getenv("NACOS_CONTEXT_PATH", "/nacos").strip() or "/nacos",
        nacos_namespace=os.getenv("NACOS_NAMESPACE", "").strip(),
        nacos_username=os.getenv("NACOS_USERNAME", "").strip(),
        nacos_password=os.getenv("NACOS_PASSWORD", "").strip(),
        nacos_access_token=os.getenv("NACOS_ACCESS_TOKEN", "").strip(),
        nacos_catalog_ttl_seconds=max(1.0, env_float("NACOS_CATALOG_TTL_SECONDS", 5.0)),
        nacos_detail_ttl_seconds=max(10.0, env_float("NACOS_DETAIL_TTL_SECONDS", 300.0)),
        nacos_timeout_seconds=max(0.5, env_float("NACOS_TIMEOUT_SECONDS", 3.0)),
        nacos_detail_timeout_seconds=max(
            1.0, env_float("NACOS_DETAIL_TIMEOUT_SECONDS", 10.0)
        ),
        nacos_cache_dir=os.getenv("NACOS_CACHE_DIR", "").strip(),
        nacos_skill_max_bytes=max(
            1024, env_int("NACOS_SKILL_MAX_BYTES", 2 * 1024 * 1024)
        ),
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
        memory_service_url=os.getenv("MEMORY_SERVICE_URL", "").strip(),
        memory_service_top_k=max(1, env_int("MEMORY_SERVICE_TOP_K", 5)),
        memory_service_min_score=env_float("MEMORY_SERVICE_MIN_SCORE", 0.45),
        user_profile_enabled=env_bool("USER_PROFILE_ENABLED", True),
        user_profile_cache_ttl_seconds=max(0, env_int("USER_PROFILE_CACHE_TTL_SECONDS", 60)),
        memory_extract_mode=os.getenv("MEMORY_EXTRACT_MODE", "extract").strip() or "extract",
        memory_extract_max_items=max(0, env_int("MEMORY_EXTRACT_MAX_ITEMS", 3)),
        memory_extract_timeout_seconds=max(
            1.0, env_float("MEMORY_EXTRACT_TIMEOUT_SECONDS", 25.0)
        ),
        memory_mcp_url=os.getenv("MEMORY_MCP_URL", "").strip(),
        memory_mcp_timeout_seconds=max(
            1.0, env_float("MEMORY_MCP_TIMEOUT_SECONDS", 30.0)
        ),
    )
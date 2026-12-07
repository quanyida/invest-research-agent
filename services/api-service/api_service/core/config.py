"""API Service 配置。只包含用户侧业务需要的字段，不读取 Agent 配置。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

from packages.env import ROOT, database_url, env_bool, env_float, env_int, load_dotenv, sanitize_no_proxy

DEFAULT_API_DATABASE_URL = (
    "postgresql+psycopg://invest_api:ira_dev_9f3c@127.0.0.1:55432/invest_api"
)

@dataclass(frozen=True)
class Settings:
    app_env: str
    app_secret: str
    app_base_url: str
    log_level: str
    api_database_url: str
    llm_model: str
    model_max_attempts: int
    task_timeout_seconds: float
    session_ttl_hours: int
    chat_detach_seconds: float
    chat_timeout_seconds: float
    orphan_threshold_seconds: float
    result_reconcile_interval_seconds: float
    agent_service_url: str
    agent_internal_token: str
    agent_internal_timeout_seconds: float
    nacos_enabled: bool
    nacos_server_addr: str
    nacos_context_path: str
    nacos_namespace: str
    nacos_username: str
    nacos_password: str
    nacos_access_token: str
    nacos_timeout_seconds: float

    @property
    def is_dev(self) -> bool:
        return self.app_env.lower() in {"dev", "local", "test"}

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    sanitize_no_proxy()
    return Settings(
        app_env=os.getenv("APP_ENV", "dev"),
        app_secret=os.getenv("APP_SECRET", "dev-only-change-me"),
        app_base_url=os.getenv("APP_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        api_database_url=database_url("API_DATABASE_URL", DEFAULT_API_DATABASE_URL),
        llm_model=os.getenv("LLM_MODEL", "scnet/SCNet-Max"),
        model_max_attempts=env_int("MODEL_MAX_ATTEMPTS", 4),
        task_timeout_seconds=env_float("TASK_TIMEOUT_SECONDS", 180.0),
        session_ttl_hours=env_int("SESSION_TTL_HOURS", 24),
        chat_detach_seconds=env_float("CHAT_DETACH_SECONDS", 30.0),
        chat_timeout_seconds=env_float("CHAT_TIMEOUT_SECONDS", 60.0),
        orphan_threshold_seconds=env_float("ORPHAN_THRESHOLD_SECONDS", 90.0),
        result_reconcile_interval_seconds=max(
            1.0, env_float("RESULT_RECONCILE_INTERVAL_SECONDS", 30.0)
        ),
        agent_service_url=os.getenv("AGENT_SERVICE_URL", "http://127.0.0.1:8001").rstrip("/"),
        agent_internal_token=os.getenv("AGENT_INTERNAL_TOKEN", "dev-internal-token"),
        agent_internal_timeout_seconds=env_float("AGENT_INTERNAL_TIMEOUT_SECONDS", 10.0),
        nacos_enabled=env_bool("NACOS_ENABLED", True),
        nacos_server_addr=os.getenv("NACOS_SERVER_ADDR", "127.0.0.1:8848").strip()
        or "127.0.0.1:8848",
        nacos_context_path=os.getenv("NACOS_CONTEXT_PATH", "/nacos").strip() or "/nacos",
        nacos_namespace=os.getenv("NACOS_NAMESPACE", "").strip(),
        nacos_username=os.getenv("NACOS_USERNAME", "").strip(),
        nacos_password=os.getenv("NACOS_PASSWORD", "").strip(),
        nacos_access_token=os.getenv("NACOS_ACCESS_TOKEN", "").strip(),
        nacos_timeout_seconds=max(0.5, env_float("NACOS_TIMEOUT_SECONDS", 3.0)),
    )
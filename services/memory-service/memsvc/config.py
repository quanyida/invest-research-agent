# -*- coding: utf-8 -*-
"""配置加载。

不引入 python-dotenv，自己解析同目录上一级的 .env，
少一个依赖，行为也可控。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _load_dotenv(path: Path) -> None:
    """把 .env 里没被系统环境变量覆盖的键写进 os.environ。"""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        # 系统环境变量优先，方便临时覆盖
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
    database_url: str
    embedding_base_url: str
    embedding_api_key: str
    embedding_model: str
    embedding_dim: int
    embed_batch_size: int
    embed_timeout: float
    hnsw_ef_search: int
    db_pool_size: int
    mcp_enabled: bool
    mcp_host: str
    mcp_port: int
    # dreaming 需要一个 LLM 才能做"对照原文纠错"，没配就不启用
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    dream_enabled: bool
    dream_hour: int
    dream_min_new_notes: int
    dream_idle_hours: int


def load_settings() -> Settings:
    _load_dotenv(_ENV_PATH)

    database_url = os.environ.get("MEMSVC_DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError(
            "缺少 MEMSVC_DATABASE_URL，请复制 .env.example 为 .env 并填写",
        )

    api_key = os.environ.get("MEMSVC_EMBEDDING_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("缺少 MEMSVC_EMBEDDING_API_KEY")

    return Settings(
        database_url=database_url,
        embedding_base_url=os.environ.get(
            "MEMSVC_EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1",
        ).rstrip("/"),
        embedding_api_key=api_key,
        embedding_model=os.environ.get(
            "MEMSVC_EMBEDDING_MODEL", "BAAI/bge-m3",
        ),
        # bge-m3 固定 1024，表结构已按此建
        embedding_dim=int(os.environ.get("MEMSVC_EMBEDDING_DIM", "1024")),
        embed_batch_size=int(os.environ.get("MEMSVC_EMBED_BATCH_SIZE", "16")),
        embed_timeout=float(os.environ.get("MEMSVC_EMBED_TIMEOUT", "30")),
        hnsw_ef_search=int(os.environ.get("MEMSVC_HNSW_EF_SEARCH", "100")),
        # PG 每条连接是一个进程，池开太大会把时间浪费在进程切换上
        db_pool_size=int(os.environ.get("MEMSVC_DB_POOL_SIZE", "5")),
        # MCP 工具面与 HTTP 面同进程，指向同一个 store：关掉则只保留 hook 用的 HTTP
        mcp_enabled=os.environ.get("MEMSVC_MCP_ENABLED", "1").strip().lower()
        not in ("0", "false", "no", ""),
        mcp_host=os.environ.get("MEMSVC_MCP_HOST", "127.0.0.1").strip(),
        mcp_port=int(os.environ.get("MEMSVC_MCP_PORT", "8766")),
        llm_base_url=os.environ.get("MEMSVC_LLM_BASE_URL", "").strip(),
        llm_api_key=os.environ.get("MEMSVC_LLM_API_KEY", "").strip(),
        llm_model=os.environ.get("MEMSVC_LLM_MODEL", "qwen3.6-flash").strip(),
        # 默认开：LLM 没配时 run_user_dream 自己会跳过，不用开关兜底
        dream_enabled=os.environ.get("MEMSVC_DREAM_ENABLED", "1").strip().lower()
        not in ("0", "false", "no", ""),
        dream_hour=int(os.environ.get("MEMSVC_DREAM_HOUR", "3")),
        dream_min_new_notes=int(os.environ.get("MEMSVC_DREAM_MIN_NOTES", "5")),
        dream_idle_hours=int(os.environ.get("MEMSVC_DREAM_IDLE_HOURS", "3")),
    )

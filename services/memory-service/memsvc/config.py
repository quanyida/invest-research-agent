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
    )

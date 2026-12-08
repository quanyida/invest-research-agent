"""无数据库依赖的环境读取工具，供两个服务各自的 core.config 使用。"""
from __future__ import annotations

import os
from pathlib import Path

# services/<service>/<package>/core/config.py -> parents[4] 是仓库根；
# packages/env.py 的上一级就是仓库根。
ROOT = Path(__file__).resolve().parent.parent

def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ.setdefault(key, value)

def sanitize_no_proxy() -> None:
    """Drop bracketed IPv6 entries that crash httpx 0.27.2 with InvalidURL."""
    for name in ("NO_PROXY", "no_proxy"):
        raw = os.getenv(name)
        if not raw:
            continue
        parts = [part.strip() for part in raw.split(",")]
        kept = [part for part in parts if part and not (part.startswith("[") and part.endswith("]"))]
        cleaned = ",".join(kept)
        if cleaned != raw.strip():
            os.environ[name] = cleaned

def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default

def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}

def env_optional_bool(name: str) -> bool | None:
    """三态开关：未设置返回 None，其余按布尔解析。"""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default

def database_url(name: str, default: str) -> str:
    return os.getenv(name, default).strip()
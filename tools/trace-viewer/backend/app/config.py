from dataclasses import dataclass
from pathlib import Path
import os

DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "traces.db"

def integer(name: str, default: int, minimum: int, maximum: int) -> int:
    n = int(os.getenv(name, default))
    if not minimum <= n <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return n


@dataclass(frozen=True)
class Config:
    db: Path = DEFAULT_DB
    retention_days: int = 14
    retention_interval_seconds: int = 900
    compressed_bytes: int = 512 * 1024
    body_bytes: int = 1024 * 1024
    max_batch_spans: int = 2000
    max_stored_spans_per_trace: int = 5000
    max_detail_spans: int = 800
    frontend_port: int = 5173
    backend_port: int = 4318

    @classmethod
    def from_env(cls):
        return cls(
            db=Path(os.getenv("TRACE_VIEWER_DB", str(DEFAULT_DB))).expanduser().resolve(),
            retention_days=integer("TRACE_VIEWER_RETENTION_DAYS", 14, 1, 90),
            frontend_port=integer("TRACE_VIEWER_FRONTEND_PORT", 5173, 1, 65535),
            backend_port=integer("TRACE_VIEWER_BACKEND_PORT", 4318, 1, 65535),
        )

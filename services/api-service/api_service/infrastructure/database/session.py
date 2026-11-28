"""API Service 独占的 api_db Engine / Session；不持有 Agent DB 连接。"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from api_service.core.config import get_settings

_settings = get_settings()

def _create_engine(url: str) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        future=True,
    )

api_engine = _create_engine(_settings.api_database_url)

ApiSessionLocal = sessionmaker(
    bind=api_engine, class_=Session, expire_on_commit=False, autoflush=False
)

@contextmanager
def _scoped(factory: sessionmaker, settings: dict[str, str]) -> Iterator[Session]:
    db = factory()
    try:
        if settings:
            assignments = ", ".join(
                f"set_config('app.{name}', :{name}, true)" for name in settings
            )
            db.execute(text(f"select {assignments}"), settings)
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

@contextmanager
def api_session_scope() -> Iterator[Session]:
    with _scoped(ApiSessionLocal, {}) as db:
        yield db

@contextmanager
def api_tenant_scope(tenant_id: uuid.UUID, user_id: uuid.UUID) -> Iterator[Session]:
    with _scoped(
        ApiSessionLocal,
        {"tenant_id": str(tenant_id), "user_id": str(user_id)},
    ) as db:
        yield db

@contextmanager
def api_session_token_scope(token_hash: str) -> Iterator[Session]:
    with _scoped(ApiSessionLocal, {"session_hash": token_hash}) as db:
        yield db
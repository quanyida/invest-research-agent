"""Agent Service 独占的 agent_db Engine / Session；不持有 API DB 连接。"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from agent_service.core.config import get_settings

_settings = get_settings()

def _create_engine(url: str) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        future=True,
    )

agent_engine = _create_engine(_settings.agent_database_url)

AgentSessionLocal = sessionmaker(
    bind=agent_engine, class_=Session, expire_on_commit=False, autoflush=False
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
def agent_session_scope() -> Iterator[Session]:
    with _scoped(AgentSessionLocal, {}) as db:
        yield db

@contextmanager
def agent_tenant_scope(tenant_id: uuid.UUID, user_id: uuid.UUID) -> Iterator[Session]:
    with _scoped(
        AgentSessionLocal,
        {"tenant_id": str(tenant_id), "user_id": str(user_id)},
    ) as db:
        yield db
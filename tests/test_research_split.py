# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from fastapi.responses import StreamingResponse

from api_service.api.routes import chat
from api_service.core.security import Principal
from api_service.application.services import message_state, submission_recovery
from api_service.clients.agent_client import AgentServiceUnavailable
from packages.contracts import RunCreateResponse, SseEvent

ROOT = Path(__file__).resolve().parents[1]
TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
RUN = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")

class _FakeDB:
    """够用的 Session 替身：区分 count 查询与按 id 取消息。"""

    def __init__(self) -> None:
        self.added: list[object] = []
        self.message: object | None = None

    def add(self, obj: object) -> None:
        self.added.append(obj)
        if getattr(obj, "role", None) == "assistant":
            self.message = obj

    def flush(self) -> None:
        return None

    def scalar(self, statement):
        sql = str(statement).lower()
        if "count(" in sql:
            return 0
        if "from messages" in sql:
            return self.message
        return None

class _Request:
    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = headers or {}
        self.cookies: dict[str, str] = {}

class _FakeAgent:
    def __init__(
        self,
        *,
        run_info: object | None = None,
        events: list[SseEvent] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.run_info = run_info
        self.events = list(events or [])
        self.error = error
        self.calls: list[tuple] = []

    def create_run(self, run_type: str, payload) -> RunCreateResponse:
        self.calls.append(("create_run", run_type, payload))
        if self.error is not None:
            raise self.error
        return RunCreateResponse(
            message_id=payload.message_id,
            status="queued",
        )

    def run_for_message(self, tenant_id: uuid.UUID, user_id: uuid.UUID, message_id: uuid.UUID):
        self.calls.append(("run_for_message", message_id))
        return self.run_info

    async def stream_events_by_message(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        message_id: uuid.UUID,
        *,
        after_seq: int = 0,
    ):
        self.calls.append(("stream_events", message_id, after_seq))
        for event in self.events:
            yield event

def _principal():
    return Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture")

def _patch_request(monkeypatch) -> _FakeDB:
    db = _FakeDB()
    monkeypatch.setattr(chat, "check_origin", lambda _request: None)
    monkeypatch.setattr(chat, "require_principal", lambda _request: _principal())
    monkeypatch.setattr(chat, "_check_rate", lambda _user_id: None)

    @contextmanager
    def fake_scope(*_args, **_kwargs):
        yield db

    monkeypatch.setattr(chat, "tenant_scope", fake_scope)
    monkeypatch.setattr(message_state, "tenant_scope", fake_scope)
    monkeypatch.setattr(submission_recovery, "tenant_scope", fake_scope)
    return db

def _use_agent(monkeypatch, agent: _FakeAgent) -> _FakeAgent:
    monkeypatch.setattr(chat, "get_agent_client", lambda: agent)
    return agent


def test_terminal_event_reconciles_the_api_message_before_it_is_delivered(monkeypatch):
    agent = _use_agent(monkeypatch, _FakeAgent(events=[
        SseEvent(event="done", data={"run_finalized": True}, id=2),
    ]))
    observed = []
    monkeypatch.setattr(chat, "reconcile_message", lambda t, u, m, *, client: observed.append((t, u, m, client)))

    async def receive():
        async for chunk in chat._replay_run(_principal(), MESSAGE, 0):
            assert observed == [(TENANT, USER, MESSAGE, agent)]
            assert "event: done" in chunk

    asyncio.run(receive())

def test_research_returns_message_id_and_stream_url(monkeypatch):
    db = _patch_request(monkeypatch)
    agent = _use_agent(monkeypatch, _FakeAgent())

    payload = chat.research(chat.ChatBody(message="深度研究一下瑞芯微"), _Request())

    kind, run_type, request = agent.calls[0]
    assert kind == "create_run"
    assert run_type == "research"
    assert request.creation_reason == "new_turn"
    assert "run_id" not in payload
    assert payload["stream_url"] == f"/api/v1/messages/{request.message_id}/events"
    assert payload["message_id"] == str(request.message_id)
    assert uuid.UUID(payload["conversation_id"])
    assistant = [item for item in db.added if getattr(item, "role", None) == "assistant"]
    assert len(assistant) == 1
    assert assistant[0].status == "queued"
    assert assistant[0].meta["run_type"] == "research"
    assert "run_id" not in assistant[0].meta

def test_chat_creates_chat_run(monkeypatch):
    """普通聊天也建 run，但 run_type=chat：崩溃后不重试。"""
    db = _patch_request(monkeypatch)
    agent = _use_agent(monkeypatch, _FakeAgent())

    response = chat.chat(chat.ChatBody(message="问题二"), _Request())

    assert isinstance(response, StreamingResponse)
    kind, run_type, request = agent.calls[0]
    assert kind == "create_run"
    assert run_type == "chat"
    assistant = [
        item for item in db.added if getattr(item, "role", None) == "assistant"
    ]
    assert len(assistant) == 1
    # 建任务后状态是 queued，由 worker 抢占改成 running
    assert assistant[0].status == "queued"
    assert assistant[0].meta["run_type"] == "chat"
    assert "run_id" not in assistant[0].meta

def test_chat_keeps_message_recoverable_when_agent_unavailable(monkeypatch):
    db = _patch_request(monkeypatch)
    _use_agent(monkeypatch, _FakeAgent(error=AgentServiceUnavailable("down")))

    response = chat.chat(chat.ChatBody(message="问题"), _Request())

    assert isinstance(response, StreamingResponse)
    assistant = [
        item for item in db.added if getattr(item, "role", None) == "assistant"
    ]
    assert len(assistant) == 1
    assert assistant[0].status == "queued"
    assert assistant[0].submission_status == "unknown"
    assert "run_id" not in assistant[0].meta

def test_only_message_scoped_replay_endpoint_remains():
    paths = {route.path for route in chat.router.routes}
    assert "/api/v1/messages/{message_id}/events" in paths
    assert "/api/v1/runs/{run_id}/events" not in paths
    assert "/api/v1/research/{run_id}/stream" not in paths

def test_cursor_takes_max_of_query_and_header():
    assert chat._resolve_cursor(3, _Request(headers={"last-event-id": "7"})) == 7
    assert chat._resolve_cursor(9, _Request(headers={"last-event-id": "7"})) == 9
    assert chat._resolve_cursor(0, _Request()) == 0

def test_message_events_only_opens_agent_event_stream(monkeypatch):
    _patch_request(monkeypatch)
    events = [SseEvent(id=1, event="meta", data={"message_id": str(MESSAGE)})]
    agent = _use_agent(monkeypatch, _FakeAgent(run_info=SimpleNamespace(), events=events))

    response = chat.message_events(MESSAGE, _Request(), after_seq=4)

    async def drain():
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(drain())

    assert response.status_code == 200
    assert agent.calls == [("stream_events", MESSAGE, 4)]
    assert chunks[0].startswith("id: 1\nevent: meta")

def test_sse_proxy_preserves_event_ids(monkeypatch):
    _patch_request(monkeypatch)
    events = [
        SseEvent(id=1, event="delta", data={"text": "a"}),
        SseEvent(id=2, event="delta", data={"text": "b"}),
        SseEvent(id=None, event="done", data={"status": "done"}),
    ]
    agent = _use_agent(monkeypatch, _FakeAgent(run_info=SimpleNamespace(), events=events))

    async def drain():
        return [chunk async for chunk in chat._replay_run(_principal(), MESSAGE, 5)]

    chunks = asyncio.run(drain())

    assert agent.calls == [("stream_events", MESSAGE, 5)]
    assert chunks[0].startswith("id: 1\nevent: delta")
    assert chunks[1].startswith("id: 2\nevent: delta")
    assert chunks[2].startswith("event: done")

def test_entry_points_renamed():
    assert (ROOT / "services" / "api-service" / "api_service" / "main.py").is_file()
    assert (ROOT / "services" / "agent-service" / "agent_service" / "main.py").is_file()
    assert (ROOT / "services" / "agent-service" / "agent_service" / "worker_main.py").is_file()
    assert not (ROOT / "app").exists()

def test_no_stale_entry_references():
    stale = "app" + ".main"
    paths = [path for path in (ROOT / "tests").rglob("*.py")]
    paths += [
        ROOT / "scripts" / "dev.ps1",
        ROOT / "scripts" / "bootstrap_db.py",
        ROOT / "README.md",
    ]
    offenders = [
        str(path.relative_to(ROOT))
        for path in paths
        if stale in path.read_text(encoding="utf-8")
    ]
    assert offenders == []

def test_api_layer_does_not_import_agentscope():
    paths = sorted((ROOT / "services" / "api-service" / "api_service").rglob("*.py"))
    offenders = [
        str(path.relative_to(ROOT))
        for path in paths
        if "agentscope" in path.read_text(encoding="utf-8").lower()
    ]
    assert offenders == []

def test_api_layer_does_not_import_agent_service():
    """API 层只能通过 AgentClient 访问 Agent，不能 import 其业务模块。"""
    paths = sorted((ROOT / "services" / "api-service" / "api_service").rglob("*.py"))
    offenders: list[str] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        tokens = ("from agent_service ", "from agent_service.", "import agent_service")
        if any(token in text for token in tokens):
            offenders.append(path.name)
    assert offenders == []

def test_agent_service_exposes_internal_api():
    """Agent Service 只对内提供 run 创建/查询/事件流，不再暴露 /execute。"""
    from agent_service.main import app

    paths = {route.path for route in app.routes}
    assert "/execute" not in paths, "同步转发端点已删除"
    assert "/internal/v1/chat-runs" in paths
    assert "/internal/v1/research-runs" in paths
    assert "/internal/v1/runs/by-message/{message_id}" in paths
    assert "/internal/v1/runs/by-message/{message_id}/result" in paths
    assert "/internal/v1/runs/by-message/{message_id}/events" in paths
    assert "/internal/v1/runs/{run_id}" not in paths
    assert "/healthz" in paths
    assert "/readyz" in paths

def test_agent_api_does_not_start_worker():
    main_source = (ROOT / "services" / "agent-service" / "agent_service" / "main.py").read_text(encoding="utf-8")
    worker_source = (ROOT / "services" / "agent-service" / "agent_service" / "worker_main.py").read_text(encoding="utf-8")
    assert "RunWorker" not in main_source
    assert "RunWorker" in worker_source

def test_split_migrations_are_idempotent():
    api_sql = (ROOT / "infra" / "sql" / "api" / "006_conversations_columns.sql").read_text(
        encoding="utf-8"
    )
    agent_sql = (ROOT / "infra" / "sql" / "agent" / "009_session_events_expiry.sql").read_text(
        encoding="utf-8"
    )
    for sql in (api_sql, agent_sql):
        ddl = [
            line.strip().lower()
            for line in sql.splitlines()
            if line.strip() and not line.strip().startswith("--")
        ]
        add_columns = [line for line in ddl if line.startswith("add column")]
        indexes = [line for line in ddl if line.startswith("create index")]
        assert add_columns and all("if not exists" in line for line in add_columns)
        assert indexes and all("if not exists" in line for line in indexes)
    assert "last_message_preview" in api_sql
    assert "message_count" in api_sql
    assert "messages_orphan_idx" in api_sql
    assert "session_events_expiry_idx" in agent_sql

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from api_service.api.routes import chat
from api_service.core.security import Principal
from api_service.application.services import message_state, submission_recovery
from api_service.clients.agent_client import AgentServiceError, AgentServiceUnavailable
from packages.contracts import RunCreateResponse

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
USER_MESSAGE = uuid.UUID("77777777-7777-7777-7777-777777777777")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")


class _DB:
    def __init__(self, *, existing=False, agent_error=False) -> None:
        self.existing = existing
        self.agent_error = agent_error
        self.recovery = False
        self.added = []
        self.message_reads = 0
        self.assistant_lookup_misses = 0
        self.user = SimpleNamespace(
            id=USER_MESSAGE,
            tenant_id=TENANT,
            user_id=USER,
            conversation_id=CONV,
            request_id=REQUEST,
            client_request_id="client-1",
            role="user",
            content="原问题",
            status="done",
            meta={},
        )
        self.assistant = SimpleNamespace(
            id=MESSAGE,
            tenant_id=TENANT,
            user_id=USER,
            conversation_id=CONV,
            request_id=REQUEST,
            client_request_id=None,
            role="assistant",
            content="",
            status="running",
            meta={"run_id": str(RUN), "run_type": "chat", "user_message_id": str(USER_MESSAGE)},
            submission_status="delivered" if existing else "pending",
            submission_attempts=0,
            submission_last_error=None,
            submission_next_retry_at=None,
        )

    def add(self, row):
        self.added.append(row)

    def flush(self):
        return None

    def scalar(self, statement):
        sql = str(statement).lower()
        if "count(" in sql:
            return 0
        if "from messages" in sql:
            self.message_reads += 1
            if "for update" in sql:
                return self.assistant
            if self.existing:
                if self.recovery:
                    return self.assistant if self.message_reads % 2 else self.user
                if self.message_reads == 1:
                    return self.user
                if self.assistant_lookup_misses:
                    self.assistant_lookup_misses -= 1
                    return None
                return self.assistant
            return self.assistant
        return None


def _scope(db):
    @contextmanager
    def fake(*_args, **_kwargs):
        yield db

    return fake


@pytest.fixture(autouse=True)
def state_scope_uses_active_chat_scope(monkeypatch):
    monkeypatch.setattr(
        message_state,
        "tenant_scope",
        lambda *args, **kwargs: submission_recovery.tenant_scope(*args, **kwargs),
    )


def test_duplicate_client_request_returns_original_turn_without_writes(monkeypatch):
    db = _DB(existing=True)
    monkeypatch.setattr(chat, "tenant_scope", _scope(db))
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(db))
    monkeypatch.setattr(chat, "_check_daily_quota", lambda *_args: pytest.fail("duplicate must not check quota"))

    prepared = chat._prepare_turn(
        db,
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
        chat.ChatBody(client_request_id="client-1", message="原问题"),
        "原问题",
        uuid.uuid4(),
        uuid.uuid4(),
    )

    assert prepared.message_id == MESSAGE
    assert prepared.user_message_id == USER_MESSAGE
    assert prepared.request_id == REQUEST
    assert not hasattr(prepared, "run_id")
    assert prepared.idempotent is True
    assert prepared.status == "running"
    assert db.added == []


def test_duplicate_request_still_resolves_after_manual_retry_rotates_request_id():
    db = _DB(existing=True)
    db.assistant_lookup_misses = 1
    db.assistant.request_id = uuid.uuid4()

    prepared = chat._existing_turn(
        db,
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
        "client-1",
    )

    assert prepared is not None
    assert prepared.message_id == MESSAGE
    assert prepared.request_id == db.assistant.request_id
    assert prepared.idempotent is True


def test_duplicate_does_not_call_agent(monkeypatch):
    db = _DB(existing=True)
    monkeypatch.setattr(chat, "tenant_scope", _scope(db))
    monkeypatch.setattr(chat, "get_agent_client", lambda: pytest.fail("duplicate must not create a run"))

    request_id, prepared = chat._start_turn(
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
        chat.ChatBody(client_request_id="client-1", message="原问题"),
        "原问题",
        run_type="chat",
    )

    assert request_id == REQUEST
    assert prepared.idempotent is True


def test_agent_timeout_keeps_message_recoverable(monkeypatch):
    db = _DB()
    assistant = SimpleNamespace(
        id=MESSAGE,
        status="queued",
        meta={"run_id": str(RUN), "run_type": "chat"},
        submission_status="pending",
        submission_attempts=0,
        submission_last_error=None,
        submission_next_retry_at=None,
    )
    created = []

    class Session(_DB):
        def add(self, row):
            created.append(row)
            if getattr(row, "role", None) == "assistant":
                self.assistant = row

    session = Session()
    monkeypatch.setattr(chat, "tenant_scope", _scope(session))
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(session))
    monkeypatch.setattr(chat, "_check_daily_quota", lambda *_args: None)

    class Agent:
        def create_run(self, *_args):
            raise AgentServiceUnavailable("timeout")

    monkeypatch.setattr(chat, "get_agent_client", lambda: Agent())

    _, prepared = chat._start_turn(
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
        chat.ChatBody(message="问题"),
        "问题",
        run_type="chat",
    )

    assert not hasattr(prepared, "run_id")
    assert "run_id" not in created[-1].meta
    assert created[-1].status == "queued"
    assert created[-1].submission_status == "unknown"
    assert created[-1].submission_attempts == 1
    assert created[-1].submission_next_retry_at is not None


def test_agent_5xx_keeps_message_recoverable(monkeypatch):
    created = []

    class Session(_DB):
        def add(self, row):
            created.append(row)
            if getattr(row, "role", None) == "assistant":
                self.assistant = row

    session = Session()
    monkeypatch.setattr(chat, "tenant_scope", _scope(session))
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(session))
    monkeypatch.setattr(chat, "_check_daily_quota", lambda *_args: None)

    class Agent:
        def create_run(self, *_args):
            raise AgentServiceError(502, "BAD_GATEWAY", "upstream failed")

    monkeypatch.setattr(chat, "get_agent_client", lambda: Agent())

    _, prepared = chat._start_turn(
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
        chat.ChatBody(message="问题"),
        "问题",
        run_type="chat",
    )

    assert prepared.submission_status == "unknown"
    assert session.assistant.status == "queued"


def test_concurrent_unique_conflict_returns_committed_original(monkeypatch):
    db = _DB(existing=True)
    scopes = {"n": 0}

    @contextmanager
    def racing_scope(*_args, **_kwargs):
        scopes["n"] += 1
        if scopes["n"] == 1:
            raise IntegrityError("insert", {}, Exception("messages_client_request_uidx"))
        yield db

    monkeypatch.setattr(chat, "tenant_scope", racing_scope)
    monkeypatch.setattr(chat, "get_agent_client", lambda: pytest.fail("race loser must not create a run"))

    request_id, prepared = chat._start_turn(
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
        chat.ChatBody(client_request_id="client-1", message="原问题"),
        "原问题",
    )

    assert request_id == REQUEST
    assert prepared.idempotent is True


def _recovery_db():
    db = _DB(existing=True)
    db.recovery = True
    db.assistant.submission_status = "unknown"
    db.assistant.submission_attempts = 1
    db.assistant.submission_next_retry_at = None
    return db


def test_recovery_replays_idempotent_create(monkeypatch):
    db = _recovery_db()
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(db))
    calls = []

    class Agent:
        def create_run(self, run_type, payload):
            calls.append((run_type, payload))
            return RunCreateResponse(message_id=MESSAGE, status="running", idempotent=True)

    assert submission_recovery.recover_submission(TENANT, USER, MESSAGE, client=Agent())
    assert len(calls) == 1
    assert calls[0][0] == "chat"
    assert calls[0][1].request_id == REQUEST
    assert calls[0][1].creation_reason == "new_turn"
    assert "run_id" not in calls[0][1].model_dump()
    assert db.assistant.submission_status == "delivered"
    assert db.assistant.status == "running"


def test_recovery_creates_missing_run_without_run_id(monkeypatch):
    db = _recovery_db()
    db.assistant.meta.pop("run_id")
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(db))
    captured = {}

    class Agent:
        def create_run(self, run_type, payload):
            captured.update(run_type=run_type, payload=payload)
            return RunCreateResponse(message_id=payload.message_id)

    assert submission_recovery.recover_submission(TENANT, USER, MESSAGE, client=Agent())
    payload = captured["payload"]
    assert captured["run_type"] == "chat"
    assert payload.request_id == REQUEST
    assert payload.creation_reason == "new_turn"
    assert payload.message_id == MESSAGE
    assert payload.conversation_id == CONV
    assert payload.question == "原问题"
    assert "run_id" not in payload.model_dump()
    assert db.assistant.submission_status == "delivered"


def test_recovery_infers_user_retry_for_legacy_message(monkeypatch):
    db = _recovery_db()
    db.assistant.meta["retry_count"] = 1
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(db))
    captured = {}

    class Agent:
        def create_run(self, run_type, payload):
            captured["payload"] = payload
            return RunCreateResponse(message_id=MESSAGE, idempotent=True)

    assert submission_recovery.recover_submission(TENANT, USER, MESSAGE, client=Agent())
    assert captured["payload"].creation_reason == "user_retry"


def test_recovery_unavailable_keeps_unknown_and_backs_off(monkeypatch):
    db = _recovery_db()
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(db))

    class Agent:
        def create_run(self, *_args):
            raise AgentServiceUnavailable("down")

    assert submission_recovery.recover_submission(TENANT, USER, MESSAGE, client=Agent()) is False
    assert db.assistant.submission_status == "unknown"
    assert db.assistant.submission_attempts == 2
    assert db.assistant.submission_last_error == "down"
    assert db.assistant.submission_next_retry_at is not None


def test_submission_claim_migration_is_atomic_and_leased():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    sql = (root / "infra/sql/api/009_submission_recovery.sql").read_text(encoding="utf-8").lower()
    assert "claim_submission_recoveries" in sql
    assert "for update skip locked" in sql
    assert "submission_lease_until" in sql
    assert "submission_next_retry_at <= now()" in sql
    assert "add column if not exists submission_status text default 'delivered'" in sql
    assert "alter column submission_status set default 'pending'" in sql
    assert "update messages set submission_status" not in sql


def test_submission_recovery_index_matches_migration():
    from api_service.infrastructure.database.models import Message

    index = next(
        item for item in Message.__table__.indexes
        if item.name == "messages_submission_recovery_idx"
    )
    predicate = str(index.dialect_options["postgresql"]["where"])
    assert "submission_status" in predicate
    assert "'pending'" in predicate
    assert "'unknown'" in predicate


def test_duplicate_unknown_submission_attempts_recovery(monkeypatch):
    db = _DB(existing=True)
    db.assistant.submission_status = "unknown"
    monkeypatch.setattr(chat, "tenant_scope", _scope(db))
    calls = []
    monkeypatch.setattr(chat, "recover_submission", lambda *args: calls.append(args) or True)

    _, prepared = chat._start_turn(
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
        chat.ChatBody(client_request_id="client-1", message="原问题"),
        "原问题",
    )

    assert calls == [(TENANT, USER, MESSAGE)]
    assert prepared.idempotent is True
    assert not hasattr(prepared, "run_id")


def test_recovery_reconciles_terminal_run_result(monkeypatch):
    db = _recovery_db()
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(db))
    calls = []

    class Agent:
        def create_run(self, run_type, payload):
            assert run_type == "chat"
            assert payload.request_id == REQUEST
            return RunCreateResponse(message_id=MESSAGE, status="done", idempotent=True)

    monkeypatch.setattr(
        "api_service.application.services.result_reconciliation.reconcile_message",
        lambda *args, **_kwargs: calls.append(args) or True,
    )

    assert submission_recovery.recover_submission(TENANT, USER, MESSAGE, client=Agent())
    assert calls == [(TENANT, USER, MESSAGE)]


def test_retry_failed_message_reuses_rows_and_rotates_execution_ids():
    db = _DB(existing=True)
    db.recovery = True
    db.assistant.status = "failed"
    db.assistant.submission_status = "delivered"
    db.assistant.meta["turn"] = 3
    principal = Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture")
    request_id = uuid.uuid4()

    prepared, payload = chat._prepare_retry(db, principal, MESSAGE, request_id)

    assert prepared.message_id == MESSAGE
    assert prepared.user_message_id == USER_MESSAGE
    assert prepared.conversation_id == CONV
    assert not hasattr(prepared, "run_id")
    assert payload.request_id == request_id
    assert payload.creation_reason == "user_retry"
    assert payload.message_id == MESSAGE
    assert payload.question == "原问题"
    assert db.assistant.request_id == request_id
    assert db.assistant.status == "queued"
    assert db.assistant.submission_status == "pending"
    assert "run_id" not in db.assistant.meta
    assert "previous_run_id" not in db.assistant.meta
    assert db.user.client_request_id == "client-1"
    assert db.added == []


def test_retry_active_message_returns_conflict():
    db = _DB(existing=True)
    db.recovery = True
    db.assistant.status = "running"
    db.assistant.submission_status = "delivered"

    with pytest.raises(HTTPException) as raised:
        chat._prepare_retry(
            db,
            Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"),
            MESSAGE,
            uuid.uuid4(),
        )

    assert raised.value.status_code == 409
    assert raised.value.detail["code"] == "RUN_ACTIVE"


def test_retry_route_is_registered():
    assert "/api/v1/messages/{message_id}/retry" in {route.path for route in chat.router.routes}


def test_frontend_unknown_retry_does_not_subscribe_to_missing_run():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "static/assets/app.js").read_text(encoding="utf-8")
    retry = source.split("async function retryMessage", 1)[1].split("async function pollUntilSettled", 1)[0]
    catch = retry.split("} catch (error) {", 1)[1].split("} finally {", 1)[0]
    unknown = catch.split("if (submissionUnknown)", 1)[1].split("} else if", 1)[0]
    assert "submissionUnknown = true" in retry
    assert 'current.status = "queued"' in retry
    assert "await resume()" not in unknown


def test_frontend_retry_uses_original_message_endpoint():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "static/assets/app.js").read_text(encoding="utf-8")
    retry_action = source.split("function renderRetryAction", 1)[1].split("async function retryMessage", 1)[0]
    assert "retryMessage(current.id)" in retry_action
    assert "sendQuestion(question)" not in retry_action
    assert "async function retryMessage(messageId)" in source
    assert '/api/v1/messages/' in source
    assert 'applyAgentEvent("delta_reset"' in source
    assert "async function sendQuestion(rawQuestion)" in source


def test_worker_lease_failure_copy_points_to_in_place_retry():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source = (root / "services/agent-service/agent_service/infrastructure/queue/run_queue.py").read_text(encoding="utf-8")
    assert "回答生成中断，可在原位置重试。" in source
    assert "执行中断，可在原位置重试。" in source
    assert "请重新提问" not in source


@pytest.mark.asyncio
async def test_watch_unknown_submission_reports_retryable_error(monkeypatch):
    monkeypatch.setattr(chat, "recover_submission", lambda *_args: False)
    prepared = chat.PreparedTurn(
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        turn=1,
        submission_status="unknown",
    )

    chunks = [chunk async for chunk in chat._watch_run(
        Principal(user_id=USER, tenant_id=TENANT, email="fixture@pytest.local", role="tester", tenant_name="fixture"), prepared, 1
    )]

    assert len(chunks) == 1
    assert "SUBMISSION_UNKNOWN" in chunks[0]
    assert '"retryable":true' in chunks[0]

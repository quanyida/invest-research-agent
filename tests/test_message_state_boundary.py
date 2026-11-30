from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from api_service.api.routes import chat, conversations
from api_service.application.services import result_reconciliation as rr
from packages.contracts import RunCreateResponse

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
STALE_REQUEST = uuid.UUID("99999999-9999-9999-9999-999999999999")
ROOT = Path(__file__).resolve().parents[1]


def _assistant(**over):
    values = dict(
        id=MESSAGE,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        request_id=REQUEST,
        role="assistant",
        content="",
        status="running",
        meta={"run_type": "chat", "user_message_id": str(uuid.uuid4())},
        submission_status="unknown",
        submission_attempts=1,
        submission_last_error=None,
        submission_next_retry_at=None,
        submission_lease_until=None,
        submission_lease_owner=None,
        updated_at=datetime.now(timezone.utc) - timedelta(hours=1),
        created_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    values.update(over)
    return SimpleNamespace(**values)


class _DB:
    def __init__(self, message):
        self.message = message
        self.executed = []

    def scalar(self, _statement):
        return self.message

    def execute(self, statement, params=None):
        self.executed.append((str(statement), dict(params or {})))


def _scope(db):
    @contextmanager
    def fake(*_args, **_kwargs):
        yield db

    return fake


def test_get_principal_validation_does_not_touch_session(monkeypatch):
    from api_service.api import dependencies
    from api_service.core.security import COOKIE_NAME

    db = SimpleNamespace()

    @contextmanager
    def fake_scope():
        yield db

    monkeypatch.setattr(dependencies, "session_scope", fake_scope)
    monkeypatch.setattr(
        dependencies,
        "resolve_session",
        lambda *_args: SimpleNamespace(tenant_id=TENANT, user_id=USER),
    )
    monkeypatch.setattr(
        dependencies,
        "touch_session",
        lambda *_args: pytest.fail("GET must not update session activity"),
    )
    request = SimpleNamespace(
        method="GET",
        cookies={COOKIE_NAME: "session-token"},
    )

    principal = dependencies.require_principal(request)

    assert principal.tenant_id == TENANT
    assert principal.user_id == USER


def test_list_messages_never_reconciles_or_marks_orphans(monkeypatch):
    message = _assistant()
    db = SimpleNamespace(
        scalar=lambda _statement: SimpleNamespace(
            id=CONV,
            title="会话",
            created_at=message.created_at,
            updated_at=message.updated_at,
            deleted_at=None,
        ),
        scalars=lambda _statement: SimpleNamespace(all=lambda: [message]),
    )

    class Agent:
        def list_evidence(self, *_args):
            return []

        def run_for_message(self, *_args):
            pytest.fail("read path must not query Agent run state")

    monkeypatch.setattr(conversations, "tenant_scope", _scope(db))
    monkeypatch.setattr(
        conversations,
        "require_principal",
        lambda _request: SimpleNamespace(tenant_id=TENANT, user_id=USER),
    )
    monkeypatch.setattr(conversations, "get_agent_client", lambda: Agent())
    monkeypatch.setattr(
        conversations,
        "reconcile_message",
        lambda *_args, **_kwargs: pytest.fail("read path must not reconcile"),
        raising=False,
    )

    payload = conversations.list_messages(CONV, SimpleNamespace())

    assert payload["items"][0]["status"] == "running"
    assert message.status == "running"


@pytest.mark.asyncio
async def test_watch_run_does_not_write_message_state(monkeypatch):
    class Agent:
        def run_for_message(self, *_args):
            return SimpleNamespace(id=uuid.uuid4(), status="done")

    async def replay(*_args, **_kwargs):
        yield 'event: done\ndata: {"status":"done"}\n\n'

    monkeypatch.setattr(chat, "get_agent_client", lambda: Agent())
    monkeypatch.setattr(chat, "_replay_run", replay)
    monkeypatch.setattr(
        chat,
        "reconcile_message",
        lambda *_args, **_kwargs: pytest.fail("SSE forwarding must not reconcile"),
        raising=False,
    )
    prepared = chat.PreparedTurn(
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        turn=1,
        submission_status="delivered",
    )

    chunks = [
        chunk
        async for chunk in chat._watch_run(
            SimpleNamespace(tenant_id=TENANT, user_id=USER), prepared, 30
        )
    ]

    assert chunks == ['event: done\ndata: {"status":"done"}\n\n']


def test_submission_events_reject_stale_request_id(monkeypatch):
    from api_service.application.services import message_state

    message = _assistant()
    monkeypatch.setattr(message_state, "tenant_scope", _scope(_DB(message)))

    assert message_state.mark_submission_unknown(
        TENANT, USER, MESSAGE, STALE_REQUEST, "late timeout"
    ) is False
    assert message_state.mark_submission_delivered(
        TENANT, USER, MESSAGE, STALE_REQUEST
    ) is False
    assert message.submission_status == "unknown"
    assert message.submission_attempts == 1


def test_recovery_ignores_delivery_completion_after_request_rotation(monkeypatch):
    from api_service.application.services import message_state, submission_recovery

    class RotatingDB(_DB):
        def __init__(self, message):
            super().__init__(message)
            self.rows = iter([message, SimpleNamespace(
                id=uuid.uuid4(),
                client_request_id="client-1",
                role="user",
                content="原问题",
            ), message])

        def scalar(self, statement):
            return next(self.rows)

    message = _assistant()
    db = RotatingDB(message)
    monkeypatch.setattr(message_state, "tenant_scope", _scope(db))
    monkeypatch.setattr(submission_recovery, "tenant_scope", _scope(db))

    class Agent:
        def create_run(self, _run_type, _payload):
            message.request_id = STALE_REQUEST
            return RunCreateResponse(message_id=MESSAGE, status="running")

    assert submission_recovery.recover_submission(
        TENANT, USER, MESSAGE, client=Agent()
    ) is False
    assert message.request_id == STALE_REQUEST
    assert message.submission_status == "unknown"
    assert message.status == "running"


def test_pending_reconciliation_runs_orphan_check_after_results(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "api_service.application.services.submission_recovery.recover_pending_submissions",
        lambda limit: calls.append(("submission", limit)) or 0,
    )
    monkeypatch.setattr(rr, "pending_reconcile_messages", lambda limit: [])
    monkeypatch.setattr(
        rr,
        "reconcile_orphans",
        lambda limit, threshold: calls.append(("orphans", limit, threshold)) or 2,
        raising=False,
    )

    assert rr.reconcile_pending_results(7, orphan_threshold_seconds=90) == 2
    assert calls == [("submission", 7), ("orphans", 7, 90)]


def test_orphan_reconciler_marks_only_confirmed_missing_run(monkeypatch):
    from api_service.application.services import message_state

    calls = []
    monkeypatch.setattr(rr, "pending_orphan_messages", lambda limit, threshold: [{
        "tenant_id": TENANT,
        "user_id": USER,
        "message_id": MESSAGE,
        "request_id": REQUEST,
    }])
    monkeypatch.setattr(rr, "reconcile_message", lambda *_args, **_kwargs: False)

    class Agent:
        def run_for_message(self, *_args):
            return None

    monkeypatch.setattr(rr, "get_agent_client", lambda: Agent())
    monkeypatch.setattr(
        message_state,
        "mark_orphaned",
        lambda *args: calls.append(args) or True,
    )

    assert rr.reconcile_orphans(5, 90) == 1
    assert calls == [(TENANT, USER, MESSAGE, REQUEST)]


def test_orphan_reconciler_skips_agent_outage(monkeypatch):
    from api_service.clients.agent_client import AgentServiceError
    from api_service.application.services import message_state

    monkeypatch.setattr(rr, "pending_orphan_messages", lambda limit, threshold: [{
        "tenant_id": TENANT,
        "user_id": USER,
        "message_id": MESSAGE,
        "request_id": REQUEST,
    }])
    monkeypatch.setattr(rr, "reconcile_message", lambda *_args, **_kwargs: False)

    class Agent:
        def run_for_message(self, *_args):
            raise AgentServiceError(503, "UNAVAILABLE", "down")

    monkeypatch.setattr(rr, "get_agent_client", lambda: Agent())
    monkeypatch.setattr(
        message_state,
        "mark_orphaned",
        lambda *_args: pytest.fail("outage must not mark orphan"),
    )

    assert rr.reconcile_orphans(5, 90) == 0


def test_assistant_state_assignments_are_centralized():
    import re

    source_root = ROOT / "services/api-service/api_service"
    allowed = {
        source_root / "domain/message_status.py",
        source_root / "application/services/message_state.py",
    }
    assignment = re.compile(r"\b(?:message|row)\.(?:status|submission_status)\s*=(?!=)")
    offenders = []
    for path in source_root.rglob("*.py"):
        if path in allowed:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if assignment.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{number}")
    assert offenders == []


def test_new_assistant_message_preserves_turn_for_retry():
    from api_service.application.services import message_state

    message = message_state.build_assistant_message(
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        run_type="chat",
        turn=3,
        user_message_id=uuid.uuid4(),
        created_at=datetime.now(timezone.utc),
    )

    assert message.meta["turn"] == 3


def test_bootstrap_verifies_orphan_scan_owner_and_execute():
    source = (ROOT / "scripts/bootstrap_db.py").read_text(encoding="utf-8")
    verify = source.split("def _verify_api(conn)", 1)[1].split("def _verify_agent", 1)[0]
    assert "pending_orphan_messages" in verify
    assert "pending_orphan_messages(integer, double precision)" in verify


def test_orphan_scan_migration_is_rls_safe_and_incremental():
    sql = (ROOT / "infra/sql/api/010_orphan_reconcile.sql").read_text(encoding="utf-8").lower()
    assert "pending_orphan_messages" in sql
    assert "security definer" in sql
    assert "set search_path = public, pg_temp" in sql
    assert "submission_status = 'delivered'" in sql
    assert "updated_at < now()" in sql
    assert "for update skip locked" in sql
    assert "revoke all on function pending_orphan_messages" in sql
    assert "grant execute on function pending_orphan_messages" in sql

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from api_service.api.routes import chat, conversations
from api_service.application.services import result_reconciliation as rr
from api_service.application.services import submission_recovery
from packages.contracts import RunCreateRequest, RunCreateResponse

ROOT = Path(__file__).resolve().parents[1]
TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")


def _create_payload() -> RunCreateRequest:
    return RunCreateRequest(
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        question="问题",
        creation_reason="new_turn",
    )


def test_create_contract_does_not_expose_or_require_run_id():
    payload = _create_payload()
    assert "run_id" not in payload.model_dump()
    response = RunCreateResponse(message_id=MESSAGE)
    assert response.model_dump(mode="json") == {
        "message_id": str(MESSAGE),
        "status": "queued",
        "idempotent": False,
    }


def test_public_turn_payload_uses_message_scoped_stream():
    prepared = chat.PreparedTurn(
        conversation_id=CONV,
        message_id=MESSAGE,
        turn=1,
        request_id=REQUEST,
    )
    payload = chat._response_payload(prepared)
    assert "run_id" not in payload
    assert payload["stream_url"] == f"/api/v1/messages/{MESSAGE}/events"
    assert not hasattr(prepared, "run_id")


def test_public_message_meta_filters_legacy_run_ids():
    row = SimpleNamespace(
        id=MESSAGE,
        role="assistant",
        content="回答",
        status="done",
        created_at=SimpleNamespace(isoformat=lambda: "2026-11-29T00:00:00+00:00"),
        meta={"run_id": str(RUN), "previous_run_id": str(uuid.uuid4()), "turn": 1},
    )
    assert "run_id" not in conversations._message_payload(row, [])["meta"]
    assert "previous_run_id" not in conversations._message_payload(row, [])["meta"]
    latest = conversations._last_message_payload(
        {
            "id": MESSAGE,
            "status": "done",
            "content": "回答",
            "created_at": row.created_at,
            "meta": row.meta,
        }
    )
    assert "run_id" not in latest["meta"]


def test_public_sse_strips_nested_run_ids():
    assert chat._public_event_data(
        {"run_id": str(RUN), "nested": [{"run_id": str(RUN), "text": "a"}]}
    ) == {"nested": [{"text": "a"}]}


def test_reconcile_rejects_stale_attempt_result():
    message = SimpleNamespace(
        id=MESSAGE,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        request_id=REQUEST,
        status="queued",
        content="",
        meta={"run_id": str(RUN)},
        updated_at=None,
    )
    result = SimpleNamespace(
        request_id=uuid.uuid4(),
        status="done",
        result_ready=True,
        answer="旧结果",
        run_id=RUN,
        run_type="chat",
        turn=1,
        usage={},
        meta={},
    )
    db = SimpleNamespace(execute=lambda *_args, **_kwargs: None)
    assert rr.apply_run_result(db, message, result) is False
    assert message.status == "queued"
    assert message.content == ""


def test_result_merge_removes_legacy_run_ids():
    message = SimpleNamespace(
        meta={"run_id": str(RUN), "previous_run_id": str(RUN), "queued": True}
    )
    result = SimpleNamespace(
        request_id=REQUEST,
        run_id=RUN,
        run_type="chat",
        turn=2,
        meta={"run_id": str(RUN)},
    )
    assert rr._merge_meta(message, result) == {"run_type": "chat", "turn": 2}


def test_submission_recovery_needs_only_message_and_request():
    class DB:
        def scalar(self, _statement):
            return SimpleNamespace(id=MESSAGE, request_id=REQUEST, content="问题", client_request_id=None)

    payload, run_type = submission_recovery._submission_payload(
        DB(),
        TENANT,
        USER,
        SimpleNamespace(
            id=MESSAGE,
            conversation_id=CONV,
            request_id=REQUEST,
            meta={"run_type": "chat", "user_message_id": str(MESSAGE)},
        ),
    )
    assert run_type == "chat"
    assert payload.message_id == MESSAGE
    assert payload.request_id == REQUEST
    assert "run_id" not in payload.model_dump()


def test_agent_message_routes_replace_run_scoped_routes():
    from agent_service.api import internal

    paths = {route.path for route in internal.router.routes}
    assert "/internal/v1/runs/by-message/{message_id}/result" in paths
    assert "/internal/v1/runs/by-message/{message_id}/events" in paths
    assert "/internal/v1/runs/{run_id}/events" not in paths


def test_latest_message_run_lookup_is_deterministic(monkeypatch):
    from contextlib import contextmanager
    from agent_service.infrastructure.queue import run_queue

    captured = {}

    class DB:
        def execute(self, statement, params=None):
            captured["sql"] = str(statement)
            return SimpleNamespace(
                mappings=lambda: SimpleNamespace(first=lambda: {"id": RUN})
            )

    @contextmanager
    def scope(*_args):
        yield DB()

    monkeypatch.setattr(run_queue, "session_scope", scope)
    assert run_queue.run_for_message(TENANT, USER, MESSAGE) == {"id": RUN}
    assert "request_id" in captured["sql"]
    assert "created_at desc, id desc" in captured["sql"].lower()


def test_message_result_lookup_uses_latest_run(monkeypatch):
    from contextlib import contextmanager
    from agent_service.infrastructure.queue import run_queue

    captured = {}

    class DB:
        def execute(self, statement, params=None):
            captured["sql"] = str(statement)
            captured["params"] = params
            return SimpleNamespace(
                mappings=lambda: SimpleNamespace(first=lambda: {"id": RUN})
            )

    @contextmanager
    def scope(*_args):
        yield DB()

    monkeypatch.setattr(run_queue, "tenant_scope", scope)
    assert run_queue.load_result_for_message(TENANT, USER, MESSAGE) == {"id": RUN}
    assert "message_id = :message_id" in captured["sql"]
    assert captured["params"]["message_id"] == str(MESSAGE)
    assert "r.created_at desc, r.id desc" in captured["sql"].lower()
    assert "request_id" in captured["sql"]


def test_message_lookup_migration_is_incremental_and_idempotent():
    sql = (ROOT / "infra/sql/agent/011_message_run_lookup.sql").read_text(encoding="utf-8")
    assert "create index if not exists chat_runs_latest_message_idx" in sql.lower()
    assert "created_at desc, id desc" in sql.lower()


def test_frontend_uses_message_id_for_all_replay_paths():
    source = (ROOT / "static/assets/app.js").read_text(encoding="utf-8")
    assert "/api/v1/runs/" not in source
    assert "meta.run_id" not in source
    assert "created.run_id" not in source
    assert "/api/v1/messages/" in source
    assert 'encodeURIComponent(messageId) + "/events' in source


def test_api_python_does_not_read_or_write_run_id():
    offenders = []
    for path in (ROOT / "services/api-service/api_service").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if 'meta.get("run_id")' in source or '"run_id": str(' in source:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []

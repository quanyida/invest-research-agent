# -*- coding: utf-8 -*-
"""API 侧按 run_id 幂等回填最终结果。

跨库没有共享事务：Agent 只保证 ``run_results`` 可重复读取，API 负责把结果
写进消息，并且重复执行不会重复计数。这些测试覆盖成功 / 质量问题 / 失败 /
未就绪 / Agent 不可用几条分支。
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agent_service.infrastructure.queue import run_queue
from api_service.application.services import result_reconciliation as rr
from api_service.clients.agent_client import AgentServiceError
from packages.contracts import RunResult

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")


class _DB:
    def __init__(self, message=None) -> None:
        self.message = message
        self.executed: list[tuple[str, dict]] = []
        self.scalars = 0

    def execute(self, stmt, params=None):
        self.executed.append((str(stmt), dict(params or {})))

    def scalar(self, _stmt):
        self.scalars += 1
        return self.message


def _message(status="queued", meta=None, content=""):
    return SimpleNamespace(
        id=MESSAGE,
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        request_id=REQUEST,
        status=status,
        content=content,
        meta=dict(meta or {}),
        updated_at=None,
    )


def _result(**over) -> RunResult:
    values = dict(
        run_id=RUN,
        status="done",
        answer="final answer",
        message_id=MESSAGE,
        request_id=REQUEST,
        run_type="chat",
        usage={},
        meta={},
        turn=2,
    )
    values.update(over)
    return RunResult(**values)


def _usage_param(db: _DB) -> dict:
    return [p for sql, p in db.executed if "usage_daily" in sql][0]


def test_done_result_fills_content_status_and_meta():
    db = _DB()
    message = _message(meta={"run_id": str(RUN), "run_type": "chat", "queued": True})

    assert rr.apply_run_result(db, message, _result()) is True

    assert message.content == "final answer"
    assert message.status == "done"
    assert message.meta == {"run_type": "chat", "turn": 2}
    assert any("update conversations" in sql for sql, _ in db.executed)


def test_partial_answer_counts_as_success():
    db = _DB()
    message = _message(status="running")

    assert rr.apply_run_result(db, message, _result(meta={"answer_quality": "partial"})) is True

    assert message.status == "done"
    assert message.meta["answer_quality"] == "partial"
    assert _usage_param(db)["failed"] == 0


def test_failed_result_uses_failed_payload_and_drops_run_id():
    db = _DB()
    message = _message(meta={"run_id": str(RUN), "run_type": "research"})
    result = _result(status="failed", answer="", error={"code": "LLM", "message": "boom"})

    assert rr.apply_run_result(db, message, result) is True

    assert message.status == "failed"
    assert message.meta["error"] == {"code": "LLM", "message": "boom"}
    assert "run_id" not in message.meta
    assert _usage_param(db)["failed"] == 1


def test_repeated_apply_is_noop_and_usage_counted_once():
    db = _DB()
    message = _message()

    assert rr.apply_run_result(db, message, _result()) is True
    first = list(db.executed)
    assert rr.apply_run_result(db, message, _result()) is False
    assert db.executed == first


def test_queued_advances_to_running_without_usage():
    db = _DB()
    message = _message(status="queued")

    assert rr.apply_run_result(db, message, _result(status="running")) is True

    assert message.status == "running"
    assert db.executed == []


def test_success_without_result_row_never_completes():
    db = _DB()
    message = _message(status="running")

    assert rr.apply_run_result(db, message, _result(result_ready=False)) is False

    assert message.status == "running"
    assert message.content == ""
    assert db.executed == []


class _Client:
    def __init__(self, result=None, error=None) -> None:
        self.result = result
        self.error = error
        self.calls = 0

    def get_result_by_message(self, *_args, **_kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


def test_reconcile_message_reads_then_writes_in_separate_scopes(monkeypatch):
    message = _message(meta={"run_id": str(RUN), "queued": True})
    databases = [_DB(message), _DB(message)]
    scopes = {"n": 0}

    @contextmanager
    def fake_scope(_tenant_id, _user_id):
        database = databases[scopes["n"]]
        scopes["n"] += 1
        yield database

    monkeypatch.setattr(rr, "tenant_scope", fake_scope)
    client = _Client(result=_result())

    assert rr.reconcile_message(TENANT, USER, MESSAGE, client=client) is True

    assert scopes["n"] == 2
    assert client.calls == 1
    assert message.status == "done"
    assert databases[1].scalars == 1


def test_reconcile_message_skips_when_agent_unavailable(monkeypatch):
    message = _message(meta={"run_id": str(RUN)})
    databases = [_DB(message)]
    scopes = {"n": 0}

    @contextmanager
    def fake_scope(_tenant_id, _user_id):
        database = databases[min(scopes["n"], len(databases) - 1)]
        scopes["n"] += 1
        yield database

    monkeypatch.setattr(rr, "tenant_scope", fake_scope)
    client = _Client(error=AgentServiceError(503, "UNAVAILABLE", "down"))

    assert rr.reconcile_message(TENANT, USER, MESSAGE, client=client) is False

    assert scopes["n"] == 1
    assert message.status == "queued"


class _Mappings:
    def __init__(self, row):
        self.row = row

    def first(self):
        return self.row


class _ExecResult:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return _Mappings(self.row)


def test_reconcile_pending_results_also_recovers_unknown_submissions(monkeypatch):
    calls = []
    monkeypatch.setattr(rr, "pending_reconcile_messages", lambda limit: [])
    monkeypatch.setattr(
        "api_service.application.services.submission_recovery.recover_pending_submissions",
        lambda limit: calls.append(("submission", limit)) or 2,
    )

    monkeypatch.setattr(rr, "reconcile_orphans", lambda *_args, **_kwargs: 0)
    assert rr.reconcile_pending_results(7) == 2
    assert calls == [("submission", 7)]


def test_reconcile_pending_results_reports_result_count(monkeypatch):
    calls = []
    monkeypatch.setattr(rr, "pending_reconcile_messages", lambda limit: [{"tenant_id": TENANT, "user_id": USER, "message_id": MESSAGE}])
    monkeypatch.setattr(rr, "reconcile_message", lambda *args: calls.append(args) or True)
    monkeypatch.setattr(
        "api_service.application.services.submission_recovery.recover_pending_submissions",
        lambda limit: 0,
    )

    monkeypatch.setattr(rr, "reconcile_orphans", lambda *_args, **_kwargs: 0)

    assert rr.reconcile_pending_results(7) == 1
    assert calls == [(TENANT, USER, MESSAGE)]


def test_load_result_joins_run_results_and_never_messages(monkeypatch):
    captured = {}

    class _DB:
        def execute(self, stmt, params=None):
            captured["sql"] = str(stmt)
            captured["params"] = params
            return _ExecResult({"id": RUN})

    @contextmanager
    def fake_scope(_tenant_id, _user_id):
        yield _DB()

    monkeypatch.setattr(run_queue, "tenant_scope", fake_scope)

    row = run_queue.load_result(TENANT, USER, RUN)

    assert row == {"id": RUN}
    sql = captured["sql"].lower()
    assert "left join run_results" in sql
    assert "messages" not in sql


def test_internal_api_marks_result_not_ready(monkeypatch):
    from agent_service.api import internal as internal_api

    monkeypatch.setattr(
        internal_api, "get_settings", lambda: SimpleNamespace(agent_internal_token="t")
    )
    monkeypatch.setattr(
        internal_api.run_queue,
        "load_result_for_message",
        lambda *_a: {
            "id": RUN,
            "tenant_id": TENANT,
            "user_id": USER,
            "conversation_id": CONV,
            "message_id": MESSAGE,
            "request_id": REQUEST,
            "run_type": "chat",
            "run_status": "done",
            "run_turn": 1,
            "run_error_code": None,
            "run_error_message": None,
            "result_status": None,
            "answer": None,
            "usage": None,
            "meta": None,
            "result_turn": None,
            "artifact_id": None,
            "result_error_code": None,
            "result_error_message": None,
        },
    )
    request = SimpleNamespace(
        headers={
            "x-internal-token": "t",
            "x-tenant-id": str(TENANT),
            "x-user-id": str(USER),
        }
    )

    result = internal_api.get_result_for_message(MESSAGE, request)

    assert result.result_ready is False
    assert result.request_id == REQUEST
    assert result.status == "done"
    assert result.answer == ""
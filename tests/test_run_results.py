# -*- coding: utf-8 -*-
"""阶段 3：Agent 只把终态结果写进 ``run_results``。

这些测试钉住三件事：
  1. 结果写入必须幂等（同一 run 重试不产生第二行）；
  2. Worker 不再碰 API 侧的 messages / conversations / usage_daily；
  3. 被 fence 时结果行不能落库。
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager

import pytest

from api_service.api.routes.conversations import _evidence_payload
from agent_service.infrastructure.events import persist
from agent_service.infrastructure.events.persist import RunFenced

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")


class _Result:
    def __init__(self, rowcount: int = 1) -> None:
        self.rowcount = rowcount


class _FakeSession:
    def __init__(self, run_rowcount: int = 1) -> None:
        self.run_rowcount = run_rowcount
        self.executed: list[tuple[str, dict]] = []
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def execute(self, stmt, params=None):
        sql = str(stmt)
        self.executed.append((sql, dict(params or {})))
        if "update chat_runs" in sql:
            return _Result(self.run_rowcount)
        return _Result(1)


def _scope(fake):
    @contextmanager
    def _ctx(_tenant_id, _user_id):
        yield fake

    return _ctx


def _persist(fake, **over):
    kwargs = dict(
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        question="q",
        answer="the answer",
        status="done",
        meta={"run_type": "chat"},
        evidences=[],
        tool_audits=[],
        llm_audits=[],
        usage={},
        elapsed_ms=1200,
        run_id=RUN,
        worker_id="worker-a",
        attempt=1,
    )
    kwargs.update(over)
    return persist.persist_turn(**kwargs)


def _sql(fake) -> list[str]:
    return [sql for sql, _ in fake.executed]


def _result_params(fake) -> dict:
    return [p for sql, p in fake.executed if "insert into run_results" in sql][0]


def test_persist_writes_run_results_only(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    finalized = _persist(fake)

    assert finalized is True
    assert any("insert into run_results" in sql for sql in _sql(fake))
    assert not any("insert into messages" in sql for sql in _sql(fake))
    assert not any("update messages" in sql for sql in _sql(fake))
    assert not any("update conversations" in sql for sql in _sql(fake))
    assert not any("usage_daily" in sql for sql in _sql(fake))


def test_retry_replaces_old_evidence_before_insert(monkeypatch):
    """重试落证据时先删除该 message 的旧证据，避免撞 (message_id, seq) 唯一键。"""
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake, evidences=[{"seq": 1, "tool": "ifind-news"}])

    executed = _sql(fake)
    delete_sqls = [sql for sql in executed if sql.startswith("delete from evidence")]
    delete_params = [p for sql, p in fake.executed if sql.startswith("delete from evidence")]
    assert len(delete_sqls) == 1
    assert delete_params[0]["message_id"] == str(MESSAGE)
    assert delete_params[0]["tenant_id"] == str(TENANT)
    assert len(fake.added) == 1  # 新证据仍被写入
    assert fake.added[0].payload["request_id"] == str(REQUEST)


def test_no_evidence_keeps_existing_rows(monkeypatch):
    """本轮无证据时不删旧证据，避免误清上一轮可用证据。"""
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake, evidences=[])

    assert not any(sql.startswith("delete from evidence") for sql in _sql(fake))


def test_run_results_upsert_is_idempotent(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake)

    sql = [s for s in _sql(fake) if "insert into run_results" in s][0]
    assert "on conflict (run_id) do update" in sql


def test_usage_payload_counts_audits_and_tokens(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(
        fake,
        tool_audits=[{"tool": "a"}, {"tool": "b"}],
        llm_audits=[
            {"prompt_tokens": 10, "completion_tokens": 3},
            {"prompt_tokens": 7, "completion_tokens": 5},
        ],
        elapsed_ms=1234,
    )

    usage = json.loads(_result_params(fake)["usage"])
    assert usage["tool_calls"] == 2
    assert usage["llm_calls"] == 2
    assert usage["prompt_tokens"] == 17
    assert usage["completion_tokens"] == 8
    assert usage["total_tokens"] == 25
    assert usage["elapsed_ms"] == 1234


def test_fenced_worker_does_not_write_run_results(monkeypatch):
    fake = _FakeSession(run_rowcount=0)
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    with pytest.raises(RunFenced):
        _persist(fake)

    assert not any("insert into run_results" in sql for sql in _sql(fake))


def test_partial_answer_is_preserved_in_run_results(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake, status="done", answer="partial answer", meta={"answer_quality": "partial"})

    params = _result_params(fake)
    assert params["status"] == "done"
    assert json.loads(params["meta"])["answer_quality"] == "partial"
    assert params["answer"] == "partial answer"


def test_claim_metadata_serializes_with_run_evidence(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))
    claim = dict(claim_id="C001", text="Revenue rose", evidence_ids=["E1-1"],
                 verification_status="linked", issues=[])
    check = dict(claim_id="C001", status="sourced", matched_evidence_ids=["E1-1"], issues=[])
    _persist(fake, meta={"verify": {"claims": [claim], "claim_checks": [check]}},
             evidences=[{"id": "E1-1", "seq": 1, "tool": "aktools"}])
    params = _result_params(fake)
    assert json.loads(params["meta"])["verify"] == {"claims": [claim], "claim_checks": [check]}
    assert _evidence_payload(fake.added[0], turn=1)["citation_id"] == claim["evidence_ids"][0]

def test_math_only_metadata_serializes_without_claims(monkeypatch):
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))
    check = {"evidence_id": "E1-2", "status": "mismatch", "receipt_verified": True,
             "actual": "25", "expected": "20", "actual_unit": "%", "expected_unit": "%",
             "issues": [{"code": "calculation_value_mismatch"}]}
    meta = {"verify": {"passed": False, "calculation_checks": [check]}}
    _persist(fake, meta=meta, answer="同比25%[E1-2]。")
    saved = json.loads(_result_params(fake)["meta"])
    assert saved == meta and "claims" not in saved["verify"] and "claim_checks" not in saved["verify"]

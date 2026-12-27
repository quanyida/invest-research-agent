"""REQ-AGENT-007 deterministic acceptance and optional real two-DB replay."""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from agent_service.agents import conversation_summary as summary
from agent_service.agents.chat_context import ChatContextBuilder
from agent_service.clients.history_client import HistoryTurnsResult


def new_scope():
    return {k: uuid.uuid4() for k in ("tenant_id", "user_id", "conversation_id")}


def fixture(group: int, index: int, phase="done"):
    turn = group * 10 + index + 1
    code = 600100 + group
    req, u, a = (str(uuid.uuid4()) for _ in range(3))
    dt = datetime(2025, 10, 1, tzinfo=timezone.utc) + timedelta(minutes=turn)
    return [
        {"message_id": u, "request_id": req, "role": "user", "status": "done",
         "content": f"{code} 2025Q3 验收决策 D{group} 原始标签 Q{turn}", "created_at": dt,
         "meta": {}},
        {"message_id": a, "request_id": req, "role": "assistant", "status": phase,
         "content": f"{code} 2025Q3 验收事实 F{group} 净利润 {51+group} 亿元，原始定位 RAW-{turn}。",
         "created_at": dt + timedelta(seconds=1), "meta": {"turn": turn}, "user_message_id": u},
    ]


def test_pairing_rejects_interrupted_and_missing_rows_and_handles_regeneration():
    first = fixture(0, 0, "failed")
    second = fixture(0, 1)
    third = fixture(0, 2)
    second[1]["request_id"] = str(uuid.uuid4())
    assert [t["turn"] for t in summary.complete_turns(first+second+third[1:])] == [2]
    complete = summary.complete_turns([row for index in range(20) for row in fixture(index//10, index%10)])
    parts = summary.partition(complete)
    assert [(p.turns[0]["turn"], p.turns[-1]["turn"]) for p in parts] == [(1,10), (11,20)]
    assert not set(parts[0].ids) & set(parts[1].ids)


def test_exact_tickers_report_period_and_time_ranges():
    terms = set(summary.search_terms("贵州茅台 600519.SH 2025年第三季度，2024 年报"))
    assert summary.relevance("600519 2025Q3", terms) > 0
    assert summary.relevance("贵州茅台 2024–2025", terms) > 0
    assert summary.relevance("600519 2024Q3", terms) == 0
    assert summary.relevance("600510 2025Q3", terms) == 0
    assert summary.relevance("新能源汽车出口趋势", terms) == 0


def test_bad_source_role_and_invented_id_rejected(monkeypatch):
    import httpx

    rows = summary.complete_turns(fixture(0,0))
    u, a = rows[0]["user_message_id"], rows[0]["message_id"]
    base = SimpleNamespace(llm_context_size=20000,llm_base_url="http://stub",
                           llm_api_key="stub",llm_model="stub")

    def respond(source, kind):
        result = {"items": [{"category":"facts", "kind":kind, "text":"摘要", "source_message_ids":[source]}]}
        monkeypatch.setattr(httpx,"post",lambda *args, **kwargs: httpx.Response(200,
            request=httpx.Request("POST","http://stub"),
            json={"choices":[{"finish_reason":"stop","message":{"content":json.dumps(result)}}]}))

    respond("A001","user_statement")
    with pytest.raises(ValueError, match="provenance"):
        summary.generate(base,"segment",rows,{a,u})
    respond(str(uuid.uuid4()),"assistant_analysis")
    with pytest.raises(ValueError, match="provenance"):
        summary.generate(base,"segment",rows,{a,u})
    respond(a,"assistant_analysis")  # A real UUID cannot bypass the short-ref protocol.
    with pytest.raises(summary.InvalidSummary, match="provenance"):
        summary.generate(base,"segment",rows,{a,u})
    respond("A001","assistant_analysis")
    item = summary.generate(base,"segment",rows,{a,u})["items"][0]
    assert item["text"] == "摘要" and item["source_message_ids"] == [a]


def test_incomplete_history_never_injects_and_l4_stays_separate(monkeypatch):
    rows = [r for i in range(10) for r in fixture(0,i)]
    loader = lambda *args, **kw: HistoryTurnsResult(summary.complete_turns(rows), False, 2, rows)
    cfg = SimpleNamespace(history_turns=3, conversation_summary_enabled=True)
    builder = ChatContextBuilder(cfg, history_loader=loader)
    async def memory(self, run, *args):
        return "LONG_TERM_V3"
    monkeypatch.setattr(ChatContextBuilder, "_memory_context", memory)
    result = asyncio.run(builder.build(SimpleNamespace(**new_scope(),request_id=uuid.uuid4(),question="x")))
    assert [t["turn"] for t in result.recent_turns] == [8,9,10]
    assert not hasattr(result, "summary_hint") and result.memory_context == "LONG_TERM_V3"


@pytest.mark.skipif(os.environ.get("REQ007_TEST_POSTGRES") != "1",
                    reason="requires two disposable PostgreSQL databases with bootstrap applied")
def test_postgres_history_job_and_100_turn_acceptance(monkeypatch):
    """Real migration/RLS, API endpoints, claim/fencing, and fresh Agent model input."""
    import httpx
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from agent_service.agents import summary_service as service
    from agent_service.application.run_completed import dispatch_one
    from agent_service.infrastructure.events.persist import persist_turn, RunFenced
    from agent_service.clients.history_client import HistoryClient
    from agent_service.tools.tool.context import history as history_tools
    from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope
    from api_service.api.routes.internal_history import router
    from api_service.infrastructure.database.session import api_tenant_scope
    from agent_service.core.config import get_settings

    scope = new_scope()
    t,u,c = (scope[k] for k in ("tenant_id","user_id","conversation_id"))
    cfg = get_settings()
    api = FastAPI()
    api.include_router(router)
    http = TestClient(api,base_url="http://local-api")
    client = HistoryClient("http://local-api",cfg.agent_internal_token,client=http)
    model_calls = []
    batch = []
    fail_next = [False]
    bad_group = [None]

    class HistorySpy:
        def fetch_rows(self, **kw):
            return client.fetch_rows(**kw,page_size=17)

        def search_messages(self, **kw):
            return client.search_messages(**kw)
    monkeypatch.setattr(service,"_client_for",lambda *args: HistorySpy())
    monkeypatch.setattr(history_tools,"_client_for",lambda *args: HistorySpy())

    def fake_model(url, *, json, **kw):
        if fail_next[0]:
            fail_next[0] = False
            return httpx.Response(503, request=httpx.Request("POST", url))
        data = __import__("json").loads(json["messages"][1]["content"])
        if data["kind"] == "segment":
            records = data["records"]
            assert len(records)==10
            assert records[0]["user_message_id"] == "U001" and records[0]["message_id"] == "A001"
            model_calls.append(("segment",records[0]["turn"]))
            r=records[0]
            group=(r["turn"]-1)//10
            if group == bad_group[0]:
                return httpx.Response(200, request=httpx.Request("POST", url), json={"choices":[
                    {"finish_reason":"stop","message":{"content":'{"items":[{}]}'}}]})
            items=[
                dict(category="decisions",kind="user_statement",text=f"{600100+group} 2025Q3 验收决策 D{group}",
                     source_message_ids=[r["user_message_id"]]),
                dict(category="facts",kind="assistant_analysis",text=f"{600100+group} 2025Q3 验收事实 F{group} 净利润 {51+group} 亿元",
                     source_message_ids=[r["message_id"]]),
            ]
        else:
            pytest.fail("only L1 model jobs are allowed")
        return httpx.Response(200,request=httpx.Request("POST",url),json={"choices":[
            {"finish_reason":"stop","message":{"content":encode({"items":items})}}]})

    encode = summary.encode
    monkeypatch.setattr(httpx,"post",fake_model)

    def add(rows):
        with api_tenant_scope(t,u) as db:
            for r in rows:
                meta = {**r["meta"]}
                if r.get("user_message_id"):
                    meta["user_message_id"] = r["user_message_id"]
                db.execute(text("""insert into messages(id,tenant_id,user_id,conversation_id,request_id,
                    role,status,content,created_at,meta)
                    values (:message_id,:tenant_id,:user_id,:conversation_id,:request_id,
                    :role,:status,:content,:created_at,cast(:meta as jsonb))"""), {**scope,**r,"meta":json.dumps(meta)})

    def terminal(row,status="done"):
        # A regenerated answer is a new Run/request; duplicate persistence is fenced.
        params = {**scope,"run_id":uuid.uuid5(c,row["request_id"] + status),"request_id":row["request_id"],
                  "mid":row["message_id"],"turn":row["meta"]["turn"]}
        with agent_tenant_scope(t,u) as db:
            db.execute(text("""insert into chat_runs (id,tenant_id,user_id,conversation_id,message_id,
                request_id,status,turn,worker_id,attempt)
                values (:run_id,:tenant_id,:user_id,:conversation_id,:mid,
                :request_id,'running',:turn,'fixture',1) on conflict (id) do nothing"""), params)
        try:
            persist_turn(**scope, run_id=params["run_id"], message_id=row["message_id"],
                         request_id=row["request_id"], question="", answer=row["content"], status=status,
                         meta={"answer_source": "unsupported"}, evidences=[], tool_audits=[], llm_audits=[], usage={},
                         worker_id="fixture", attempt=1)
        except RunFenced:
            return False
        return True

    def dispatch():
        return asyncio.run(dispatch_one(cfg))

    def due():
        with agent_session_scope() as db:
            db.execute(text("update conversation_summary_jobs set available_at=now() where conversation_id=:c"),{"c":c})

    with api_tenant_scope(t,u) as db:
        for sql in (
            "insert into tenants(id,name) values (:tenant_id,'fixture')",
            "insert into users(id,tenant_id,email,password_hash) values (:user_id,:tenant_id,:email,'fixture')",
            "insert into conversations(id,tenant_id,user_id) values (:conversation_id,:tenant_id,:user_id)",
        ):
            db.execute(text(sql),{**scope,"email":f"{u}@fixture.invalid"})
    # Worker does not enqueue failed, or successful runs below the first boundary.
    first9 = [row for i in range(9) for row in fixture(0,i)]
    add(first9)
    terminal(first9[-1])
    assert dispatch()
    assert service.claim() is None
    current = fixture(0,9)
    terminal({**current[-1], "request_id": str(uuid.uuid4())},"failed")
    assert service.claim() is None
    # The dispatcher retries while API projection is missing; no summary job or LLM.
    terminal(current[-1])
    assert dispatch()
    assert service.claim() is None and model_calls == []
    add(current)
    batch.extend(first9+current)
    with agent_session_scope() as db:
        db.execute(text("update outbox_events set available_at=now() where conversation_id=:c"), {"c":c})
    assert dispatch()
    due()
    with ThreadPoolExecutor(max_workers=5) as pool:
        claims = [job for job in pool.map(lambda _:service.claim(),range(5)) if job]
    assert len(claims)==1 and claims[0]["attempts"]==0
    assert str(claims[0]["target_request_id"]) == current[-1]["request_id"]
    assert service.refresh(cfg,claims[0]) == "done"
    service.finish(claims[0],"done")
    assert model_calls == [("segment",1)]
    # Repeated event does not generate duplicate models or summary rows.
    assert not terminal(current[-1])
    assert not dispatch()
    assert not service.work_one(cfg)
    assert len(model_calls)==1
    for group in range(1,10):
        rows=[r for i in range(10) for r in fixture(group,i)]
        add(rows)
        batch.extend(rows)
        terminal(rows[-1])
        assert dispatch()
        due()
        if group == 1:
            fail_next[0] = True
            assert service.work_one(cfg)
            assert model_calls[-1] == ("segment", 1)
            due()
        assert service.work_one(cfg)
    assert model_calls == [("segment",1+10*i) for i in range(10)]
    export = client.fetch_rows(**scope,page_size=17)
    assert export.complete and export.pages==12 and len(export.rows)==200
    turns=summary.complete_turns(export.rows)
    assert len(turns)==100
    for owner in (dict(scope,user_id=uuid.uuid4()),dict(scope,tenant_id=uuid.uuid4())):
        with agent_tenant_scope(owner["tenant_id"],owner["user_id"]) as db:
            assert db.execute(text("select count(*) from conversation_summary_segments")).scalar()==0
        assert client.fetch_messages_by_ids(**owner,ids=[batch[0]["message_id"]])==[]
    assert client.fetch_messages_by_ids(t,u,uuid.uuid4(),[batch[0]["message_id"]])==[]
    with agent_tenant_scope(t,u) as db:
        assert db.execute(text("select count(*) from conversation_summary_segments")).scalar()==10
        assert db.execute(text("select to_regclass('conversation_summary_overviews')")).scalar() is None
        assert db.execute(text("select to_regclass('conversation_summary_overviews_legacy')")).scalar() is not None

    def load_real(*args, **kwargs):
        return HistoryTurnsResult(turns, True, export.pages, export.rows)

    run = SimpleNamespace(**scope, request_id=uuid.uuid4(), question="新问题")
    ctx = asyncio.run(ChatContextBuilder(cfg, history_loader=load_real).build(
        run,with_profile=False,with_memory=False))
    assert [r["turn"] for r in ctx.recent_turns] == [98,99,100]
    assert not hasattr(ctx,"summary_hint")

    for group in range(10):
        response=history_tools.search_segments(cfg,run,query=f"{600100+group} 2025Q3 验收事实和验收决策")
        hit,=response["items"]
        assert hit["segment_index"]==group+1
        assert any(f"F{group} 净利润 {51+group} 亿元" in i["text"] for i in hit["items"])
        assert any(f"D{group}" in i["text"] for i in hit["items"])
    assert history_tools.search_segments(cfg,run,query="999999 2023Q1 医药出口")["status"]=="not_found"
    raw=history_tools.search_originals(cfg,run,message_ids=[batch[0]["message_id"]])
    assert raw["items"][0]["id"]==batch[0]["message_id"]
    mutated=[r for r in export.rows if r["message_id"]!=batch[1]["message_id"]]
    with monkeypatch.context() as patch:
        patch.setattr(history_tools,"_client_for",lambda *args: SimpleNamespace(
            fetch_rows=lambda **kwargs:SimpleNamespace(rows=mutated,complete=True)))
        assert history_tools.search_segments(cfg,run,query="600100 2025Q3 验收事实")["status"]=="not_found"
    terminal({**batch[-1], "request_id": str(uuid.uuid4())})
    due()
    before = len(model_calls)
    assert dispatch()
    assert not service.work_one(cfg)
    assert len(model_calls) == before  # Same message id but API still has the previous attempt.
    with agent_session_scope() as db:
        db.execute(text("delete from conversation_summary_jobs where conversation_id=:c"), {"c":c})
    # A bad payload at boundary 110 must not replay at 120 or block it.
    bad_group[0] = 10
    for group in (10, 11):
        rows = [r for idx in range(10) for r in fixture(group, idx)]
        add(rows)
        terminal(rows[-1])
        assert dispatch()
        due()
        assert service.work_one(cfg)
    assert model_calls.count(("segment", 101)) == 2
    assert model_calls.count(("segment", 111)) == 1
    with agent_tenant_scope(t,u) as db:
        assert db.execute(text("select count(*) from conversation_summary_invalid")).scalar() == 1
        assert db.execute(text("select count(*) from conversation_summary_segments")).scalar() == 11
    with agent_tenant_scope(t,uuid.uuid4()) as db:
        assert db.execute(text("select count(*) from conversation_summary_invalid")).scalar() == 0
@pytest.mark.parametrize(("query", "indexed", "hit"), [
    ("CATL", "宁德时代 300750.SZ 暂缓开仓", True),
    ("BYD", "比亚迪 002594 交付量", True),
    ("00700.HK 2025Q2", "0700.HK 2025Q2 海外游戏收入", True),
    ("00701.HK 2025Q2", "0700.HK 2025Q2 海外游戏收入", False),
    ("00700.HK 2024Q2", "0700.HK 2025Q2 海外游戏收入", False),
    ("300750.SH 2025Q3", "300750.SZ 2025Q3", False),
])
def test_security_aliases_remain_exact(query, indexed, hit):
    assert bool(summary.relevance(query, set(summary.search_terms(indexed)))) is hit


def test_numeric_summary_evidence_respects_identity_and_period():
    item = "600100 2025Q3 资本开支 82 亿元，归母净利未确认"
    assert not summary._exact_evidence("600100 2025Q3 归母净利是多少亿元？",item)
    item = "600100 2025Q3 归母净利 151.8 亿元"
    assert summary._exact_evidence("600100 2025Q3 归母净利是多少亿元？",item)
    assert not summary._exact_evidence("600100 2025Q2 归母净利是多少亿元？",item)
    assert not summary._exact_evidence("600101 2025Q3 归母净利是多少亿元？",item)

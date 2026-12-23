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
    from agent_service.agents import summary_service as service
    rows = [r for i in range(10) for r in fixture(0,i)]
    loader = lambda *args, **kw: HistoryTurnsResult(summary.complete_turns(rows), False, 2, rows)
    cfg = SimpleNamespace(history_turns=3, conversation_summary_enabled=True)
    builder = ChatContextBuilder(cfg, history_loader=loader)
    monkeypatch.setattr(service,"load_hint",lambda *args: pytest.fail("incomplete"))
    async def memory(self, run, *args):
        return "LONG_TERM_V3"
    monkeypatch.setattr(ChatContextBuilder, "_memory_context", memory)
    result = asyncio.run(builder.build(SimpleNamespace(**new_scope(),request_id=uuid.uuid4(),question="x")))
    assert [t["turn"] for t in result.recent_turns] == [8,9,10]
    assert result.summary_hint == "" and result.memory_context == "LONG_TERM_V3"


def test_only_same_source_l4_duplicates_are_removed():
    req, other, mid = [str(uuid.uuid4()) for _ in range(3)]
    overview = {"summary_json": {"items": [
        {"kind":"user_statement","category":"preferences","text":"只看已披露财报。","source_message_ids":[mid]},
    ]}}
    hint = summary.context_hint(overview, [], [], set(), requests={mid:req})
    memory = (f"[USER_PROFILE]\n- 只看已披露财报 (source_request={req})\n\n"
              f"[RELEVANT_MEMORIES]\n- [preference|general|0.9|user] 只看已披露财报 (source_request={other})\n"
              f"- [preference|general|0.9|user] 先比较现金流 (source_request={req})\n\n"
              "[KNOWLEDGE_INDEX]\n- 行业研究")
    merged = summary.dedupe_long_term(memory,hint)
    assert "[USER_PROFILE]" not in merged
    assert other in merged and "先比较现金流" in merged and "[KNOWLEDGE_INDEX]" in merged


def test_native_70_percent_compaction_still_uses_real_agentscope():
    from agentscope.agent import Agent
    from agentscope.message import UserMsg, AssistantMsg
    from agent_service.agents.agentscope_runtime import AgentScopeRunner

    class Stub:
        model = "stub-pinned"
        stream = False
        context_size = 1000
        formatter = SimpleNamespace(supported_input_media_types=set())

        def __init__(self):
            self.count = 699
            self.calls = 0

        async def count_tokens(self, messages, tools=None):
            return self.count

        async def generate_structured_output(self, messages, structured_model):
            self.calls += 1
            assert "historical" in str(messages)
            return SimpleNamespace(finished_reason=None, usage=None,
                content={k: "NATIVE_COMPACTION" for k in structured_model["properties"]})

    async def replay():
        model = Stub()
        cfg = AgentScopeRunner()._context_config()
        assert cfg.trigger_ratio == .7
        agent = Agent(name="compaction_probe", model=model, system_prompt="test", context_config=cfg)
        await agent.observe([UserMsg("user", "historical"), AssistantMsg("assistant", "answer")])
        await agent.compress_context()
        assert model.calls == 0 and not agent.state.summary
        model.count = 710
        await agent.compress_context()
        assert model.calls == 1 and "NATIVE_COMPACTION" in str(agent.state.summary)
    asyncio.run(replay())


@pytest.mark.skipif(os.environ.get("REQ007_TEST_POSTGRES") != "1",
                    reason="requires two disposable PostgreSQL databases with bootstrap applied")
def test_postgres_history_job_and_100_turn_acceptance(monkeypatch):
    """Real migration/RLS, API endpoints, claim/fencing, and fresh Agent model input."""
    import httpx
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from agent_service.agents import summary_service as service
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.clients.history_client import HistoryClient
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
    api_calls = []
    model_calls = []
    batch = []
    fail_next = [False]
    bad_group = [None]

    class HistorySpy:
        def fetch_rows(self, **kw):
            return client.fetch_rows(**kw,page_size=17)

        def fetch_messages_by_ids(self, **kw):
            api_calls.extend(kw["ids"])
            return client.fetch_messages_by_ids(**kw)
    monkeypatch.setattr(service,"_client_for",lambda *args: HistorySpy())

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
            pytest.fail("L2 must compact accepted L1 items without regenerating them")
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
        with agent_tenant_scope(t,u) as db:
            params = {**scope,"run_id":uuid.uuid5(c,row["request_id"]),"request_id":row["request_id"],
                      "mid":row["message_id"],"status":status,"answer":row["content"],"turn":row["meta"]["turn"]}
            db.execute(text("""insert into chat_runs (id,tenant_id,user_id,conversation_id,message_id,
                request_id,status,turn) values (:run_id,:tenant_id,:user_id,:conversation_id,:mid,
                :request_id,:status,:turn) on conflict (id) do update set status=excluded.status"""),params)
            db.execute(text("""insert into run_results(run_id,tenant_id,user_id,conversation_id,message_id,
                status,answer,turn) values(:run_id,:tenant_id,:user_id,:conversation_id,:mid,:status,:answer,:turn)
                on conflict (run_id) do update set status=excluded.status,answer=excluded.answer"""),params)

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
    current = fixture(0,9)
    terminal(current[-1],"failed")
    assert service.claim() is None
    # Result is durable before API projects the assistant: worker retries; no model called.
    terminal(current[-1])
    due()
    assert service.work_one(cfg)
    assert model_calls == []
    add(current)
    batch.extend(first9+current)
    due()
    with ThreadPoolExecutor(max_workers=5) as pool:
        claims = [job for job in pool.map(lambda _:service.claim(),range(5)) if job]
    assert len(claims)==1 and claims[0]["attempts"]==1
    assert str(claims[0]["target_request_id"]) == current[-1]["request_id"]
    assert service.refresh(cfg,claims[0]) == "done"
    service.finish(claims[0],"done")
    assert model_calls == [("segment",1)]
    # Repeated event does not generate duplicate models or summary rows.
    terminal(current[-1])
    due()
    assert service.work_one(cfg)
    assert len(model_calls)==1
    for group in range(1,10):
        rows=[r for i in range(10) for r in fixture(group,i)]
        add(rows)
        batch.extend(rows)
        terminal(rows[-1])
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
        assert db.execute(text("select max(version) from conversation_summary_overviews")).scalar()==10

    def load_real(*args, **kwargs):
        return HistoryTurnsResult(turns, True, export.pages, export.rows)

    async def build(q):
        from agentscope.agent import Agent
        from agentscope.message import UserMsg, TextBlock, Msg
        from agentscope.model import ChatResponse

        run = SimpleNamespace(**scope,request_id=uuid.uuid4(),question=q)
        chat = await ChatContextBuilder(cfg, history_loader=load_real).build(run,with_profile=False,with_memory=False)
        assert [r["turn"] for r in chat.recent_turns]==[98,99,100]

        class ReadInput:
            model="fixture-agent"
            context_size=100000
            stream=False
            formatter=SimpleNamespace(supported_input_media_types=set())
            async def count_tokens(self, messages, tools=None):
                return 1
            async def __call__(self, messages, **kw):
                raw=str(messages)
                assert q in raw
                assert "【会话总览】" in raw
                assert "Q98" in raw and "Q97" not in raw
                code=q.split()[0]
                group=int(code)-600100
                fact=f"F{group} 净利润 {51+group} 亿元"
                decision=f"D{group}"
                assert fact in raw and decision in raw
                return ChatResponse(content=[TextBlock(text=fact)],is_last=True)

        agent=Agent(name="summary-fixture",system_prompt="test",model=ReadInput(),
                    context_config=AgentScopeRunner()._context_config())
        await AgentScopeRunner._observe_history(agent, chat.scope_messages(), chat.summary_hint)
        ans=[x.get_text_content() async for x in agent.reply_stream(UserMsg("user",q),yield_final_msg=True)
             if isinstance(x,Msg)]
        return chat, ans

    sizes=[]
    for group in range(10):
        chat, ans=asyncio.run(build(f"{600100+group} 2025Q3 验收事实和验收决策"))
        assert any(f"F{group} 净利润 {51+group} 亿元" in a for a in ans)
        assert chat.summary_hint.count("【相关分段")==1
        sizes.append(len(chat.summary_hint.encode()))
        assert sizes[-1]<summary.HINT_BUDGET
    run=SimpleNamespace(**scope)
    hint=service.load_hint(cfg,run,export.rows,turns[-3:],"600100 2025Q3 的原文")
    assert "【原始对话摘录】" in hint and "RAW-" in hint and api_calls
    off=service.load_hint(cfg,run,export.rows,turns[-3:],"999999 2023Q1 医药出口")
    assert "【相关分段" not in off and "【原始对话摘录】" not in off
    mutated=[r for r in export.rows if r["message_id"]!=batch[1]["message_id"]]
    stale=service.load_hint(cfg,run,mutated,turns[-3:],"600100 2025Q3 验收事实")
    assert "F0" not in stale and "【会话总览】" not in stale
    terminal({**batch[-1], "request_id": str(uuid.uuid4())})
    due()
    before = len(model_calls)
    assert service.work_one(cfg)
    assert len(model_calls) == before  # Same message id but API still has the previous attempt.
    with agent_session_scope() as db:
        db.execute(text("delete from conversation_summary_jobs where conversation_id=:c"), {"c":c})
    # A bad payload at boundary 110 must not replay at 120 or block it.
    bad_group[0] = 10
    for group in (10, 11):
        rows = [r for idx in range(10) for r in fixture(group, idx)]
        add(rows)
        terminal(rows[-1])
        due()
        assert service.work_one(cfg)
    assert model_calls.count(("segment", 101)) == 2
    assert model_calls.count(("segment", 111)) == 1
    with agent_tenant_scope(t,u) as db:
        assert db.execute(text("select count(*) from conversation_summary_invalid")).scalar() == 1
        assert db.execute(text("select max(version) from conversation_summary_overviews")).scalar() == 10
    with agent_tenant_scope(t,uuid.uuid4()) as db:
        assert db.execute(text("select count(*) from conversation_summary_invalid")).scalar() == 0
    print("REQ007 100 turns: fact hits 10/10; decisions 10/10; scripted answers 10/10; unrelated segments 0/10")
    print(f"REQ007 source bytes={sum(len(r['content'].encode()) for r in export.rows)}; "
          f"hint bytes mean={sum(sizes)//len(sizes)}, max={max(sizes)}")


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


def test_quote_target_and_numeric_fallback_are_evidence_bound():
    parts = summary.partition(summary.complete_turns(
        [row for i in range(10) for row in fixture(0, i)]))
    quote = parts[0].turns[4]
    quote["question"] = "原话是：宁可少一张表，也别补一个没出处的数。"
    item = {"text": "600100 2025Q3 资本开支 82 亿元，归母净利未确认",
            "source_message_ids": [quote["user_message_id"]],
            "kind": "user_statement", "category": "facts"}
    selected = [{"segment_index": 1, "summary_json": {"items": [item]}}]
    assert summary.needs_raw("600100 2025Q3 归母净利是多少亿元？", selected)
    item["text"] = "600100 2025Q3 归母净利 151.8 亿元"
    assert not summary.needs_raw("600100 2025Q3 归母净利是多少亿元？", selected)
    assert summary.needs_raw("600100 2025Q2 归母净利是多少亿元？", selected)
    assert summary.needs_raw("600101 2025Q3 归母净利是多少亿元？", selected)
    query = "600100 研究里，我那句关于没出处的数的原话是什么？请逐字"
    assert summary.needs_raw(query, selected)
    assert summary.raw_ids(query, selected, parts)[0] == quote["user_message_id"]


def test_overview_rebuild_preserves_verified_reversal_and_pending():
    def row(index, txt, category):
        return {"segment_index": index, "summary_json": {"items": [
            {"kind": "user_statement", "text": txt, "category": category,
             "source_message_ids": [str(uuid.uuid4())]}]}}
    old = row(1, "宁德时代暂时偏乐观", "decisions")
    reversal = row(2, "宁德时代撤回增持，暂缓开仓：资本开支增加但现金转化没跟上", "decisions")
    pending = row(3, "腾讯营销效率拆分表仍待查", "unresolved")
    next_rows = [row(i, f"第 {i} 段更新估值说明", "progress") for i in range(4, 20)]
    for count in range(len(next_rows)+1):
        view = summary.overview_from_segments([old, reversal, pending] + next_rows[:count])
        assert old["summary_json"]["items"][0] not in view["items"]
        assert reversal["summary_json"]["items"][0] in view["items"]
        assert pending["summary_json"]["items"][0] in view["items"]

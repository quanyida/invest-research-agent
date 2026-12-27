"""Native compaction wire, restart recovery, and real PostgreSQL fencing."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
import uuid

from agentscope.credential import OpenAICredential
from agentscope.message import TextBlock
from agentscope.model import ChatResponse, OpenAIChatModel
import pytest
from sqlalchemy import text

from agent_service.agents import handoff
from agent_service.agents.canonical_turns import complete_turns
from agent_service.agents.chat_context import ChatContextBuilder
from agent_service.application import run_completed
from agent_service.clients.history_client import HistoryTurnsResult
from agent_service.core.config import get_settings
from agent_service.infrastructure.database import handoff_store
from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope
from agent_service.infrastructure.events import outbox
from tests.test_canonical_turns import export_turns
from tests.test_run_completed_outbox import clean_outbox, event_row, expire, pg, seed, shared_policy


class FixtureModel(handoff.MarkdownModel):
    seen = None

    async def _call_api(self, model_name, messages, tools=None, tool_choice=None, **kwargs):
        assert tools is None and tool_choice is None
        self.seen = messages
        return ChatResponse(content=[TextBlock(text="## 接续\n核对 600519.SH 的 2025 年报。")],
                            is_last=True)


def fixture_model():
    return FixtureModel(credential=OpenAICredential(api_key="fixture", base_url="http://fixture.invalid"),
                        model="fixture", context_size=4096, stream=False,
                        parameters=OpenAIChatModel.Parameters(max_tokens=640))


@pytest.mark.asyncio
async def test_agent_scope_threshold_markdown_and_native_whole_turn_range(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    cfg = replace(get_settings(), history_turns=2, context_compression_threshold=0.5)
    rows = export_turns(8)
    model = fixture_model()
    assert await handoff.compact_with_model(model, cfg, "", complete_turns(rows)) is None
    assert model.seen is None

    for row in rows:
        row["content"] += (" earnings statement " * 160)
    turns = complete_turns(rows)
    found = await handoff.compact_with_model(model, cfg, "旧结论是暂定的。", turns)
    assert found.covered_count and found.covered_count <= 6
    assert found.summary_text.startswith("## 接续")
    assert found.token_count > 0
    assert handoff.HEADER in model.seen[1].get_text_content()
    assert "旧结论是暂定的" in model.seen[1].get_text_content()
    assert "上下文检查点压缩" in model.seen[-1].get_text_content()
    assert "报告期" in model.seen[-1].get_text_content()
    selected = [m.metadata["handoff_source"] for m in model.seen if m.metadata
                and "handoff_source" in m.metadata]
    assert selected == [r["message_id"] for r in rows[:2 * found.covered_count]]


@pytest.mark.asyncio
async def test_openai_compatible_http_gets_markdown_prompt_without_schema():
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    requests = []
    class ModelServer(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, request))
            data = json.dumps({
                "id": "handoff-fixture", "object": "chat.completion", "created": 0,
                "model": "fixture", "choices": [{"index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "## 进度\n保留 600519.SH"}}],
                "usage": {"prompt_tokens": 2000, "completion_tokens": 12, "total_tokens": 2012}
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), ModelServer) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            cfg = replace(get_settings(), context_compression_threshold=0.5,
                          history_turns=2, llm_context_size=4096, llm_model_context_limit=0,
                          llm_max_tokens=640, llm_model="fixture", llm_api_key="fixture",
                          llm_enable_thinking=None,
                          llm_base_url=f"http://127.0.0.1:{server.server_port}/v1")
            rows = export_turns(8)
            for row in rows:
                row["content"] += " earnings statement " * 150
            draft = await handoff.compact(cfg, "", complete_turns(rows))
        finally:
            server.shutdown()
            worker.join(timeout=3)
    assert draft and "600519.SH" in draft.summary_text
    assert len(requests) == 1
    path, request = requests[0]
    assert path == "/v1/chat/completions"
    assert not request.get("tools") and not request.get("response_format")
    assert "上下文检查点压缩" in str(request["messages"][-1]["content"])


@pytest.mark.asyncio
async def test_native_overflow_retry_cannot_drop_covered_inputs():
    from agentscope.message import UserMsg
    model = fixture_model()
    first = UserMsg("user", "first", metadata={"handoff_source": "a"})
    second = UserMsg("user", "second", metadata={"handoff_source": "b"})
    model.planned = (first.id, second.id)
    with pytest.raises(handoff.CoverageError):
        await model.generate_structured_output([second], {})
    assert model.seen is None


@pytest.mark.asyncio
async def test_runtime_restores_committed_handoff_and_recent_without_memory_mix(monkeypatch):
    rows = export_turns(6)
    turns = complete_turns(rows)
    cfg = SimpleNamespace(history_turns=2, context_handoff_enabled=True, memory_service_url="")
    run = SimpleNamespace(tenant_id=uuid.uuid4(), user_id=uuid.uuid4(), conversation_id=uuid.uuid4(),
                          request_id=uuid.uuid4(), question="continue")
    load = lambda *a, **kw: HistoryTurnsResult(turns, True, 1, rows)
    row = {"summary_text": "committed only", "covered_through_turn": 3,
           "covered_through_message_id": turns[2]["message_id"],
           "source_digest": handoff_store.prefix_digest(turns[:3])}
    monkeypatch.setattr(handoff_store, "load", lambda scope: row)
    chat = await ChatContextBuilder(cfg, history_loader=load).build(run, with_profile=False)
    assert chat.handoff_summary == "committed only"
    assert [t["turn"] for t in chat.recent_turns] == [5, 6]
    assert "committed only" not in chat.hint_block()
    assert len(chat.scope_messages()) == 4

    from agentscope.agent import Agent
    from agentscope.state import AgentState
    agent = Agent(name="restored", system_prompt="system", model=fixture_model(),
                  state=AgentState(summary=handoff.HEADER + chat.handoff_summary),
                  middlewares=[handoff.DeferredHandoff()])
    await agent.observe(chat.scope_messages())
    await agent.compress_context()
    wire = (await agent._prepare_model_input())["messages"]
    assert len(wire) == 6 and wire[1].role == "user"
    assert wire[1].get_text_content() == handoff.HEADER + "committed only"
    assert [m.get_text_content() for m in wire[2:]] == [
        "question 5", "answer 5", "question 6", "answer 6"]
    row["source_digest"] = "stale"
    assert not (await ChatContextBuilder(cfg, history_loader=load).build(run)).handoff_summary



@pytest.mark.asyncio
async def test_native_token_threshold_not_history_turns_triggers_handoff():
    rows = export_turns(4)
    for row in rows:
        row["content"] += " earnings statement" * 50
    turns = complete_turns(rows)
    cfg = replace(get_settings(), history_turns=2, context_compression_threshold=0.9)
    model = fixture_model()
    try:
        assert await handoff.compact_with_model(model, cfg, "", turns) is None
        assert model.seen is None
        cfg = replace(cfg, context_compression_threshold=0.25)
        draft = await handoff.compact_with_model(model, cfg, "", turns)
        assert draft is not None and 0 < draft.covered_count <= 2
        assert model.seen is not None
    finally:
        await model.client.close()


@pg
@pytest.mark.asyncio
async def test_next_run_uses_committed_handoff_while_consumer_is_pending(
        clean_outbox, shared_policy, monkeypatch):
    shared_policy(memory=False)
    settings = replace(get_settings(), llm_api_key="fixture", history_turns=2)
    rows = export_turns(5)
    warmup = seed(row=rows[5], turn=3)
    scope = handoff_store.scope_of(warmup)
    visible = rows[:6]

    def fetch_rows(**kwargs):
        assert kwargs == scope
        return SimpleNamespace(complete=True, rows=visible)

    async def compact(cfg, prior, turns):
        covered = turns[:-cfg.history_turns]
        assert len(covered) == 1
        return handoff.Draft(f"{prior} turn {covered[0]['turn']}".strip(), 1, 12)

    def load_history(*args, **kwargs):
        snapshot = list(visible)
        return HistoryTurnsResult(complete_turns(snapshot), True, 1, snapshot)

    async def context_for(user_row):
        # New builder per Run; no in-process summary is available to restore.
        run = SimpleNamespace(**scope, request_id=uuid.UUID(user_row["request_id"]),
                              question=user_row["content"])
        return await ChatContextBuilder(settings, history_loader=load_history).build(
            run, with_profile=False, with_memory=False,
        )

    monkeypatch.setattr(run_completed, "_client_for", lambda _: SimpleNamespace(fetch_rows=fetch_rows))
    monkeypatch.setattr(handoff, "compact", compact)
    assert await run_completed.dispatch_one(settings)
    old = handoff_store.load(scope)
    assert (old["version"], old["covered_through_turn"]) == (1, 1)

    run1 = seed(scope=scope, row=rows[7], turn=4)
    event = event_row(run1["run_id"])
    assert event["status"] == "pending"
    visible = rows[:9]  # Run 2's question is visible, but it has no answer yet.
    run2 = await context_for(rows[8])
    assert run2.handoff_summary == "turn 1"
    assert run2.plain_messages() == [
        {"role": "user", "content": "question 3"},
        {"role": "assistant", "content": "answer 3"},
        {"role": "user", "content": "question 4"},
        {"role": "assistant", "content": "answer 4"},
    ]

    prepared, release = asyncio.Event(), asyncio.Event()
    summary_update = run_completed._summary_update

    async def pause_before_commit(cfg, claimed):
        apply = await summary_update(cfg, claimed)
        assert apply is not None
        prepared.set()
        await release.wait()
        return apply

    monkeypatch.setattr(run_completed, "_summary_update", pause_before_commit)
    dispatch = asyncio.create_task(run_completed.dispatch_one(settings))
    try:
        await asyncio.wait_for(prepared.wait(), timeout=5)
        assert not outbox.consumed(event, "summary")
        assert handoff_store.load(scope) == old
        during = await context_for(rows[8])
        assert during.handoff_summary == run2.handoff_summary
        assert during.plain_messages() == run2.plain_messages()
    finally:
        release.set()
        assert await dispatch

    saved = handoff_store.load(scope)
    assert outbox.consumed(event, "summary")
    assert (saved["version"], saved["covered_through_turn"]) == (2, 2)
    assert saved["covered_through_message_id"] == uuid.UUID(rows[3]["message_id"])
    assert saved["source_digest"] == handoff_store.prefix_digest(complete_turns(rows[:4]))
    visible = rows  # Run 2 finished and its raw answer is now visible.
    run3 = await context_for({"request_id": str(uuid.uuid4()), "content": "question 6"})
    assert run3.handoff_summary == "turn 1 turn 2"
    assert run3.plain_messages() == [
        {"role": "user", "content": "question 4"},
        {"role": "assistant", "content": "answer 4"},
        {"role": "user", "content": "question 5"},
        {"role": "assistant", "content": "answer 5"},
    ]
    assert run2.handoff_summary == "turn 1"


@pg
@pytest.mark.asyncio
async def test_out_of_order_recursive_handoff_and_failure_preserve_committed_version(
        clean_outbox, shared_policy, monkeypatch):
    shared_policy(memory=False)
    settings = replace(get_settings(), llm_api_key="fixture", history_turns=2)
    export = export_turns(9)
    first = seed(row=export[9], turn=5)
    scope = handoff_store.scope_of(first)
    second = seed(scope=scope, row=export[11], turn=6)
    newest = event_row(second["run_id"])
    older = event_row(first["run_id"])
    with agent_session_scope() as db:
        db.execute(text("update outbox_events set available_at=now()+interval '1 minute' "
                        "where event_id=:e"), {"e": older["event_id"]})
    visible = export[:12]
    calls = []
    fail = False

    def fetch_rows(**kwargs):
        assert kwargs == scope
        return SimpleNamespace(complete=True, rows=visible)

    async def compact(cfg, prior, turns):
        if len(turns) <= cfg.history_turns:
            return None
        calls.append((prior, [t["turn"] for t in turns]))
        if fail:
            raise TimeoutError()
        return handoff.Draft(f"draft {len(calls)}", len(turns) - cfg.history_turns, 12)

    monkeypatch.setattr(run_completed, "_client_for", lambda _: SimpleNamespace(fetch_rows=fetch_rows))
    monkeypatch.setattr(handoff, "compact", compact)
    assert await run_completed.dispatch_one(settings)
    assert outbox.consumed(newest, "summary")
    saved = handoff_store.load(scope)
    assert (saved["version"], saved["covered_through_turn"]) == (1, 4)
    visible = export[:10]  # The older consumer sees a stale export.
    expire(older, "available_at")
    assert await run_completed.dispatch_one(settings)
    assert handoff_store.load(scope) == saved and len(calls) == 1
    visible = export
    third = seed(scope=scope, row=export[-1], turn=9)
    fail = True
    assert await run_completed.dispatch_one(settings)
    event = event_row(third["run_id"])
    assert event["status"] == "retry" and outbox.consumed(event, "memory")
    assert not outbox.consumed(event, "summary") and handoff_store.load(scope) == saved
    assert calls[-1] == ("draft 1", [5, 6, 7, 8, 9])
    fail = False
    expire(event, "available_at")
    assert await run_completed.dispatch_one(settings)
    updated = handoff_store.load(scope)
    assert (updated["version"], updated["covered_through_turn"]) == (2, 7)
    assert outbox.consumed(event, "summary")
    assert len(visible) == 18  # Raw API input was not mutated.
    run = SimpleNamespace(**scope, request_id=uuid.uuid4(), question="下一步")
    builder = ChatContextBuilder(settings, history_loader=lambda *a, **kw:
        HistoryTurnsResult(complete_turns(visible), True, 1, visible))
    restored = await builder.build(run, with_profile=False, with_memory=False)
    assert restored.handoff_summary == updated["summary_text"]
    assert [t["turn"] for t in restored.recent_turns] == [8, 9]



@pg
@pytest.mark.asyncio
async def test_parallel_cas_and_lost_token_cannot_commit(clean_outbox):
    scope = handoff_store.scope_of(seed())
    seed(scope=scope)
    first, second = outbox.claim(), outbox.claim()
    barrier = asyncio.Event()
    later = scope | {"summary_text": "current", "source_digest": "current", "model": "fixture",
                     "token_count": 12, "covered_through_turn": 8,
                     "covered_through_message_id": second["message_id"]}
    earlier = later | {"covered_through_turn": 5, "summary_text": "old"}

    async def late():
        await barrier.wait()
        with pytest.raises(handoff_store.VersionConflict):
            await asyncio.to_thread(outbox.record_consumption, first, "summary",
                                    lambda db: handoff_store.save(db, earlier, version=0))

    async def advance():
        assert await asyncio.to_thread(outbox.record_consumption, second, "summary",
                                       lambda db: handoff_store.save(db, later, version=0))
        barrier.set()

    await asyncio.gather(late(), advance())
    assert handoff_store.load(scope)["summary_text"] == "current"
    assert not outbox.consumed(first, "summary")
    expire(first, "lease_until")
    takeover = outbox.claim()
    assert takeover["event_id"] == first["event_id"]
    assert not outbox.record_consumption(first, "summary",
                                       lambda db: pytest.fail("stale lease attempted a write"))
    assert handoff_store.load(scope | {"user_id": uuid.uuid4()}) is None


@pg
def test_migrated_tables_and_raw_history_database_boundary():
    from api_service.infrastructure.database.session import api_session_scope
    with agent_session_scope() as db:
        assert db.execute(text("select to_regclass('conversation_handoffs')")).scalar()
        assert not db.execute(text("select to_regclass('conversation_summary_segments')")).scalar()
        assert not db.execute(text("select to_regclass('conversation_summary_jobs')")).scalar()
        assert not db.execute(text("select to_regclass('conversation_summary_invalid')")).scalar()
        assert not db.execute(text("select to_regclass('conversation_summary_overviews_legacy')")).scalar()
        assert not db.execute(text("select to_regclass('messages')")).scalar()
    with api_session_scope() as db:
        assert db.execute(text("select to_regclass('messages')")).scalar()
        assert not db.execute(text("select to_regclass('conversation_handoffs')")).scalar()

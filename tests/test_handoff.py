"""Serving AgentScope 2.0.12 compaction, rollback, and durable fencing."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

from agentscope.agent import Agent, ContextConfig
from agentscope.credential import OpenAICredential
from agentscope.message import AssistantMsg, TextBlock, ToolCallBlock, ToolResultBlock, UserMsg
from agentscope.model import OpenAIChatModel
from agentscope.state import AgentState
import pytest
from sqlalchemy import text

from agent_service.agents import handoff
from agent_service.agents.canonical_turns import complete_turns
from agent_service.agents.chat_context import ChatContextBuilder
from agent_service.agents.history_window import turns_to_messages
from agent_service.clients.history_client import HistoryTurnsResult
from agent_service.core.config import get_settings
from agent_service.infrastructure.database import handoff_store
from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope
from agent_service.infrastructure.events.persist import RunFenced, persist_turn
from tests.test_canonical_turns import export_turns
from tests.test_run_completed_outbox import clean_outbox, pg, seed


class FixtureModel(handoff.HandoffModel):
    seen = None
    failure = None
    calls = 0

    async def _call_api_with_structured_output(self, model_name, messages, structured_model, **kwargs):
        self.calls += 1
        assert structured_model == handoff.SCHEMA
        if self.failure:
            raise self.failure
        self.seen = messages
        old = next((m.get_text_content()[len(handoff.HEADER):] for m in messages
                    if m.get_text_content().startswith(handoff.HEADER)), "")
        source_ids = [(m.metadata or {}).get("api_source_id") for m in messages
                      if m.role == "assistant" and (m.metadata or {}).get("api_source_id")]
        if self.handoff_input is None:
            source_ids.append("temporary run state")
        return SimpleNamespace(content={"markdown": " ".join([old, *source_ids]).strip()},
                               usage=None, finished_reason="completed")


def long_rows(count):
    rows = export_turns(count)
    for row in rows:
        row["content"] += " earnings statement" * 65
    return rows


def setup_agent(run, rows, *, threshold=.5, window=4096, prior=None, covered=0, messages=None, history_gap_turns=0):
    turns = complete_turns(rows)
    cfg = replace(get_settings(), llm_model="fixture")
    mm = handoff.HandoffPersistenceMiddleware(run, cfg, turns, prior, covered,
                                               history_gap_turns=history_gap_turns)
    model = FixtureModel(credential=OpenAICredential(api_key="fixture", base_url="http://fixture.invalid"),
                         model="fixture", context_size=window, stream=False, max_retries=0,
                         parameters=OpenAIChatModel.Parameters(max_tokens=320))
    config = ContextConfig(trigger_ratio=threshold, compression_tool_enabled=False,
                           compression_fallback_to_truncation=False,
                           compression_prompt=handoff.PROMPT, summary_schema=handoff.SCHEMA,
                           summary_template=handoff.HEADER + "{markdown}")
    agent = handoff.ServingAgent(
        name="test", system_prompt="short", model=model, context_config=config,
        state=AgentState(summary=handoff.HEADER + prior["summary_text"] if prior else "",
                         context=turns_to_messages(turns[covered:]) if messages is None else messages),
        middlewares=[mm],
    )
    agent.handoff = mm
    return agent, mm


@pytest.mark.asyncio
async def test_native_threshold_split_and_recursive_output(monkeypatch):
    rows = long_rows(4)
    agent, mm = setup_agent(None, rows, threshold=.9)
    mm._write_values = AsyncMock(return_value={})
    monkeypatch.setattr(handoff_store, 'save_for_run', lambda *a, **kw: None)
    # Same history/summary and different native threshold, not a turn-count gate.
    try:
        await agent.compress_context()
        assert agent.model.seen is None and mm.version == 0
        mm._write_values.assert_not_awaited()
        agent.context_config.trigger_ratio = .5
        await agent.observe(UserMsg("user", "current question"))
        _, native_suffix = await Agent._split_context_for_compression(
            agent, agent.context_config.reserve_ratio * agent.model.context_size, [],
        )
        await agent.compress_context()
        assert {m.id for m in native_suffix} <= {m.id for m in agent.state.context}
        assert 0 < mm.covered < 4
        messages = agent.model.seen
        assert messages[-1].get_text_content().startswith("你正在执行")
        assert not any(m.get_text_content() == "current question" for m in messages)
        assert agent.state.context[-1].get_text_content() == "current question"
    finally:
        await agent.model.client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_at", ["native", "write"])
async def test_failure_restores_context_summary_and_reply_state(monkeypatch, failed_at):
    rows = long_rows(4)
    agent, mm = setup_agent(None, rows)
    before = agent.state.model_copy(deep=True)
    fail = RuntimeError("fixture failed")
    mm._write_values = AsyncMock(return_value={})
    if failed_at == "native":
        agent.model.failure = fail
    else:
        def reject(*args, **kw):
            raise fail
        monkeypatch.setattr(handoff_store, "save_for_run", reject)
    try:
        with pytest.raises(RuntimeError, match="fixture failed"):
            await agent.compress_context()
        assert agent.state == before
        assert mm.version == mm.covered == 0
    finally:
        await agent.model.client.close()


@pytest.mark.asyncio
async def test_real_history_window_gap_compacts_temporarily_without_advancing_cursor(monkeypatch):
    rows = long_rows(5)
    cfg = SimpleNamespace(history_turns=4, context_handoff_enabled=True)
    run = SimpleNamespace(tenant_id=uuid.uuid4(), user_id=uuid.uuid4(),
                          conversation_id=uuid.uuid4(), request_id=uuid.uuid4(), question="next")
    monkeypatch.setattr(handoff_store, "load", lambda _: None)
    builder = ChatContextBuilder(cfg, history_loader=lambda *a, **kw:
        HistoryTurnsResult(complete_turns(rows), True, 1, rows))
    chat = await builder.build(run, with_profile=False, with_memory=False)
    assert [t["turn"] for t in chat.canonical_history] == [1, 2, 3, 4, 5]
    assert [t["turn"] for t in chat.recent_turns] == [2, 3, 4, 5]
    assert chat.history_gap_turns == 1
    agent, mm = setup_agent(run, rows, messages=chat.scope_messages(),
                            history_gap_turns=chat.history_gap_turns)
    mm._write_values = AsyncMock(side_effect=AssertionError("a history gap cannot write"))
    try:
        await agent.compress_context()
        assert mm.version == mm.covered == 0
        assert agent.model.calls == 1
        assert mm.snapshot() == {"history_gap_turns": 1, "handoff_commits": 0,
                                 "transient_compactions": 1}
        assert "temporary run state" in agent.state.summary
        mm._write_values.assert_not_awaited()
        assert not (await builder.build(run, with_profile=False, with_memory=False)).handoff_summary
    finally:
        await agent.model.client.close()


def add_tool_messages(agent, batches=4):
    for i in range(batches):
        agent.state.context.append(AssistantMsg("test", [
            ToolCallBlock(id=f"fixture-{i}", name="financial_data", input="{}"),
            ToolResultBlock(id=f"fixture-{i}", name="financial_data",
                            output=" large tool result" * 135, state="success"),
            TextBlock(text=f"finished tool {i}"),
        ]))


@pytest.mark.asyncio
async def test_transient_summary_can_never_be_promoted_to_durable():
    rows = long_rows(4)
    agent, mm = setup_agent(None, rows, messages=[])
    await agent.observe(UserMsg("user", "unfinished question"))
    add_tool_messages(agent)
    mm._write_values = AsyncMock(side_effect=AssertionError("mixed summary cannot write"))
    try:
        await agent.compress_context()
        mixed_summary = agent.state.summary
        assert mm.transient_count == 1
        # Even if an in-run extension reintroduces a now-eligible canonical
        # prefix, the already mixed summary must remain live-only.
        agent.state.context = turns_to_messages(complete_turns(rows))
        await agent.compress_context()
        assert agent.model.calls == mm.transient_count == 2
        assert any(m.get_text_content() == mixed_summary for m in agent.model.seen)
        assert mm.version == mm.covered == 0
        mm._write_values.assert_not_awaited()
    finally:
        await agent.model.client.close()


@pytest.mark.asyncio
async def test_transient_failure_restores_full_state():
    agent, mm = setup_agent(None, [])
    await agent.observe(UserMsg("user", "unfinished question"))
    add_tool_messages(agent)
    agent.model.failure = RuntimeError("temporary compaction failed")
    before = agent.state.model_copy(deep=True)
    try:
        with pytest.raises(RuntimeError, match="temporary compaction failed"):
            await agent.compress_context()
        assert agent.state == before
        assert mm.transient_count == 0 and mm.durable_count == 0
    finally:
        await agent.model.client.close()


@pytest.mark.asyncio
async def test_native_retry_cannot_summarize_an_incomplete_prefix():
    rows = long_rows(2)
    agent, _ = setup_agent(None, rows)
    model = agent.model
    model.handoff_input = tuple(m.id for m in agent.state.context)
    try:
        with pytest.raises(handoff.CoverageError):
            await model.generate_structured_output(agent.state.context[1:], handoff.SCHEMA)
        assert model.seen is None and not model.handoff_verified
    finally:
        await model.client.close()



@pytest.mark.asyncio
async def test_native_wire_requests_one_markdown_schema(monkeypatch):
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    requests = []
    committed = []

    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            payload = json.dumps({
                "id": "fixture", "object": "chat.completion", "created": 0, "model": "fixture",
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "role": "assistant", "content": None, "tool_calls": [{
                        "id": "call_fixture", "type": "function", "function": {
                            "name": "generate_structured_output",
                            "arguments": json.dumps({"markdown": "## 接续：先核对 600519.SH 年报"}),
                        },
                    }],
                }}],
                "usage": {"prompt_tokens": 1300, "completion_tokens": 15, "total_tokens": 1315},
            }).encode()
            if len(requests) == 2:
                payload = json.dumps({
                    "id": "reply", "object": "chat.completion", "created": 0, "model": "fixture",
                    "choices": [{"index": 0, "finish_reason": "stop", "message": {
                        "role": "assistant", "content": "已继续",
                    }}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 2, "total_tokens": 102},
                }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    agent, mm = setup_agent(None, long_rows(4))
    await agent.model.client.close()
    mm._write_values = AsyncMock(return_value={})
    monkeypatch.setattr(handoff_store, 'save_for_run', lambda *a, **kw: committed.append(len(requests)))
    with ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            agent.model = handoff.HandoffModel(
                credential=OpenAICredential(api_key="fixture",
                    base_url=f"http://127.0.0.1:{server.server_port}/v1"),
                model="fixture", context_size=4096, stream=False, max_retries=0,
                parameters=OpenAIChatModel.Parameters(max_tokens=320),
            )
            async for _ in agent.reply_stream(UserMsg("user", "现在继续")):
                pass
            assert agent.state.summary.endswith("600519.SH 年报")
        finally:
            await agent.model.client.close()
            server.shutdown()
            worker.join(timeout=3)
    assert len(requests) == 2 and committed == [1]
    assert requests[0]["tools"][0]["function"]["parameters"] == handoff.SCHEMA
    assert "API message" in str(requests[0]["messages"])
    assert "600519.SH" in str(requests[1]["messages"])

def activate(args):
    with agent_tenant_scope(args["tenant_id"], args["user_id"]) as db:
        db.execute(text("update chat_runs set lease_until=now()+interval '5 minutes' where id=:run_id"), args)
    return SimpleNamespace(**args)


@pg
@pytest.mark.asyncio
async def test_next_run_sees_only_committed_handoff_then_restores_new_version(monkeypatch, clean_outbox):
    rows = long_rows(7)
    visible = rows[:8]
    run1 = activate(seed(persist=False))
    scope = handoff_store.scope_of(run1)
    # DB permits only one active Run per conversation. An independent request
    # may read the committed snapshot now, but cannot take the serving slot.
    observer = SimpleNamespace(**scope, request_id=uuid.uuid4(), question='next')
    monkeypatch.setattr(handoff, "fetch_history_rows", lambda **kw: SimpleNamespace(complete=True, rows=visible))
    prepared, release = asyncio.Event(), asyncio.Event()
    first, mm = setup_agent(run1, visible)
    actual = mm._write_values

    async def wait_before_write(*args):
        result = await actual(*args)
        prepared.set()
        await release.wait()
        return result

    mm._write_values = wait_before_write
    cfg = SimpleNamespace(history_turns=4, context_handoff_enabled=True)
    builder = ChatContextBuilder(cfg, history_loader=lambda *a, **kw:
        HistoryTurnsResult(complete_turns(visible), True, 1, visible))
    pending = asyncio.create_task(first.compress_context())
    try:
        await asyncio.wait_for(prepared.wait(), 5)
        during = await builder.build(observer, with_profile=False, with_memory=False)
        assert not during.handoff_summary
        assert [t["turn"] for t in during.recent_turns] == [1, 2, 3, 4]
        assert handoff_store.load(scope) is None
    finally:
        release.set()
        await pending
        await first.model.client.close()

    assert persist_turn(**vars(run1))
    run2 = activate(seed(persist=False, scope=scope))
    v1 = handoff_store.load(scope)
    recovered = await builder.build(run2, with_profile=False, with_memory=False)
    assert recovered.handoff_summary == v1["summary_text"]
    assert [t["turn"] for t in recovered.recent_turns] == list(range(mm.covered + 1, 5))
    for message in recovered.scope_messages():
        assert message.metadata["api_source_id"] not in v1["summary_text"]

    visible = rows
    recursive_builder = ChatContextBuilder(replace(get_settings(), history_turns=7),
        history_loader=lambda *a, **kw: HistoryTurnsResult(complete_turns(visible), True, 1, visible))
    second_chat = await recursive_builder.build(run2, with_profile=False, with_memory=False)
    second, second_mm = setup_agent(run2, visible, prior=v1, covered=mm.covered,
                                    messages=second_chat.scope_messages())
    try:
        await second.compress_context()
        v2 = handoff_store.load(scope)
        assert v2["version"] == 2
        assert v2["covered_through_turn"] > v1["covered_through_turn"]
        assert v2["summary_text"].startswith(v1["summary_text"] + " ")
        assert v2["source_digest"] == handoff_store.prefix_digest(complete_turns(visible)[:second_mm.covered])
        restored = await recursive_builder.build(observer, with_profile=False, with_memory=False)
        assert restored.handoff_summary == v2["summary_text"]
        assert [t["turn"] for t in restored.recent_turns] == list(range(second_mm.covered + 1, 8))
        assert len(set(restored.handoff_summary.split())) == second_mm.covered
    finally:
        await second.model.client.close()


@pg
@pytest.mark.asyncio
async def test_all_history_covered_active_tools_compact_only_in_this_run(clean_outbox):
    rows = export_turns(2)
    turns = complete_turns(rows)
    run = activate(seed(persist=False))
    scope = handoff_store.scope_of(run)
    handoff_store.save_for_run(run, dict(
        **scope, summary_text="committed history", model="fixture", token_count=10,
        source_digest=handoff_store.prefix_digest(turns), covered_through_turn=2,
        covered_through_message_id=turns[-1]["message_id"],
    ), version=0)
    prior = handoff_store.load(scope)
    agent, mm = setup_agent(run, rows, prior=prior, covered=2)
    mm._write_values = AsyncMock(side_effect=AssertionError("live summaries cannot write"))
    try:
        await agent.observe(UserMsg("user", "unfinished question"))
        await agent.compress_context()
        assert agent.model.calls == 0
        add_tool_messages(agent)
        await agent.compress_context()
        assert agent.model.calls == mm.transient_count == 1
        assert "temporary run state" in agent.state.summary
        assert any(m.get_content_blocks("tool_result") for m in agent.model.seen)
        assert handoff_store.load(scope) == prior
        assert mm.covered == 2 and mm.version == 1
        mm._write_values.assert_not_awaited()
        assert persist_turn(**vars(run))
        next_run = SimpleNamespace(**scope, request_id=uuid.uuid4(), question="next")
        builder = ChatContextBuilder(SimpleNamespace(history_turns=2, context_handoff_enabled=True),
            history_loader=lambda *a, **kw: HistoryTurnsResult(turns, True, 1, rows))
        next_chat = await builder.build(next_run, with_profile=False, with_memory=False)
        assert next_chat.handoff_summary == "committed history"
        assert not next_chat.scope_messages()
    finally:
        await agent.model.client.close()


@pg
def test_durable_cas_and_expired_or_taken_over_worker_cannot_write(clean_outbox):
    run = activate(seed(persist=False))
    scope = handoff_store.scope_of(run)
    values = dict(**scope, summary_text="current", source_digest="digest", model="fixture",
                  token_count=8, covered_through_message_id=run.message_id, covered_through_turn=3)
    handoff_store.save_for_run(run, values, version=0)
    with pytest.raises(handoff_store.VersionConflict):
        handoff_store.save_for_run(run, dict(values, summary_text="wrong"), version=0)
    with agent_tenant_scope(run.tenant_id, run.user_id) as db:
        db.execute(text("update chat_runs set lease_until=now()-interval '1 second' where id=:id"),
                   {"id": run.run_id})
    with pytest.raises(RunFenced):
        handoff_store.save_for_run(run, values, version=1)
    with agent_tenant_scope(run.tenant_id, run.user_id) as db:
        db.execute(text("update chat_runs set attempt=attempt+1, lease_until=now()+interval '1 minute'"
                        " where id=:id"), {"id": run.run_id})
    with pytest.raises(RunFenced):
        handoff_store.save_for_run(run, values, version=1)
    assert handoff_store.load(scope)["summary_text"] == "current"


@pg
def test_migrated_database_boundary():
    from api_service.infrastructure.database.session import api_session_scope
    with agent_session_scope() as db:
        assert db.execute(text("select to_regclass('conversation_handoffs')")).scalar()
        for table in ("conversation_summary_segments", "conversation_summary_jobs",
                      "conversation_summary_invalid", "conversation_summary_overviews_legacy", "messages"):
            assert not db.execute(text("select to_regclass(:table)"), {"table": table}).scalar()
    with api_session_scope() as db:
        assert db.execute(text("select to_regclass('messages')")).scalar()
        assert not db.execute(text("select to_regclass('conversation_handoffs')")).scalar()

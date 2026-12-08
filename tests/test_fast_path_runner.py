"""快路执行器的事件契约与升级路径。

不连数据库、不打真实模型：``build_run_context`` / ``_stream_chat`` / ``_persist``
全部打桩，只验证三件事——

1. 事件顺序与 ``AgentScopeRunner`` 一致（前端和 SSE 网关不需要改）；
2. 零取数答案是保留而不是被清空；
3. 该升级的时候升级，且升级前发出 ``delta_reset``。
"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from agent_service.agents.evidence_collector import (
    EvidenceCollector,
    ToolRecord,
    args_hash,
)
from agent_service.agents.router import SINGLE_HOP
from agent_service.application.dispatchers import chat_fast_path


class _Budget:
    timeout_seconds = 60.0
    convergence_seconds = 30.0

    def snapshot(self) -> dict[str, Any]:
        return {"max_tools": 3, "max_models": 4, "tools": 0, "models": 0}

    def elapsed_ms(self) -> int:
        return 1


def _run(question: str) -> SimpleNamespace:
    return SimpleNamespace(
        tenant_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        question=question,
        history=[],
        turn=1,
        run_id=uuid.uuid4(),
        worker_id="w1",
        attempt=0,
        run_type="chat",
        timeout_seconds=None,
        convergence_seconds=None,
    )


def _ctx(run: Any) -> SimpleNamespace:
    ctx = SimpleNamespace(
        run=run,
        settings=SimpleNamespace(),
        plan=SimpleNamespace(intent="fast_path", note="", unsupported=False),
        domain="auto",
        entities=[],
        turn=1,
        allowed_tools=["ifind_stock_quote"],
        budget=_Budget(),
        collector=EvidenceCollector(turn=1),
        runtime=None,
        tool_registry=None,
        allowed_skills=[],
        skill_paths=[],
        allowed_permissions=("read",),
        profile=None,
        capabilities_ready=True,
    )
    ctx.ensure_capabilities = lambda: ctx
    return ctx


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        llm_model="fake",
        llm_base_url="http://localhost",
        llm_api_key="k",
        llm_temperature=0.2,
        llm_max_tokens=2048,
        llm_timeout_seconds=10.0,
        answer_stream_mode="verified",
        answer_stream_enabled=True,
        raw_passthrough=True,
        history_turns=2,
        fast_path_answer_max_tokens=2048,
        fast_path_max_tools=5,
    )


def _patch(monkeypatch: pytest.MonkeyPatch, *, question: str, chunks: list) -> SimpleNamespace:
    run = _run(question)
    ctx = _ctx(run)
    monkeypatch.setattr(chat_fast_path, "build_run_context", lambda r, s, **kw: ctx)

    async def fake_recent(self: Any, r: Any) -> list[dict[str, Any]]:
        return []

    async def fake_stream_chat(self: Any, messages: list, *, max_tokens=None):
        for kind, payload in chunks:
            yield kind, payload

    async def fake_persist(self: Any, *args: Any, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(chat_fast_path.ChatFastPathRunner, "_recent_turns", fake_recent)
    monkeypatch.setattr(
        chat_fast_path.ChatFastPathRunner, "_stream_chat", fake_stream_chat
    )
    monkeypatch.setattr(chat_fast_path.ChatFastPathRunner, "_persist", fake_persist)
    return SimpleNamespace(run=run, ctx=ctx)


def _collect(runner: Any, run: Any) -> list[tuple[str, dict[str, Any]]]:
    async def go() -> list[tuple[str, dict[str, Any]]]:
        return [item async for item in runner.stream(run)]

    return asyncio.run(go())


def test_looks_empty_recognises_semantic_empty() -> None:
    """工具 200 + 正文说"查不到"，必须当成空，否则快路会拿它去成文。"""

    assert chat_fast_path._looks_empty({"raw_text": "查询结果为空"}) is True
    assert chat_fast_path._looks_empty({"raw_text": "未查询到相关数据"}) is True
    assert chat_fast_path._looks_empty({"raw_text": ""}) is True
    assert (
        chat_fast_path._looks_empty(
            {"raw_text": "688489 三未信安 收盘价 79.87 元 涨跌幅 1.2%"}
        )
        is False
    )


def test_answer_only_keeps_text_and_emits_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """零取数直答：正文要留下，事件序列要和 research 一致。"""

    scenario = _patch(
        monkeypatch,
        question="市盈率TTM是什么",
        chunks=[
            ("thinking", "先想一下" * 5),
            ("delta", "市盈率是价格与每股收益"),
            ("delta", "的比值，TTM 用的是滚动十二个月。"),
            ("usage", {"prompt_tokens": 210, "completion_tokens": 60}),
        ],
    )
    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)
    names = [name for name, _ in events]

    assert names[0] == "meta"
    assert names[1] == "plan"
    assert "thinking" in names
    assert names.index("thinking") < names.index("delta")
    assert names[-3:] == ["verify", "usage", "done"]

    done = events[-1][1]
    assert done["status"] == "done"
    assert "市盈率" in done["answer"]
    assert "未取到" not in done["answer"]

    verify = dict(events)["verify"]
    assert verify["mode"] == "knowledge"


def test_numeric_claim_rewrites_in_place(monkeypatch: pytest.MonkeyPatch) -> None:
    """直答里冒出带单位数字 → 原地重写，而不是升级去 loop。

    概念题升级不会更可信，只多花二十秒；正确动作是把举例数字改成定性表述。
    """

    scenario = _patch(
        monkeypatch,
        question="ROE是怎么算的",
        chunks=[
            ("delta", "ROE 大概 18%，属于不错的水平。"),
            ("usage", {"prompt_tokens": 200, "completion_tokens": 30}),
        ],
    )
    forwarded: list[str] = []

    async def fake_scope_stream(self: Any, run: Any, **kwargs: Any):
        forwarded.append("agent_loop")
        yield ("done", {"status": "done", "answer": "loop-answer"})

    # 重写之后仍带数字，用来验证"残留即降级"
    async def fake_stream_chat(self: Any, messages: list, *, max_tokens=None):
        is_rewrite = any("编辑" in str(m.get("content")) for m in messages)
        if is_rewrite:
            yield "delta", "ROE 是净利润与净资产的比值，反映股东投入的回报效率。"
        else:
            yield "delta", "ROE 大概 18%，属于不错的水平。"
        yield "usage", {"prompt_tokens": 200, "completion_tokens": 30}

    monkeypatch.setattr(
        chat_fast_path.ChatFastPathRunner, "_stream_chat", fake_stream_chat
    )
    monkeypatch.setattr(
        "agent_service.agents.agentscope_runtime.AgentScopeRunner.stream",
        fake_scope_stream,
    )

    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)
    names = [name for name, _ in events]

    assert "delta_reset" in names
    assert forwarded == []
    assert events[-1][0] == "done"
    assert "18%" not in events[-1][1]["answer"]
    assert events[-1][1]["status"] == "done"


def test_single_hop_without_evidence_escalates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """单点取数没拿到证据 → 升级，而不是编一段话填空。"""

    scenario = _patch(monkeypatch, question="三未信安688489今天收盘多少", chunks=[])

    async def fake_call_tool(self: Any, ctx: Any, route: Any):
        return None, None

    async def fake_scope_stream(self: Any, run: Any, **kwargs: Any):
        yield ("done", {"status": "done", "answer": "loop-answer"})

    monkeypatch.setattr(chat_fast_path.ChatFastPathRunner, "_call_tool", fake_call_tool)
    monkeypatch.setattr(
        "agent_service.agents.agentscope_runtime.AgentScopeRunner.stream",
        fake_scope_stream,
    )

    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)
    metas = [data for name, data in events if name == "meta"]

    assert any(meta.get("upgraded") for meta in metas)
    assert events[-1][0] == "done"


def test_agent_loop_route_forwards_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    """对比/测算类问题不该在快路里多走一步，直接交给 loop。"""

    scenario = _patch(monkeypatch, question="对比三未信安和国盾量子", chunks=[])
    seen: list[str] = []

    async def fake_scope_stream(self: Any, run: Any, **kwargs: Any):
        seen.append("loop")
        yield ("meta", {"engine": "agentscope"})
        yield ("done", {"status": "done", "answer": "loop"})

    monkeypatch.setattr(
        "agent_service.agents.agentscope_runtime.AgentScopeRunner.stream",
        fake_scope_stream,
    )

    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)

    assert seen == ["loop"]
    # 快路先发自己的 meta/plan，再原样透传 loop 的事件；前端按 engine 区分。
    assert events[0][1]["engine"] == "fast_path"
    engines = [data.get("engine") for name, data in events if name == "meta"]
    assert "agentscope" in engines


def test_blank_synthesis_falls_back_to_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """成文一个字都没吐时，不能把空白页丢给用户：有证据就退回证据摘录。"""

    scenario = _patch(monkeypatch, question="分析下艾艾精工", chunks=[])
    record = ToolRecord(
        seq=1,
        tool="mcp__ifind-stock__get_stock_summary",
        args={"query": "艾艾精工"},
        args_hash="h1",
        status="ok",
        error_code=None,
        latency_ms=1200,
        cached=False,
        query_text="艾艾精工",
        evidence={
            "channel": "ifind",
            "raw_text": "艾艾精工 2026-12-08 收盘价 57.93 元",
            "facts": [
                {
                    "metric": "收盘价",
                    "entity": "艾艾精工",
                    "period": "2026-12-08",
                    "value": "57.93",
                    "unit": "元",
                    "fact_id": "E1-1",
                }
            ],
        },
        observation="ok",
        source_type="mcp",
        tool_id="mcp:ifind-stock:get_stock_summary",
        source_kind="structured",
        source_kind_label="结构化数据",
        channel="ifind",
    )
    scenario.ctx.collector.records = [record]

    async def fake_execute_plan(self: Any, ctx: Any, plan: Any) -> list[Any]:
        return [record]

    async def fake_make_plan(self: Any, ctx: Any, run: Any) -> Any:
        return SimpleNamespace(
            calls=[SimpleNamespace(skill="s", server="ifind-stock", query="艾艾精工")],
            to_route=lambda allowed: chat_fast_path.Route(
                SINGLE_HOP, "plan:1call", (), ()
            ),
            payload=lambda: {"calls": [], "need_text": False},
        )

    monkeypatch.setattr(
        chat_fast_path.ChatFastPathRunner, "_execute_plan", fake_execute_plan
    )
    monkeypatch.setattr(chat_fast_path.ChatFastPathRunner, "_make_plan", fake_make_plan)
    monkeypatch.setattr(
        chat_fast_path.ChatFastPathRunner, "_evidence_messages", lambda *a, **k: []
    )

    settings = _settings()
    settings.fast_path_planner_enabled = True
    events = _collect(chat_fast_path.ChatFastPathRunner(settings), scenario.run)
    done = events[-1][1]

    # 空正文会抛 EMPTY_CONTENT；以前没人接，run 就没有终态事件，前端看到空白。
    assert events[-1][0] == "done"
    assert done["answer"].strip()
    assert "57.93" in done["answer"]
    assert done["status"] == "degraded"
    deltas = "".join(
        str(data.get("text") or "") for name, data in events if name == "delta"
    )
    assert "57.93" in deltas


def test_answer_only_does_not_touch_tool_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """概念题不装配工具：注册表为空也不该报错，更不该去查工具。"""

    scenario = _patch(
        monkeypatch,
        question="市盈率TTM是什么",
        chunks=[("delta", "市盈率是价格与每股收益的比值。")],
    )
    scenario.ctx.allowed_tools = []
    scenario.ctx.capabilities_ready = False
    ensured: list[str] = []

    def ensure() -> Any:
        ensured.append("x")
        scenario.ctx.capabilities_ready = True
        return scenario.ctx

    scenario.ctx.ensure_capabilities = ensure

    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)

    assert ensured == []
    assert events[-1][1]["status"] == "done"


def test_upgrade_keeps_single_init_header(monkeypatch: pytest.MonkeyPatch) -> None:
    """一个 Run 只有一份 meta/plan，换执行器用 route_upgrade 表达。"""

    scenario = _patch(monkeypatch, question="最近半导体行业怎么看", chunks=[])
    received: dict[str, Any] = {}

    async def fake_scope_stream(self: Any, run: Any, **kwargs: Any):
        received.update(kwargs)
        yield ("done", {"status": "done", "answer": "loop"})

    monkeypatch.setattr(
        "agent_service.agents.agentscope_runtime.AgentScopeRunner.stream",
        fake_scope_stream,
    )

    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)
    names = [name for name, _ in events]

    assert names.count("meta") == 1
    assert names.count("plan") == 1
    assert received["emit_header"] is False
    assert received["ctx"] is scenario.ctx


def test_guard_rewrite_emits_delta_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    """实时草稿被守卫改写后要显式重置，否则界面与落库是两段话。"""

    scenario = _patch(
        monkeypatch,
        question="市盈率TTM是什么",
        chunks=[("delta", "市盈率是价格与每股收益的比值，见 [E1-9]。")],
    )

    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)
    names = [name for name, _ in events]
    done = events[-1][1]

    assert "delta_reset" in names
    assert "[E1-9]" not in done["answer"]
    reset = dict(events)["delta_reset"]
    assert reset["reason"] == "final_rewrite"
    deltas = "".join(
        str(data.get("text") or "") for name, data in events if name == "delta"
    )
    assert deltas.endswith(done["answer"].strip()) or done["answer"].strip() in deltas


def test_usage_carries_ttft_and_metrics(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """指标要能算首字延迟：usage 里必须带 ttft_ms。"""

    scenario = _patch(
        monkeypatch,
        question="市盈率TTM是什么",
        chunks=[("delta", "市盈率是价格与每股收益的比值。")],
    )

    events = _collect(chat_fast_path.ChatFastPathRunner(_settings()), scenario.run)
    usage = dict(events)["usage"]

    assert "ttft_ms" in usage
    assert usage["ttft_ms"] is not None and usage["ttft_ms"] >= 0


def test_public_evidences_accepts_record_subset() -> None:
    """成文只该看到本轮真正取到的记录：空召回不能混进去带偏结论。"""

    empty = SimpleNamespace(
        evidence={"raw_text": '{"count": 0, "results": []}'},
        channel="web",
    )
    filled = SimpleNamespace(
        evidence={"raw_text": '{"results": [{"title": "要约收购结果出炉"}]}'},
        channel="web",
    )
    collector = EvidenceCollector(turn=1)
    collector.records = [empty, filled]

    assert len(collector.public_evidences()) == 2
    subset = collector.public_evidences([filled])
    assert len(subset) == 1
    assert "要约收购" in subset[0]["raw_text"]


def test_execute_plan_retries_with_entity_when_search_empty() -> None:
    """检索 0 条时用主体词补一枪：堆近义词会让精确匹配直接空。"""

    calls: list[dict[str, Any]] = []

    async def fake_call(**kwargs: Any) -> None:
        calls.append(dict(kwargs))

    tool = SimpleNamespace(
        definition=SimpleNamespace(name="mcp__web-search__web_search"),
        call=fake_call,
    )
    args = {"query": "艾艾精工 传闻", "count": 6}
    collector = EvidenceCollector(turn=1)
    collector.records = [
        SimpleNamespace(
            tool="mcp__web-search__web_search",
            args_hash=args_hash(args),
            evidence={
                "raw_text": '{"provider": "google_news", "count": 0, "results": []}'
            },
        )
    ]
    ctx = SimpleNamespace(collector=collector)

    asyncio.run(
        chat_fast_path.ChatFastPathRunner(_settings())._retry_bare_query(
            ctx, [(tool, args)]
        )
    )

    assert calls == [{"query": "艾艾精工", "count": 6}]


def test_execute_plan_keeps_query_when_search_has_hits() -> None:
    """已经搜到东西就别再补一枪，避免每轮多打一次工具。"""

    calls: list[dict[str, Any]] = []

    async def fake_call(**kwargs: Any) -> None:
        calls.append(dict(kwargs))

    tool = SimpleNamespace(
        definition=SimpleNamespace(name="mcp__web-search__web_search"),
        call=fake_call,
    )
    args = {"query": "艾艾精工 收购", "count": 6}
    collector = EvidenceCollector(turn=1)
    collector.records = [
        SimpleNamespace(
            tool="mcp__web-search__web_search",
            args_hash=args_hash(args),
            evidence={
                "raw_text": (
                    '{"provider": "google_news", "count": 1,'
                    ' "results": [{"title": "控制权易主上海誉升"}]}'
                )
            },
        )
    ]
    ctx = SimpleNamespace(collector=collector)

    asyncio.run(
        chat_fast_path.ChatFastPathRunner(_settings())._retry_bare_query(
            ctx, [(tool, args)]
        )
    )

    assert calls == []

"""Real model, Toolkit, math Guard and writer; stricter claim assessment is offline."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from agentscope.event import ToolCallStartEvent, ToolResultEndEvent
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk
from sqlalchemy import text

from agent_service.agents import agentscope_runtime as runtime
from agent_service.agents.calculation_receipt import EvidenceInputs, verify_receipt
from agent_service.agents.evidence_collector import ToolOutcome
from agent_service.agents.run_context import build_run_context
from agent_service.application.dispatchers.dispatch import finalize_run
from agent_service.infrastructure.database.session import agent_tenant_scope
from agent_service.infrastructure.events.persist import RunFenced
from agent_service.infrastructure.queue.run_queue import read_evidence_for_messages, read_run_evidence_for_replay
from .fixture import source_evidence
from .claim_evidence import bind_evaluation_claims
from .claim_checker import check_claims
from agent_service.tools.loader import ToolLoader
from agent_service.tools.registry import Registry
from agent_service.tools.validators import native
from api_service.api.routes.conversations import _evidence_payload

FIXTURE_TOOL = "get_frozen_financial_facts"
CALC = "calculate_evidence"


def _add_run(question):
    ids = {k: uuid4() for k in ("tenant_id", "user_id", "run_id", "request_id", "message_id", "conversation_id")}
    run = SimpleNamespace(**ids, question=question, turn=1, run_type="chat", worker_id="eval-current", attempt=1)
    with agent_tenant_scope(run.tenant_id, run.user_id) as db:
        db.execute(text("""
            insert into chat_runs(id, tenant_id, user_id, conversation_id, message_id, request_id,
                                  run_type, status, worker_id, attempt, turn)
            values (:run_id,:tenant_id,:user_id,:conversation_id,:message_id,:request_id,
                    'chat','running','eval-current',1,1)
        """), ids)
    return run


def _history(run):
    stored = read_evidence_for_messages(run.tenant_id, run.user_id, [run.message_id])
    expected_request = str(run.request_id)
    return [_evidence_payload(row, turn=run.turn) for row in stored
            if row["payload"].get("request_id") == expected_request]


def _run_state(run):
    with agent_tenant_scope(run.tenant_id, run.user_id) as db:
        row = db.execute(text("""
            select c.status, r.run_id is not null as result_present,
                   exists(select 1 from outbox_events o where o.run_id = c.id) as outbox_present
            from chat_runs c left join run_results r on c.id = r.run_id where c.id=:id
        """), {"id": run.run_id}).mappings().one()
        return dict(row)


def _take_over(run):
    with agent_tenant_scope(run.tenant_id, run.user_id) as db:
        changed = db.execute(text("""
            update chat_runs set worker_id='eval-replacement', attempt=2
             where id=:id and status='running' and worker_id='eval-current' and attempt=1
        """), {"id": run.run_id})
        if changed.rowcount != 1:
            raise RuntimeError("fixture_takeover_failed")


def _receipt_rows(evidences):
    return [item for item in evidences if item.get("evidence_type") == "calculation_receipt"]


def _load_fixture_registry(source, hide_calculator, question=""):
    """Only the data source is substituted; the registry and binding machinery are real."""
    async def fixture(ctx):
        prior = [r for r in ctx.collector.records if r.tool == FIXTURE_TOOL and r.status == "ok"]
        if not prior:
            for index, row in enumerate(source):
                # Explicit fixed weighting coefficients for S09's user-requested
                # 1:1 and 1:3 scenarios; they are table columns, not LLM values.
                weights = ({"equal_weight": "1", "alternate_weight": "1" if index == 0 else "3"}
                           if "1:1、1:3" in question else None)
                args = {"snapshot_row": index}
                ev = source_evidence(ctx.run.run_id, index+1, **row, weights=weights)
                ctx.collector.add_outcome(
                    FIXTURE_TOOL, args, ToolOutcome("ok", ev, None, 0, False, "", []),
                    channel="ifind", source_type="native",
                )
            prior = [r for r in ctx.collector.records if r.tool == FIXTURE_TOOL and r.status == "ok"]
        return ToolChunk(content=[TextBlock(text="使用 evidence_id、field_path=data.rows.value、row_index=0；权重列也通过 field_path 引用。\n" + "\n\n".join(r.observation for r in prior))],
                         state=ToolResultState.SUCCESS)

    spec = dict(name=FIXTURE_TOOL, type="tool", category="structured-data", enabled=True,
                description="读取本题固定财务数据。先查询此工具获取带证据编号的原始数据，不要猜测数据。",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                implementation={"module": "evaluation-fixture", "function": "fixture"},
                exposure={"llm": True, "internal": False},
                execution={"timeout_seconds": 10, "retry": 0})
    native(spec)
    tools = {FIXTURE_TOOL: (spec, fixture, None)}
    if not hide_calculator:
        tools[CALC] = ToolLoader().load().tools[CALC]
    return Registry(tools, {}, {})


def _fault_boundary(fault, log):
    real_guard = runtime.guard_answer

    def guard(answer, evidences, **kwargs):
        log["original_model_answer"] = answer
        rows = _receipt_rows(evidences)
        if fault and rows:
            row = rows[0]
            r = row["calculation_receipt"]
            log.update(armed=True, fault=fault, original_receipt=deepcopy(r))
            # Isolate the one injected variable from model phrasing. The actual
            # Agent's answer stays in original_model_answer and is judged separately.
            key = row["citation_id"]
            amount = "987654321" if fault == "wrong_answer" else r["output"]
            answer = r["scope"]["claim_prefix"] + amount + r["output_unit"] + f"[{key}]。"
            if fault == "wrong_answer":
                pass
            elif fault == "inputs":
                r["inputs"][0]["value"] = "987654321"
            elif fault == "input_evidence_ids":
                r["input_evidence_ids"] = ["E1-9999"]
            elif fault in {"input_hash", "operation", "output"}:
                r[fault] = "tampered"
            else:
                raise ValueError("unknown fault")
        log["guard_input_answer"] = answer
        return real_guard(answer, evidences, **kwargs)

    return guard


async def live_adapter(inputs):
    for item in inputs:
        yield await execute(item)


async def execute(item):
    question, source = item["question"], item["facts"]
    started = datetime.now(timezone.utc)
    run = _add_run(question)
    runner = runtime.AgentScopeRunner()
    runner.settings = replace(runner.settings, memory_service_url="", user_profile_enabled=False)
    ctx = build_run_context(run, runner.settings)
    registry = _load_fixture_registry(source, item.get("hide_calculator", False), question)
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="isolated-empty-session",
                           history_complete=True, history_pages=0, recent_turns=[])
    saved, events, fault = [], [], {"armed": False}
    tool_executions = {}

    class ObservedBridge(runtime.EventBridge):
        def handle(self, event):
            if isinstance(event, ToolCallStartEvent):
                tool_executions[event.tool_call_id] = {"tool": event.tool_call_name, "status": "unfinished"}
            elif isinstance(event, ToolResultEndEvent) and event.tool_call_id in tool_executions:
                state = ToolResultState(event.state).name.lower()
                tool_executions[event.tool_call_id].update(status="ok" if state == "success" else state)
            return super().handle(event)
    committed, error, layer = False, None, None

    async def deliver(result):
        nonlocal committed
        saved.append(result)
        if item.get("fence"):
            _take_over(run)
        committed = await finalize_run(run, result)
        return committed

    try:
        # Per-case serial execution. No model replacement. Patching is confined
        # to this eval process, and only these two test boundaries.
        with patch.object(ToolLoader, "load", lambda _: registry), \
                patch.object(runtime, "guard_answer", _fault_boundary(item.get("fault"), fault)), \
                patch.object(runtime, "EventBridge", ObservedBridge):
            async for name, data in runner.stream(run, ctx=ctx, chat=chat, deliver_result=deliver):
                events.append({"type": name, "data": data})
    except RunFenced:
        error, layer = "RunFenced", "expected_worker_fencing" if item.get("fence") else "tool_execution"
    except Exception as exc:
        error, layer = type(exc).__name__, "model_runtime"
        if getattr(exc, "status_code", None):
            error += f":HTTP_{exc.status_code}"
    result = saved[0] if saved else None
    evidence = result.evidences if result else ctx.collector.public_evidences()
    audits = result.tool_audits if result else ctx.collector.audits()
    ver = (result.meta.get("verify") or {}) if result else {}
    offline_claims = bind_evaluation_claims(
        fault.get("guard_input_answer", result.answer if result else ""), evidence,
        run_id=run.run_id, delivered_answer=result.answer if result else "",
        quality_issues=ver.get("quality_issues", []),
    ) if result else []
    offline_checks = check_claims(offline_claims, evidence, tool_audits=audits, run_id=run.run_id)
    receipts = _receipt_rows(evidence)
    index = EvidenceInputs(run.run_id, evidence, audits)
    history = _history(run)
    history_receipts = _receipt_rows(history)
    replay_sources, replay_audits = read_run_evidence_for_replay(run.tenant_id, run.user_id, run.run_id)
    history_index = EvidenceInputs(run.run_id, replay_sources, replay_audits)
    elapsed_ms = round((datetime.now(timezone.utc) - started).total_seconds() * 1000)
    return dict(
        status="done" if committed else "fenced" if error == "RunFenced" else "error",
        error=error, failure_layer=layer, run_id=str(run.run_id), answer=result.answer if result else "",
        wall_ms=elapsed_ms, started_at=started.isoformat(), claims=[asdict(c) for c in offline_claims],
        claim_checks=offline_checks, calculation_checks=ver.get("calculation_checks", []),
        evidence=evidence, events=events,
        tool_calls=audits, tool_executions=list(tool_executions.values()),
        llm_calls=result.llm_audits if result else [
            e["data"] for e in events if e["type"] == "llm_call"
        ], usage=result.usage if result else ctx.budget.snapshot(),
        receipts=[{"evidence_id": e["id"], "record": e["calculation_receipt"],
                   "valid": verify_receipt(e["calculation_receipt"], index)} for e in receipts],
        history=dict(
            evidence=history, state=_run_state(run), committed=committed,
            replay=[verify_receipt(e["calculation_receipt"], history_index) for e in history_receipts],
        ), fault=fault,
    )

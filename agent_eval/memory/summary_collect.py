"""Use the product worker, two service databases, API history route and fresh Runs."""
from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
import json
import re
import sys
import uuid

import httpx

from .paths import ROOT, SUMMARY
from .summary_cases import legacy_turn, load_suite


def load_mock():
    return json.loads((SUMMARY / "mock_responses.json").read_text(encoding="utf-8"))


def ms(start):
    return round((perf_counter() - start) * 1000, 2)


def usage(value):
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    value = value or {}
    return {"input_tokens": value.get("input_tokens", value.get("prompt_tokens")),
            "output_tokens": value.get("output_tokens", value.get("completion_tokens"))}


def _load_model_env(path):
    if path is None:
        return {}
    import os
    loaded = {}
    # Load only model settings; database/service URLs never cross this boundary.
    for raw in Path(path).read_text("utf-8-sig").splitlines():
        key, sep, value = raw.strip().partition("=")
        if sep and re.fullmatch(r"(?:LLM_[A-Z0-9_]+|MODEL_MAX_ATTEMPTS)", key.strip()):
            key = key.strip()
            loaded[key] = os.getenv(key, value.strip().strip("\"'"))
    return loaded



PROMPT = '''Answer in Chinese using the synthetic current conversation only. Use a history skill when recent messages are insufficient. Previous assistant statements are not user statements; do not treat old research as currently verified facts. Do not guess absent facts. For quotes require original wording and provenance. Keep the answer short.'''


def collect(mode, pg_bin, env_file):
    from .summary_pg import disposable_db
    import os
    import subprocess
    model_env = _load_model_env(env_file) if mode == "live" else {
        "LLM_API_KEY":"offline-mock","LLM_BASE_URL":"http://127.0.0.1:1/v1"
    }
    with patch.dict(os.environ, model_env), disposable_db(pg_bin):
        # These imports must follow bootstrap + local DSN override.
        for directory in (ROOT / "services/api-service", ROOT / "services/agent-service"):
            if str(directory) not in sys.path:
                sys.path.insert(0, str(directory))
        reply = _collect(mode)
        git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
        reply["metadata"]["revision"] = git.stdout.strip() or None
        return reply


def _collect(mode):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import text
    from agent_service.agents import history_tools
    from agent_service.agents import conversation_summary as schema, summary_service as service
    from agent_service.agents.chat_context import ChatContextBuilder
    from agent_service.agents.agentscope_runtime import AgentScopeRunner, _final_text, _reason_value
    from agent_service.agents.run_context import build_run_context
    from agent_service.core.config import get_settings
    from agent_service.clients.history_client import HistoryClient, HistoryTurnsResult
    from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope
    from api_service.api.routes.internal_history import router
    from api_service.infrastructure.database.session import api_tenant_scope
    from agentscope.agent import Agent, ReActConfig
    from agentscope.event import ReplyEndEvent
    from agentscope.message import UserMsg, Msg, TextBlock, ToolCallBlock, ToolResultBlock
    from agentscope.model import ChatResponse

    cfg = replace(get_settings(), conversation_summary_enabled=True)
    if mode == "live" and (not cfg.llm_api_key or not cfg.llm_model):
        raise RuntimeError("missing configured LLM credentials or model")
    suite = load_suite()
    dialogue = [legacy_turn(row) for row in suite.dialogue]
    questions = [c["steps"][0]["input"] for c in suite.questions.values()]
    namespace = uuid.uuid4()
    scope = {key:uuid.uuid5(namespace,key) for key in ("tenant_id","user_id","conversation_id")}
    tenant, user, conv = scope.values()
    refs = {row[k]: {"turn": row["i"], "role": role, "content": row[field]}
            for row in dialogue for k, role, field in (("u","user","q"),("a_msg","assistant","a"))}
    app = FastAPI()
    app.include_router(router)
    calls, boundaries = [], []
    boundary = 0
    default_post = httpx.post
    mock = load_mock() if mode == "mock" else {}

    def post(url, **kw):
        started = perf_counter()
        trace = {"boundary": boundary, "kind": "segment"}
        try:
            if mode == "mock":
                # Deliberate unknown source at the first boundary, then valid wire replay.
                wire = mock[str(boundary)]
                if boundary == 10 and not calls:
                    wire = json.dumps({"items":[{"category":"facts","kind":"user_statement",
                        "text":"invalid source","source_message_ids":["U999"]}]})
                response = httpx.Response(200, request=httpx.Request("POST", url), json={
                    "choices":[{"finish_reason":"stop","message":{"content":wire}}]})
            else:
                response = default_post(url, **kw)
            trace["http_status"] = response.status_code
            if response.is_success:
                body = response.json()
                choice = body["choices"][0]
                trace.update(usage=usage(body.get("usage")), finish=choice.get("finish_reason"),
                             raw_output=choice["message"].get("content"))
            return response
        except Exception as exc:
            trace["error"] = type(exc).__name__
            raise
        finally:
            trace["ms"] = ms(started)
            calls.append(trace)

    original_generate = schema.generate
    def generate(*args, **kwargs):
        before = len(calls)
        try:
            result = original_generate(*args, **kwargs)
        except Exception as exc:
            if len(calls) > before:
                calls[-1]["validation"] = type(exc).__name__
                if isinstance(exc, schema.InvalidSummary):
                    calls[-1]["failure_reason"] = str(exc)
            raise
        if len(calls) > before:
            calls[-1]["validation"] = "accepted"
        return result

    from agent_service.application.run_completed import dispatch_one
    from agent_service.infrastructure.events.persist import persist_turn

    def seed(rows):
        with api_tenant_scope(tenant, user) as db:
            for row in rows:
                for role, field, mid, meta, delta in (
                    ("user","q","u",{},0),
                    ("assistant","a","a_msg",{"turn":row["i"],"user_message_id":row["u"]},1),
                ):
                    db.execute(text("""insert into messages(id,tenant_id,user_id,conversation_id,request_id,
                        role,status,content,created_at,meta) values(:mid,:tenant_id,:user_id,:conversation_id,
                        :req,:role,'done',:content,:at,cast(:meta as jsonb))"""),
                        {**scope,"mid":row[mid],"req":row["req"],"role":role,"content":row[field],
                         "at":datetime.fromisoformat(row["at"])+timedelta(microseconds=delta),"meta":schema.encode(meta)})
        row = rows[-1]
        args = {**scope,"run":row["run"],"mid":row["a_msg"],"req":row["req"],"i":row["i"],"body":row["a"]}
        with agent_tenant_scope(tenant,user) as db:
            db.execute(text("""insert into chat_runs(id,tenant_id,user_id,conversation_id,message_id,
                request_id,status,turn,worker_id,attempt)
                values (:run,:tenant_id,:user_id,:conversation_id,:mid,:req,'running',:i,'eval',1)"""),args)
        # These synthetic runs exercise Summary only, never remote Memory ingestion.
        persist_turn(**scope, run_id=row["run"], message_id=row["a_msg"],
                     request_id=row["req"], question=row["q"], answer=row["a"], status="done",
                     meta={"answer_source": "unsupported"}, evidences=[], tool_audits=[], llm_audits=[], usage={},
                     worker_id="eval", attempt=1)

    def read_db():
        with agent_tenant_scope(tenant,user) as db:
            a = [dict(r) for r in db.execute(text("""select segment_index, summary_json, source_message_ids
                  from conversation_summary_segments where conversation_id=:c order by segment_index"""),{"c":conv}).mappings()]
        return a

    with ExitStack() as stack:
        test = stack.enter_context(TestClient(app,base_url="http://fixture-history"))
        client = HistoryClient("http://fixture-history",cfg.agent_internal_token,client=test)

        def loader(tenant, user, conv, exclude, settings=None):
            export = client.fetch_rows(tenant_id=tenant,user_id=user,conversation_id=conv,
                                       exclude_request_id=exclude,page_size=17)
            return HistoryTurnsResult(schema.complete_turns(export.rows),export.complete,export.pages,export.rows)

        stack.enter_context(patch.object(service,"_client_for",lambda *a:client))
        stack.enter_context(patch.object(history_tools,"_client_for",lambda *a:client))
        with api_tenant_scope(tenant,user) as db:
            for statement in (
                "insert into tenants(id,name) values (:tenant_id,'Summary Eval')",
                "insert into users(id,tenant_id,email,password_hash) values (:user_id,:tenant_id,:email,'not-a-login')",
                "insert into conversations(id,tenant_id,user_id,title) values (:conversation_id,:tenant_id,:user_id,'synthetic')",
            ):
                db.execute(text(statement),{**scope,"email":str(user)+"@fixture.invalid"})
        with patch.object(schema,"generate",generate), patch.object(httpx,"post",post):
            for boundary in range(10,101,10):
                started = perf_counter()
                before = len(calls)
                seed(dialogue[boundary-10:boundary])
                asyncio.run(dispatch_one(cfg))
                for _ in range(3):
                    with agent_session_scope() as db:
                        db.execute(text("update conversation_summary_jobs set available_at=now() where conversation_id=:c"),
                                   {"c":conv})
                    if not service.work_one(cfg):
                        break
                segments = read_db()
                boundaries.append(dict(turn=boundary,segments=[r["segment_index"] for r in segments],
                                       calls=calls[before:],generation_ms=ms(started)))
        runner = AgentScopeRunner()
        raw_rules = {c["steps"][0]["input"]["question_case_id"]:c["steps"][0]["expectations"]["process"]["summary"]
                     for c in suite.cohorts["raw_recall"]}

        class CountedModel:
            def __init__(self, q):
                self.q = q
                self.samples = []
                self.trace = {}
                self.base = runner._model()
                self.base.stream = False

            def __getattr__(self,key):
                return getattr(self.base,key)

            async def __call__(self,messages,**kw):
                started = perf_counter()
                for msg in messages:
                    for block in msg.content:
                        if isinstance(block,ToolCallBlock):
                            self.trace.setdefault(block.id,{"tool":block.name,"arguments":block.input})
                        elif isinstance(block,ToolResultBlock):
                            entry = self.trace.setdefault(block.id,{"tool":block.name})
                            entry["output"] = (block.output if isinstance(block.output,str) else
                                               "".join(getattr(x,"text","") for x in block.output))
                if mode == "mock":
                    qid = self.q["id"]
                    turns_without_search = {"Q23","N01"}
                    rule = raw_rules.get("question-"+qid,{})
                    planned = []
                    if qid not in turns_without_search:
                        planned.append(("search_conversation_history",{"query":self.q["question"]}))
                    if rule.get("required") and rule.get("message_ids"):
                        planned.append(("search_conversation_messages",{"message_ids":rule["message_ids"]}))
                    index = len(self.samples)
                    if index < len(planned):
                        name, data = planned[index]
                        out = ChatResponse(content=[ToolCallBlock(id=f"mock-{index}",name=name,
                            input=json.dumps(data))],is_last=True)
                    else:
                        out = ChatResponse(content=[TextBlock(text="Mock fixture: no answer scored.")],is_last=True)
                    # This is a rendered estimate, not provider usage.
                    rendered = await self.base.formatter.format(messages)
                    import tiktoken
                    enc = tiktoken.get_encoding("cl100k_base")
                    counts = {"input_tokens":len(enc.encode_ordinary(schema.encode(rendered))),"output_tokens":None}
                else:
                    out = await self.base(messages,**kw)
                    counts = usage(getattr(out,"usage",None))
                self.samples.append({"usage":counts,"ms":ms(started)})
                for block in out.content:
                    if isinstance(block,ToolCallBlock):
                        self.trace.setdefault(block.id,{"tool":block.name,"arguments":block.input})
                return out

        async def run_all():
            sem = asyncio.Semaphore(3)
            async def answer(q):
                async with sem:
                    started = perf_counter()
                    run = SimpleNamespace(**scope,id=uuid.uuid5(namespace,"run-"+q["id"]),
                                          request_id=uuid.uuid5(namespace,q["id"]),
                                          question=q["question"],turn=101)
                    ctx = build_run_context(run,cfg)
                    # Do not permit any external research tool with synthetic input.
                    names={"search_conversation_history","search_conversation_messages"}
                    ctx.allowed_tools=[n for n in ctx.allowed_tools if n in names]
                    ctx.skill_paths=[]  # Focused history-tool evaluation; no workflow Skill.
                    ctx.operations={name:op for name,op in ctx.operations.items() if name in names}
                    chat = await ChatContextBuilder(cfg,history_loader=loader).build(
                        run,window=runner._history_window(),with_profile=False,with_memory=False)
                    model = CountedModel(q)
                    agent = Agent(name="summary_eval",model=model,
                                  system_prompt=PROMPT,toolkit=runner._toolkit(ctx),
                                  context_config=runner._context_config(),react_config=ReActConfig(max_iters=6))
                    await agent.observe(chat.scope_messages())
                    result, error, finish_reason = None, None, None
                    try:
                        async with asyncio.timeout(90):
                            async for msg in agent.reply_stream(UserMsg(name="user",content=q["question"]),yield_final_msg=True):
                                if isinstance(msg,ReplyEndEvent):
                                    finish_reason = _reason_value(msg.finished_reason)
                                if isinstance(msg,Msg) and mode=="live":
                                    result = _final_text(msg)
                    except Exception as exc:
                        error = type(exc).__name__
                    return q["id"],dict(answer=result,error=error,finish_reason=finish_reason,model_calls=model.samples,
                                        tool_calls=list(model.trace.values()),ms=ms(started))
            control = {"id":"N01","question":"请把 2、4、8 加起来，只输出答案。","category":"no_history"}
            return dict(await asyncio.gather(*(answer(q) for q in [*questions,control])))
        projections = asyncio.run(run_all())

    return {"protocol":"conversation-history-v2","segments":segments,"boundaries":boundaries,
            "questions":projections,"refs":refs,
            "metadata":{"mode":mode,"actual_model":cfg.llm_model if mode=="live" else None,
                        "model_config":{"temperature":cfg.llm_temperature,
                                        "requested_context_size":cfg.llm_context_size,
                                        "context_size":cfg.effective_llm_context_size,
                                        "compression_threshold":cfg.context_compression_threshold,
                                        "max_output_tokens":cfg.llm_max_tokens,"thinking":cfg.llm_enable_thinking},
                        "scope":"AgentScope tool loop; PostgreSQL; in-process API history route; without long-term memory",
                        "usage_source":"provider" if mode=="live" else "local estimate"}}

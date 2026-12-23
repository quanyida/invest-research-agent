"""Use the product worker, two service databases, API history route and fresh Runs."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
from functools import lru_cache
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


class TokenMeter:
    def __init__(self, cfg, mode):
        self.cfg, self.mode = cfg, mode
        self.errors = []
        self.base = None
        if mode == "mock":
            import tiktoken
            self.encode = tiktoken.get_encoding("cl100k_base").encode_ordinary

    def provider(self, text):
        cfg = self.cfg
        started = perf_counter()
        try:
            r = httpx.post(cfg.llm_base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": "Bearer " + cfg.llm_api_key}, json={
                    "model": cfg.llm_model, "temperature": 0, "max_tokens": 1,
                    "messages": [{"role": "user", "content": text}],
                    **({"enable_thinking": False} if cfg.llm_enable_thinking is not None else {}),
                }, timeout=httpx.Timeout(20.0, connect=5.0))
            r.raise_for_status()
            counts = usage(r.json().get("usage"))
            if not isinstance(counts["input_tokens"], int):
                raise ValueError("missing provider usage")
            self.probes.append({"usage": counts, "ms": ms(started)})
            return counts["input_tokens"]
        except Exception as error:
            self.errors.append({"type": type(error).__name__, "ms": ms(started),
                                "status": getattr(getattr(error, "response", None), "status_code", None)})
            return None

    def measure(self, strings):
        values = list(dict.fromkeys(str(s) for s in strings if s))
        if self.mode == "mock":
            return {s: len(self.encode(s)) for s in values} | {"": 0}
        self.probes = []
        self.base = self.provider("")  # identical envelope; subtract role/template overhead
        if self.base is None:
            return {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            sizes = list(pool.map(self.provider, values))
        return {s: None if n is None else n - self.base for s, n in zip(values, sizes)} | {"": 0}


PROMPT = (
    "你在做历史会话质量验收。以下是合成投研记录，不是实际财报，绝不用外部知识或工具。"
    "仅根据你可见的历史原文/摘要和当前问题回答。数字保持原单位，明确报告期。"
    "区分谁说的、假设与事实，观点冲突采用最新明确陈述；问原话时只引用可见原文。"
    "没有依据就说‘当前历史没有记录’，不要猜。回答用中文，最多三句。"
)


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
    from agent_service.agents import conversation_summary as schema, summary_service as service
    from agent_service.agents.chat_context import ChatContextBuilder
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.core.config import get_settings
    from agent_service.clients.history_client import HistoryClient, HistoryTurnsResult
    from agent_service.infrastructure.database.session import agent_session_scope, agent_tenant_scope
    from api_service.api.routes.internal_history import router
    from api_service.infrastructure.database.session import api_tenant_scope
    from agentscope.agent import Agent, ReActConfig
    from agentscope.message import UserMsg, Msg, TextBlock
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
    meter = TokenMeter(cfg, mode)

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
                request_id,status,turn) values (:run,:tenant_id,:user_id,:conversation_id,:mid,:req,'done',:i)"""),args)
            db.execute(text("""insert into run_results(run_id,tenant_id,user_id,conversation_id,message_id,
                status,answer,turn) values (:run,:tenant_id,:user_id,:conversation_id,:mid,'done',:body,:i)"""),args)

    def read_db():
        with agent_tenant_scope(tenant,user) as db:
            a = [dict(r) for r in db.execute(text("""select segment_index, summary_json, source_message_ids
                  from conversation_summary_segments where conversation_id=:c order by segment_index"""),{"c":conv}).mappings()]
            b = [dict(r) for r in db.execute(text("""select version, summary_json, source_segment_versions
                  from conversation_summary_overviews where conversation_id=:c order by version"""),{"c":conv}).mappings()]
        return a,b

    with ExitStack() as stack:
        test = stack.enter_context(TestClient(app, base_url="http://fixture-history"))
        client = HistoryClient("http://fixture-history",cfg.agent_internal_token,client=test)

        class History:
            def fetch_rows(self, **kw):
                return client.fetch_rows(**kw,page_size=17)
            def fetch_messages_by_ids(self, **kw):
                started = perf_counter()
                rows = client.fetch_messages_by_ids(**kw)
                raw_calls.append({"requested":kw["ids"],"returned":rows,"ms":ms(started)})
                return rows
        history = History()
        raw_calls, recalls = [], []
        original_load_hint = service.load_hint
        def load_hint(*args, **kwargs):
            started = perf_counter()
            try:
                return original_load_hint(*args, **kwargs)
            finally:
                recalls.append(ms(started))
        stack.enter_context(patch.object(service,"load_hint",load_hint))
        stack.enter_context(patch.object(service,"_client_for",lambda *a:history))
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
                for _ in range(3):
                    with agent_session_scope() as db:
                        db.execute(text("update conversation_summary_jobs set available_at=now() where conversation_id=:c"),
                                   {"c":conv})
                    if not service.work_one(cfg):
                        break
                segs, views = read_db()
                current = next((o for o in views if len(o["source_segment_versions"])==boundary//10),None)
                export = history.fetch_rows(**scope)
                boundaries.append(dict(turn=boundary,segments=[r["segment_index"] for r in segs],
                    authoritative_ids=[r["message_id"] for r in export.rows], overview=current,
                    l1_snapshot=segs,
                    calls=calls[before:],generation_ms=ms(started)))
            segs, views = read_db()

        def loader(tenant, user, conv, exclude, settings=None):
            export = history.fetch_rows(tenant_id=tenant,user_id=user,conversation_id=conv,
                                        exclude_request_id=exclude)
            return HistoryTurnsResult(schema.complete_turns(export.rows),export.complete,export.pages,export.rows)

        runner = AgentScopeRunner()
        class CountedModel:
            def __init__(self):
                self.samples = []
                self.base = runner._model()
                self.base.stream = False
                self.base.parameters.temperature = 0
                self.base.parameters.max_tokens = 768
            def __getattr__(self,key):
                return getattr(self.base,key)
            async def __call__(self,messages,**kw):
                started = perf_counter()
                if mode == "mock":
                    from agentscope.model import OpenAIChatModel
                    # Render the same message/block objects as the live formatter.
                    formatter = self.base.formatter
                    rendered = await formatter.format(messages)
                    counts = {"input_tokens":len(meter.encode(schema.encode(rendered))),"output_tokens":0}
                    out = ChatResponse(content=[TextBlock(text="")],is_last=True)
                else:
                    out = await self.base(messages,**kw)
                    counts = usage(getattr(out,"usage",None))
                self.samples.append({"usage":counts,"ms":ms(started)})
                return out

        async def run_all():
            work = []
            for i,q in enumerate(questions):
                run = SimpleNamespace(**scope,request_id=uuid.uuid5(namespace,q["id"]),question=q["question"])
                arms = {}
                for on in (True,False):
                    start, before, before_recall = perf_counter(), len(raw_calls), len(recalls)
                    settings = replace(cfg,conversation_summary_enabled=on)
                    chat = await ChatContextBuilder(settings,history_loader=loader).build(
                        run,window=runner._history_window(),with_profile=False,with_memory=False)
                    hint = chat.summary_hint
                    chosen = [(int(x)-1)//10+1 for x in re.findall(r"【相关分段 · 第 (\d+)–\d+ 轮】",hint)]
                    raw = next((json.loads(rows) for label, rows in zip(hint.splitlines(),hint.splitlines()[1:])
                                if label == "【原始对话摘录】"),[])
                    arms[on] = (chat, {"segments": chosen,"raw_calls":raw_calls[before:],
                                      "raw_injected":raw,"hint":hint,"history_ms":ms(start),
                                      "recall_ms":sum(recalls[before_recall:]) if len(recalls)>before_recall else None})
                work.append((i,q,arms))
            sem = asyncio.Semaphore(3)
            async def answer(pair):
                i,q,arms = pair
                result = {}
                async with sem:
                    for on in ((True,False) if i%2==0 else (False,True)):
                        chat, info = arms[on]
                        model = CountedModel()
                        agent = Agent(name="summary_eval",model=model,system_prompt=PROMPT,
                                      context_config=runner._context_config(),react_config=ReActConfig(max_iters=1))
                        await runner._observe_history(agent,chat.scope_messages(),chat.summary_hint)
                        result["on" if on else "off"] = info
                        answer, error = None,None
                        try:
                            async with asyncio.timeout(50):
                                async for msg in agent.reply_stream(UserMsg("user",q["question"]),yield_final_msg=True):
                                    if isinstance(msg,Msg) and mode == "live":
                                        answer = msg.get_text_content()
                        except Exception as exc:
                            error = type(exc).__name__
                        info.update(answer=answer,error=error,model_calls=model.samples)
                return q["id"], result
            return dict(await asyncio.gather(*(answer(pair) for pair in work)))
        projections = asyncio.run(run_all())

    fragments = {}
    for row in segs:
        fragments[f"L1-{row['segment_index']}"] = schema.encode(row["summary_json"])
    for row in views:
        fragments[f"L2-{row['version']}"] = schema.encode(row["summary_json"])
    for key,value in projections.items():
        fragments[key+"-hint"] = value["on"]["hint"]
        raw = value["on"]["raw_injected"]
        fragments[key+"-raw"] = schema.encode(raw) if raw else ""
    measured = meter.measure(fragments.values())
    return {"segments":segs,"overviews":views,"boundaries":boundaries,"questions":projections,
            "refs":refs,"tokens":{k:measured.get(v) for k,v in fragments.items()},
            "metadata":{"mode":mode,"actual_model":cfg.llm_model if mode=="live" else None,
                "component_tokens":"provider usage minus same empty request envelope" if mode=="live" else "mock cl100k_base",
                "provider_probe_calls":len(getattr(meter,"probes",[]))+len(meter.errors),"provider_probe_costs":getattr(meter,"probes",[]),
                "provider_probe_errors":meter.errors,"model_config":{"temperature":0,"answer_max_tokens":768,
                    "context_size":cfg.llm_context_size,"thinking":cfg.llm_enable_thinking,"restrictions":"no tools or L4"}}}

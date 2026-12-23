"""Run the Thinking A/B through real public SSE, API, Agent Workers and Memory Service.

All data lives in temporary loopback-only PostgreSQL databases. L1 is generated
once, with Thinking off, through the real worker; the fixed snapshot is copied
into isolated per-run conversations in both arms.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import urlparse
from uuid import NAMESPACE_OID, uuid4, uuid5

import httpx
import psycopg
from psycopg import sql
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT/"services/agent-service")]
from agent_eval.adapters import api
from agent_eval.memory.summary_pg import disposable_db
from agent_service.agents.conversation_summary import Summary, complete_turns, encode, partition, segment_terms
from agent_service.clients.history_client import HistoryClient
from gateway_capture import Gateway

FOCUS = ("Q04", "Q12", "Q16", "Q21", "Q25")
LOCKED = {
    "LLM_TEMPERATURE":"0.2", "LLM_CONTEXT_SIZE":"278528",
    "CONTEXT_COMPRESSION_THRESHOLD":"0.90", "LLM_MAX_TOKENS":"8192",
}
FIXTURE = ROOT/"agent_eval/cases/memory/conversation_summary"


def dotenv_subset(path, prefixes):
    data = {}
    if path.is_file():
        for line in path.read_text("utf-8-sig").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and k.startswith(prefixes) and v.strip():
                data[k] = v.strip().strip("'\"")
    return data


def free_ports(count):
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for s in sockets:
            s.bind(("127.0.0.1",0))
        return [s.getsockname()[1] for s in sockets]


def dsn(value):
    return value.replace("postgresql+psycopg://","postgresql://",1)


def prepare_db():
    admin = dsn(os.environ["PG_ADMIN_URL"])
    with psycopg.connect(admin,autocommit=True) as db:
        for name, template in (("invest_api_on","invest_api"),("invest_agent_on","invest_agent")):
            db.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name),sql.Identifier(template)))
        for name in ("memory_off","memory_on"):
            db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    for name in ("memory_off","memory_on"):
        with psycopg.connect(admin.rsplit("/",1)[0]+"/"+name,autocommit=True) as db:
            db.execute((ROOT/"services/memory-service/sql/schema.sql").read_text("utf-8"))


def wait_http(url, proc, name):
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError(f"{name} exited during startup")
        try:
            with httpx.Client(timeout=.8,trust_env=False) as client:
                if client.get(url).is_success:
                    return
        except httpx.HTTPError:
            pass
        time.sleep(.25)
    raise RuntimeError(f"{name} readiness timeout")


@contextmanager
def start_service(out, name, arguments, env, *, url=None, cwd=ROOT):
    with (out/(name+".log")).open("wb") as logfile:
        proc = subprocess.Popen([sys.executable,*arguments],cwd=cwd, stdout=logfile,stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0), env=env)
        try:
            if url:
                wait_http(url,proc,name)
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


class Arm:
    def __init__(self, arm, ports, env, out, gateway):
        self.arm,self.out,self.gateway = arm,out,gateway
        self.api_port,self.agent_port,self.memory_port = [str(p) for p in ports]
        self.api_url = "http://127.0.0.1:"+self.api_port
        self.api_dsn = dsn(os.environ["API_DATABASE_URL"])+("_on" if arm=="on" else "")
        self.agent_dsn = dsn(os.environ["AGENT_DATABASE_URL"])+("_on" if arm=="on" else "")
        memory_dsn = dsn(os.environ["PG_ADMIN_URL"]).rsplit("/",1)[0]+"/memory_"+arm
        self.token = os.environ["AGENT_INTERNAL_TOKEN"]
        self.env = env | {
            "API_DATABASE_URL":self.api_dsn.replace("postgresql://","postgresql+psycopg://",1),
            "AGENT_DATABASE_URL":self.agent_dsn.replace("postgresql://","postgresql+psycopg://",1),
            "DATABASE_URL":self.agent_dsn.replace("postgresql://","postgresql+psycopg://",1),
            "AGENT_INTERNAL_TOKEN":self.token,
            "MEMSVC_DATABASE_URL":memory_dsn,"MEMSVC_API_INTERNAL_TOKEN":self.token,
            "MEMSVC_API_SERVICE_URL":self.api_url,"API_SERVICE_URL":self.api_url,
            "AGENT_SERVICE_URL":"http://127.0.0.1:"+self.agent_port,
            "MEMORY_SERVICE_URL":"http://127.0.0.1:"+self.memory_port,
            "LLM_BASE_URL":gateway.url,"LLM_ENABLE_THINKING":"true" if arm=="on" else "false",
            "CONVERSATION_SUMMARY_ENABLED":"0","RUN_WORKER_ENABLED":"0",
        }

    def services(self, stack):
        st = stack.enter_context
        uv = ["-m","uvicorn"]
        loc = ["--host","127.0.0.1","--port"]
        mem_cwd = ROOT/"services/memory-service"
        script = (
            "import asyncio,sys,uvicorn; "
            "asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy()) if sys.platform=='win32' else None; "
            "uvicorn.run('memsvc.main:app',host='127.0.0.1',port=int(sys.argv[1]),loop='asyncio')"
        )
        st(start_service(self.out,self.arm+"-memory",["-c",script,self.memory_port],self.env,cwd=mem_cwd,
                         url=self.env["MEMORY_SERVICE_URL"]+"/health"))
        st(start_service(self.out,self.arm+"-agent",uv+["agent_service.main:app","--app-dir","services/agent-service",*loc,self.agent_port],
                         self.env,url=self.env["AGENT_SERVICE_URL"]+"/readyz"))
        st(start_service(self.out,self.arm+"-api",uv+["api_service.main:app","--app-dir","services/api-service",*loc,self.api_port],
                         self.env,url=self.api_url+"/readyz"))

    def worker(self, suffix="", summary=False):
        return start_service(self.out,self.arm+"-worker"+suffix,
              ["-m","agent_service.worker_main"],
              self.env | {"RUN_WORKER_ENABLED":"1","CONVERSATION_SUMMARY_ENABLED":"1" if summary else "0",
                          "PYTHONPATH":str(ROOT)+";"+str(ROOT/"services/agent-service") if os.name=="nt"
                                       else str(ROOT)+":"+str(ROOT/"services/agent-service")})

    def seed_l0(self, principal, conv, rows, remap):
        tenant,user = principal["tenant_id"],principal["user_id"]
        payload = []
        for t in rows:
            for i,m in enumerate(t["messages"]):
                at = datetime.fromisoformat(t["at"])+timedelta(microseconds=i)
                meta = json.dumps({"turn":t["turn"],"user_message_id":remap[t["messages"][0]["id"]]} if i else {})
                payload.append((remap[m["id"]],tenant,user,conv,remap[t["request_id"]],m["role"],m["content"],at,meta))
        with psycopg.connect(self.api_dsn,autocommit=True) as db, db.transaction():
            api.set_scope(db,principal)
            db.execute("INSERT INTO conversations(id,tenant_id,user_id,title) VALUES(%s,%s,%s,'Thinking A/B fixture')",(conv,tenant,user))
            with db.cursor() as c:
                c.executemany("""INSERT INTO messages(id,tenant_id,user_id,conversation_id,request_id,role,status,content,created_at,meta,submission_status)
                      VALUES(%s,%s,%s,%s,%s,%s,'done',%s,%s,%s::jsonb,'delivered')""",payload)

    def trigger(self, principal, conv, last):
        t,u = principal["tenant_id"],principal["user_id"]
        with psycopg.connect(self.agent_dsn,autocommit=True) as db, db.transaction():
            api.set_scope(db,principal)
            mid = last["messages"][1]["id"]
            db.execute("""INSERT INTO chat_runs(id,tenant_id,user_id,conversation_id,message_id,request_id,status,turn)
                           VALUES(%s,%s,%s,%s,%s,%s,'done',%s)""",(last["run_id"],t,u,conv,mid,last["request_id"],last["turn"]))
            db.execute("""INSERT INTO run_results(run_id,tenant_id,user_id,conversation_id,message_id,status,answer,turn)
                           VALUES(%s,%s,%s,%s,%s,'done',%s,%s)""",(last["run_id"],t,u,conv,mid,last["messages"][1]["content"],last["turn"]))

    def snapshot(self, principal, conv):
        with psycopg.connect(self.agent_dsn,autocommit=True,row_factory=dict_row) as db, db.transaction():
            api.set_scope(db,principal)
            cols = "segment_index,version,summary_json,search_terms,token_count"
            return list(db.execute(f"SELECT {cols} FROM conversation_summary_segments WHERE conversation_id = %s ORDER BY segment_index",(conv,)))

    def seed_l1(self, principal, conv, base, remap):
        t,u = principal["tenant_id"],principal["user_id"]
        # Get canonical timestamp representation and pairing, just as the actual tools do.
        client = HistoryClient(self.api_url,self.token,timeout=8)
        fetched = client.fetch_rows(tenant_id=t,user_id=u,conversation_id=conv)
        if not fetched.complete:
            raise RuntimeError("incomplete seeded L0")
        parts = {p.index:p for p in partition(complete_turns(fetched.rows))}
        if len(parts)!=10:
            raise RuntimeError("seeded L0 did not preserve 100 complete turns")
        records = []
        for r in base:
            p = parts[r["segment_index"]]
            items = [{"category":i["category"],"kind":i["kind"],"text":i["text"],
                      "source_message_ids":[remap[str(m)] for m in i["source_message_ids"]]}
                     for i in r["summary_json"]["items"]]
            records.append((t,u,conv,p.index,r["version"],p.fingerprint,p.turns[0]["turn"],p.turns[-1]["turn"],
                            p.ids[0],p.ids[-1],p.ids,len(p.ids),json.dumps({"items":items},ensure_ascii=False),
                            r["search_terms"],r["token_count"]))
        with psycopg.connect(self.agent_dsn,autocommit=True) as db, db.transaction():
            api.set_scope(db,principal)
            with db.cursor() as c:
                c.executemany("""INSERT INTO conversation_summary_segments(tenant_id,user_id,conversation_id,
                   segment_index,version,source_digest,start_turn,end_turn,start_message_id,end_message_id,source_message_ids,
                   source_message_count,summary_json,search_terms,token_count)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::uuid[],%s,%s::jsonb,%s::text[],%s)""",records)

    async def generate_l1(self, rows):
        conv = str(uuid4())
        async with httpx.AsyncClient(base_url=self.api_url+"/api/v1/",trust_env=False,timeout=90) as client:
            principal = {}
            await api.register(client,principal)
        remap = {i:i for t in rows for i in (t["request_id"],*(m["id"] for m in t["messages"]))}
        self.seed_l0(principal,conv,rows,remap)
        self.trigger(principal,conv,rows[-1])
        for i in range(180):
            base = self.snapshot(principal,conv)
            if i%10==0:
                print("OFF_L1",len(base),flush=True)
            if len(base)==10:
                return base
            await asyncio.sleep(1)
        raise RuntimeError(f"OFF L1 fixture incomplete: {len(base)}/10")

    async def run_case(self, key, repeat, question, rows, base, remap):
        conv = str(uuid5(NAMESPACE_OID,f"thinking-ab:conversation:{key}:{repeat}"))
        result = dict(case_id=key,repetition=repeat,arm=self.arm,actual_model=self.env["LLM_MODEL"],
                      transport="real HTTP API SSE to Agent Worker",id_map=remap)
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(base_url=self.api_url+"/api/v1/",trust_env=False,timeout=210) as client:
                principal = {}
                await api.register(client,principal)
                await asyncio.to_thread(self.seed_l0,principal,conv,rows,remap)
                await asyncio.to_thread(self.seed_l1,principal,conv,base,remap)
                row = dict(principal,question=question,conversation_id=conv)
                started = time.monotonic()
                with self.gateway.activate(key,repeat,self.arm,question=question):
                    await api.stream_chat(client,row,{"message":question,"conversation_id":conv,
                                                        "client_request_id":str(uuid4())},True,capture_memory=True)
                    with psycopg.connect(self.agent_dsn,autocommit=True,row_factory=dict_row,
                                  options="-c default_transaction_read_only=on") as conn:
                        for _ in range(60):
                            if api.snapshot(conn,row):
                                break
                            await asyncio.sleep(.5)
            result.update(answer=row.get("delivered_answer",row.get("answer","")),
                          run_status=row.get("run_status"),status=row.get("status"),usage=row.get("usage"),
                          tool_calls=[{k:t.get(k) for k in ("tool","status","error_code","latency_ms")} for t in row.get("tool_calls",[])],
                          llm_calls=[{k:t.get(k) for k in ("model","prompt_tokens","completion_tokens","reasoning_tokens","latency_ms","status")}
                                     for t in row.get("llm_calls",[])],failure_reason=row.get("error_code"))
        except Exception as e:
            # Avoid exception strings here: diagnostics must never capture configured headers/keys.
            result.update(status="error",failure_reason=type(e).__name__)
        result["elapsed_ms"] = round((time.monotonic()-started)*1000)
        with (self.out/"http-runs.jsonl").open("a",encoding="utf-8") as log:
            log.write(json.dumps(result,ensure_ascii=False,default=str)+"\n")
        print(key,repeat,self.arm,result.get("status"),result.get("run_status"),result["elapsed_ms"],flush=True)


async def pairs(arms, batch, rows, base):
    async def pair(ordering, key, repeat, q):
        remap = {i:str(uuid5(NAMESPACE_OID,f"thinking-ab:{key}:{repeat}:{i}")) for t in rows
                 for i in (t["request_id"],*(m["id"] for m in t["messages"]))}
        first,second = (arms if ordering%2==0 else arms[::-1])
        async def spaced():
            await asyncio.sleep(.2)
            await second.run_case(key,repeat,q,rows,base,remap)
        await asyncio.gather(first.run_case(key,repeat,q,rows,base,remap),spaced())
    for offset in range(0,len(batch),3):
        group = batch[offset:offset+3]
        assert len({key for key,_,_ in group}) == len(group)
        await asyncio.gather(*(pair(offset+i,*case) for i,case in enumerate(group)))


def archived_l1(path, rows, model):
    raw = json.loads(path.read_text("utf8"))
    if raw["metadata"].get("mode")!="live" or raw["metadata"].get("actual_model")!=model:
        raise ValueError("frozen L1 must come from the real configured model")
    refs = raw["refs"]
    canonical = []
    for t in rows:
        user,assistant = t["messages"]
        for msg in t["messages"]:
            actual = refs[msg["id"]]
            if any(actual[k]!=v for k,v in (("turn",t["turn"]),("role",msg["role"]),("content",msg["content"]))):
                raise ValueError("frozen L1 fixture refs differ")
        canonical.append(dict(turn=t["turn"],message_id=assistant["id"],user_message_id=user["id"],
                              request_id=t["request_id"],question=user["content"],answer=assistant["content"],created_at=t["at"]))
    parts = {p.index:p for p in partition(canonical)}
    valid = []
    seen = set()
    for r in raw["segments"]:
        i = r["segment_index"]
        if i in seen or i not in parts or set(r["source_message_ids"])!=set(parts[i].ids):
            raise ValueError("frozen L1 segment provenance mismatch")
        seen.add(i)
        summary = Summary.model_validate(r["summary_json"]).model_dump(mode="json")
        if any(not set(item["source_message_ids"])<=set(parts[i].ids) for item in summary["items"]):
            raise ValueError("frozen L1 item provenance mismatch")
        valid.append(dict(segment_index=i,version=1,summary_json=summary,
                          search_terms=segment_terms(parts[i],summary),token_count=len(encode(summary).encode())))
    if seen!=set(parts):
        raise ValueError("frozen L1 does not preserve all ten segments")
    return valid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--env-file",required=True,type=Path)
    parser.add_argument("--memory-env",required=True,type=Path)
    parser.add_argument("--pg-bin",required=True,type=Path)
    parser.add_argument("--focus-repeats",type=int,default=3)
    parser.add_argument("--frozen-l1",type=Path,help="Provenance-verified local authentic L1 from prior real collection")
    arg = parser.parse_args()
    arg.out.mkdir(parents=True,exist_ok=False)
    cfg = dotenv_subset(arg.env_file,("LLM_","MODEL_MAX_ATTEMPTS"))
    mem = dotenv_subset(arg.memory_env,("MEMSVC_EMBEDDING_","MEMSVC_EMBED_","MEMSVC_LLM_"))
    if not all(cfg.get(k) for k in ("LLM_MODEL","LLM_BASE_URL","LLM_API_KEY")):
        raise ValueError("missing configured real LLM")
    if not all(mem.get(k) for k in ("MEMSVC_EMBEDDING_API_KEY","MEMSVC_EMBEDDING_BASE_URL")):
        raise ValueError("missing configured real Memory Service embedding")
    host = urlparse(cfg["LLM_BASE_URL"]).hostname
    rows = [json.loads(x) for x in (FIXTURE/"dialogue.jsonl").read_text("utf8").splitlines()]
    questions = {x["steps"][0]["input"]["id"]:x["steps"][0]["input"]["question"]
                 for x in map(json.loads,(FIXTURE/"cases.jsonl").read_text("utf8").splitlines())}
    fixture_sha = {name:hashlib.sha256((FIXTURE/name).read_bytes()).hexdigest() for name in ("dialogue.jsonl","cases.jsonl")}
    batch = [(key,1,q) for key,q in questions.items()]+[("N01",1,"请把 2、4、8 加起来，只输出答案。")]
    batch += [(key,r,questions[key]) for r in range(2,2+arg.focus_repeats) for key in FOCUS]
    env = os.environ | cfg | mem | LOCKED | {
            "APP_ENV":"dev","APP_SECRET":secrets.token_hex(32),"NACOS_ENABLED":"0","PYTHONUTF8":"1",
            "MEMSVC_DREAM_ENABLED":"0","LOG_LEVEL":"INFO","LLM_API_KEY":secrets.token_hex(20),
    }
    with disposable_db(arg.pg_bin), ExitStack() as stack:
        prepare_db()
        # Both Memory Service instances are real and use separate synthetic DBs/tenants.
        ports = free_ports(6)
        arms = []
        for i,arm in enumerate(("off","on")):
            gw = stack.enter_context(Gateway(cfg["LLM_BASE_URL"],cfg["LLM_API_KEY"],cfg["LLM_MODEL"],arg.out/f"gateway-{arm}.jsonl"))
            instance = Arm(arm,ports[i*3:i*3+3],env,arg.out,gw)
            instance.services(stack)
            arms.append(instance)
        print("SERVICES_READY",flush=True)
        if arg.frozen_l1:
            base = archived_l1(arg.frozen_l1,rows,cfg["LLM_MODEL"])
        else:
            with arms[0].worker("-fixture",summary=True):
                base = asyncio.run(arms[0].generate_l1(rows))
        (arg.out/"offline-l1.json").write_text(json.dumps(base,ensure_ascii=False,default=str,indent=2),"utf8")
        manifest = {"model":cfg["LLM_MODEL"],"provider_host":host,"locked":LOCKED,"matched_l1":len(base),
                    "cases_per_arm":len(batch),"main_questions":len(questions),"focus_extra_repeats":arg.focus_repeats,
                    "fixture_sha256":fixture_sha,"l1_source":"archived_real_same_model" if arg.frozen_l1 else "new_real_off_worker",
                    "l1_original_collection_sha256":hashlib.sha256(arg.frozen_l1.read_bytes()).hexdigest() if arg.frozen_l1 else None,
                    "l1_sha256":hashlib.sha256((arg.out/"offline-l1.json").read_bytes()).hexdigest(),
                    "arms":[{"arm":x.arm,"thinking":x.arm=="on"} for x in arms]}
        (arg.out/"run-manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),"utf8")
        for arm in arms:
            stack.enter_context(arm.worker())
        asyncio.run(pairs(arms,batch,rows,base))


if __name__=="__main__":
    main()

"""Run investment_capability_v1 native paired collection on isolated real Windows services.

No production configuration is written and no judge calls are made by this launcher.
The only non-native orchestration bypasses the Qwen answer-model pin to honor the DeepSeek rerun; the original CASES and both native collectors stay unchanged.
Configuration is allowlisted; treatment has real Memory Service, unlike archived
REQ-EVAL-021. The unchanged plain baseline remains in-process and Tavily only.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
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
from uuid import uuid4

import httpx
import psycopg

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"services/agent-service")]
from agent_eval.adapters import api
from agent_eval.answer.capability import CASES, RUBRIC, baseline
from agent_eval.__main__ import collect, read
from agent_service.core.config import get_settings
from agent_eval.memory.summary_pg import disposable_db

LOCKED = {"LLM_MODEL":"deepseek/deepseek-v4.1-flash-1214","LLM_TEMPERATURE":"0.2","LLM_MAX_TOKENS":"8192",
          "LLM_ENABLE_THINKING":"false","CHAT_TIMEOUT_SECONDS":"180","MAX_STEPS":"3",
          "CHAT_MAX_TOOLS":"8","TOOL_MAX_CALLS_PER_TURN":"0","TOOL_MAX_CALLS_PER_RUN":"0"}

def dotenv(path):
    result={}
    for line in path.read_text("utf-8-sig").splitlines():
        k,sep,v=line.strip().partition("=")
        if sep and k.strip() and not k.startswith("#"):
            result[k.strip()]=v.strip().strip("\"'")
    return result

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def dsn(s):
    return s.replace("postgresql+psycopg://","postgresql://",1)

def free_ports(n):
    with ExitStack() as st:
        sockets=[st.enter_context(socket.socket()) for _ in range(n)]
        for s in sockets:
            s.bind(("127.0.0.1",0))
        return [str(s.getsockname()[1]) for s in sockets]

@contextmanager
def spawn(out,name,args,env,*,health=None):
    with (out/(name+".log")).open("wb") as log:
        proc=subprocess.Popen([sys.executable,*args],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),env=env)
        try:
            if health:
                with httpx.Client(timeout=.9,trust_env=False) as c:
                    for _ in range(120):
                        if proc.poll() is not None:
                            raise RuntimeError(f"{name} stopped during startup")
                        try:
                            if c.get(health).is_success:
                                print("READY",name,flush=True)
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(.25)
                    else:
                        raise RuntimeError(f"{name} readiness timeout")
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)

def source_shards(out,n,*,resume=False):
    lines=CASES.read_text("utf-8-sig").splitlines()
    rows=[json.loads(x) for x in lines if x.strip()]
    ids=[r.get("case_id",r.get("id")) for r in rows]
    if len(ids)!=48 or len(set(ids))!=48 or None in ids:
        raise ValueError("canonical capability suite must have 48 separate cases")
    pairs=[(line,json.loads(line)) for line in lines if line.strip()]
    if resume:
        pairs=[(line,row) for line,row in pairs if row.get('case_id',row.get('id')).startswith(('IC-B','IC-C'))]
        if len(pairs)!=32:
            raise ValueError('resume requires exactly 32 B/C cases')
    shards=[]
    for i in range(n):
        p=out/f"case-shard-{i+1}.jsonl"
        p.write_text("".join(line+"\n" for line,_ in pairs[i::n]),"utf8")
        shards.append(p)
    return ids,shards

async def paired(out,cases,*,baseline_driver=baseline):
    if get_settings().llm_model != LOCKED["LLM_MODEL"]:
        raise ValueError("worker and plain baseline must use the exact selected DeepSeek route")
    async with asyncio.TaskGroup() as jobs:
        for arm, driver in (("agent",None),("baseline",baseline_driver)):
            args=argparse.Namespace(suite="answer",format="native",cases=cases,frozen=None,out=out/arm)
            jobs.create_task(collect(args,driver=driver))

async def collect_shards(out,shards,*,shared_calc=False):
    driver=baseline
    if shared_calc:
        from shared_baseline import baseline_with_calculator
        by_q = {c["steps"][0]["input"]["question"]: c["id"] for c in read(CASES)}
        if len(by_q) != 48:
            raise RuntimeError("shared baseline requires unique question identity")
        async def driver(inputs):
            item, = inputs
            async for row in baseline_with_calculator(inputs, by_q[item["question"]],
                                                       out/"baseline-tool-exposure.jsonl"):
                yield row
    async with asyncio.TaskGroup() as group:
        for i,casefile in enumerate(shards):
            async def run(i,casefile):
                await paired(out/f"shard-{i+1}",cases=casefile,baseline_driver=driver)
                print("SHARD_COMPLETE",i+1,flush=True)
            group.create_task(run(i,casefile))

def merge(out, n, ids, revision, frozen_a=None):
    ordered=[]
    official=out/"live"
    official.mkdir()
    for arm in ("agent","baseline"):
        cases={}
        records={}
        parts=[]
        for i in range(n):
            origin=out/f"shard-{i+1}"/arm
            r=json.loads((origin/"run.json").read_text("utf8"))
            for name,h in r["files"].items():
                if sha(origin/name)!=h:
                    raise ValueError(f"shard hash mismatch: {i+1}/{arm}/{name}")
            parts.append({"shard":i+1,"run_id":r["id"],"files":r["files"]})
            for line in (origin/"cases.jsonl").read_text("utf8").splitlines():
                row=json.loads(line); cid=row["id"]
                if cid in cases: raise ValueError("duplicate case")
                cases[cid]=line
            for line in (origin/"observations.jsonl").read_text("utf8").splitlines():
                row=json.loads(line); cid=row["case"]
                if cid in records or row["step"]!=0: raise ValueError("duplicate or noninitial observation")
                records[cid]=line
        frozen=None
        if frozen_a is not None:
            origin=frozen_a/"live"/arm
            run=json.loads((origin/"run.json").read_text("utf8"))
            if run["revision"]!=revision:
                raise ValueError("frozen parent revision differs")
            for name in ("cases.jsonl","observations.jsonl"):
                if sha(origin/name)!=run["files"][name]:
                    raise ValueError("frozen parent manifest mismatch")
            for name, field, dest in (("cases.jsonl","id",cases),("observations.jsonl","case",records)):
                for line in (origin/name).read_text("utf8").splitlines():
                    row=json.loads(line); cid=row[field]
                    if cid.startswith("IC-A"):
                        if cid in dest or (field=="case" and row.get("status")!="done"):
                            raise ValueError(f"unexpected frozen A record: {cid}, status={row.get('status')}")
                        dest[cid]=line
            frozen={"parent_id":run["id"],"files":run["files"],"reused":"A01-A16",
                    "initial_source_outage":"Tavily 432; no previous B/C observation reused"}
        if cases.keys()!=set(ids) or records.keys()!=set(ids):
            raise ValueError(f"unmatched case coverage for {arm}")
        result=official/arm
        result.mkdir()
        for filename,data in (("cases.jsonl",cases),("observations.jsonl",records)):
            (result/filename).write_text("".join(data[key]+"\n" for key in ids),"utf8")
        r={"id":uuid4().hex,"schema":1,"created":str(datetime.now(timezone.utc)),
           "python":sys.version.split()[0],"revision":revision,"dirty":False,
           "source":"api","pack":"investment","eval":"answer","shard_manifests":parts,
           "files":{name:sha(result/name) for name in ("cases.jsonl","observations.jsonl")}}
        if frozen is not None:
            r["frozen_A"]=frozen
        (result/"run.json").write_text(json.dumps(r,ensure_ascii=False)+"\n","utf8")
        ordered.append(r["files"]["cases.jsonl"])
    if ordered[0]!=ordered[1]:
        raise ValueError("merged arm case snapshots differ")
    print("MERGED 48 pairs",official,flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--env-file",required=True,type=Path)
    parser.add_argument("--memory-env",required=True,type=Path)
    parser.add_argument("--pg-bin",required=True,type=Path)
    parser.add_argument("--shards",type=int,choices=(1,2,3),default=3)

    parser.add_argument("--shared-calculator",action="store_true",help="expose the identical production local calculator to both arms; SEC stays off")
    parser.add_argument("--confirm-live",action="store_true",help="acknowledge real provider usage")
    arg=parser.parse_args()
    if not arg.confirm_live: parser.error("live provider usage requires --confirm-live")
    rootenv=dotenv(arg.env_file)
    menv=dotenv(arg.memory_env)
    deepseek={k:rootenv.get(k) for k in ("LLM_MODEL","LLM_BASE_URL","LLM_API_KEY")}
    if deepseek["LLM_MODEL"]!=LOCKED["LLM_MODEL"] or not all(deepseek.values()):
        raise ValueError("exact configured DeepSeek route absent")
    if not rootenv.get("TAVILY_API_KEY"):
        raise ValueError("configured Tavily credential absent")
    if not menv.get("MEMSVC_EMBEDDING_API_KEY"):
        raise ValueError("configured Memory Service embedding absent")
    if (url:=urlparse(deepseek["LLM_BASE_URL"])).scheme!="https" or not url.hostname:
        raise ValueError("invalid configured DeepSeek HTTPS route")
    arg.out.mkdir(parents=True,exist_ok=False)
    ids,shards=source_shards(arg.out,arg.shards,resume=False)
    revision=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    dirty=bool(subprocess.check_output(["git","status","--porcelain","--untracked-files=no"],cwd=ROOT,text=True).strip())
    if dirty:
        raise RuntimeError("benchmark requires clean tracked product source")
    (arg.out/"protocol.json").write_text(json.dumps({"revision":revision,"locked":LOCKED,
        "experiment_run":uuid4().hex,"collection_kind":"real_live","tool_comparison":"standard_product_vs_tavily_only","shared_calc":arg.shared_calculator,"external_operations":{"agent":{"web_search":"tavily"},"baseline":{"web_search":"tavily"}},"tools_observation":"data-tool-exposure.jsonl","provider_host":url.hostname,"context_window":int(rootenv.get("LLM_CONTEXT_SIZE","131072")),
        "compression_threshold":float(rootenv.get("CONTEXT_COMPRESSION_THRESHOLD","0.90")),"model_timeouts":{"per_call":rootenv.get("LLM_TIMEOUT_SECONDS","60"),"judge":90},
        "memory":"treatment live, baseline plain","web_service":"native Tavily","question_count":48,
        "prior_source_outage":"Tavily 432; rerun B/C only with replaced Tavily credential; preserve A" if False else None,
        "gold_sha256":sha(CASES),"rubric_sha256":sha(RUBRIC),"shards":arg.shards,
        "difference_from_history":"real Memory Service enabled on treatment; current main; no causal estimate"},
        ensure_ascii=False,indent=2)+"\n","utf8")
    with disposable_db(arg.pg_bin), ExitStack() as stack:
        admin=dsn(os.environ["PG_ADMIN_URL"])
        with psycopg.connect(admin,autocommit=True) as db:
            db.execute("CREATE DATABASE memory")
        memory_dsn=admin.rsplit("/",1)[0]+"/memory"
        with psycopg.connect(memory_dsn,autocommit=True) as db:
            db.execute((ROOT/"services/memory-service/sql/schema.sql").read_text("utf8"))
        api_port,agent_port,memory_port=free_ports(3)
        api_url="http://127.0.0.1:"+api_port
        agent_url="http://127.0.0.1:"+agent_port
        memory_url="http://127.0.0.1:"+memory_port
        local = {k:v for k,v in menv.items() if k.startswith(("MEMSVC_EMBEDDING_","MEMSVC_EMBED_"))}
        local |= {k:rootenv[k] for k in ("LLM_TIMEOUT_SECONDS","MODEL_MAX_ATTEMPTS") if rootenv.get(k)}
        local |= {f"MEMSVC_{k}":v for k,v in deepseek.items()}
        local |= deepseek | LOCKED | {
                "LLM_CONTEXT_SIZE":rootenv.get("LLM_CONTEXT_SIZE","131072"),
                "CONTEXT_COMPRESSION_THRESHOLD":rootenv.get("CONTEXT_COMPRESSION_THRESHOLD","0.90"),
                "CAP_HISTORY_TRACE":str(arg.out/"history-tool-trace.jsonl"),"TAVILY_API_KEY":rootenv["TAVILY_API_KEY"],"APP_ENV":"dev",
                "APP_SECRET":secrets.token_hex(32),"PYTHONPATH":os.pathsep.join((str(ROOT),str(ROOT/"services/agent-service"),
                    str(ROOT/"services/memory-service"))),"PYTHONUTF8":"1","LOG_LEVEL":"INFO","NACOS_ENABLED":"0",
                "MEMORY_SERVICE_URL":memory_url,"AGENT_SERVICE_URL":agent_url,"API_SERVICE_URL":api_url,
                "MEMSVC_API_SERVICE_URL":api_url,"MEMSVC_API_INTERNAL_TOKEN":os.environ["AGENT_INTERNAL_TOKEN"],
                "MEMSVC_DATABASE_URL":memory_dsn,"MEMSVC_DREAM_ENABLED":"0","CONVERSATION_SUMMARY_ENABLED":"1",
                "SKILL_CONTEXT_ENABLED":"1","RUN_WORKER_ENABLED":"0",
                "CAP_SHARED_CALC":"1" if arg.shared_calculator else "0",
                "FINANCE_CALCULATOR_ENABLED":"1" if arg.shared_calculator else "0",
                "SEC_EDGAR_USER_AGENT":"",
                "DATABASE_URL":os.environ["AGENT_DATABASE_URL"],
        }
        os.environ.update(local)
        env=dict(os.environ)
        mp_script=("import asyncio,sys,uvicorn;"
             "asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy()) if sys.platform=='win32' else None;"
             "uvicorn.run('memsvc.main:app',host='127.0.0.1',port=int(sys.argv[1]),loop='asyncio')")
        stack.enter_context(spawn(arg.out,"memory",["-c",mp_script,memory_port],env,health=memory_url+"/health"))
        for name,port,url,mod in (("agent",agent_port,agent_url,"agent_service"),("api",api_port,api_url,"api_service")):
            stack.enter_context(spawn(arg.out,name,["-m","uvicorn",mod+".main:app","--app-dir",
                              "services/"+name+"-service","--host","127.0.0.1","--port",port],
                              env,health=url+"/readyz"))
        stack.enter_context(spawn(arg.out,"worker",[str(ROOT/"experiments/harness-evidence-v1/worker_observe.py")],
                                  env | {"RUN_WORKER_ENABLED":"1"}))
        api.API=api_url+"/api/v1/"
        api.local_agent_db=lambda: psycopg.connect(dsn(os.environ["AGENT_DATABASE_URL"]),autocommit=True,
            options="-c default_transaction_read_only=on -c timezone=Asia/Shanghai -c statement_timeout=5000")
        from quota_guard import SearchQuotaExhausted, guard_collection
        try:
            asyncio.run(guard_collection(
                collect_shards(arg.out,shards,shared_calc=arg.shared_calculator),
                arg.out/"worker.log",
            ))
        except SearchQuotaExhausted:
            manifest_path = arg.out/"protocol.json"
            aborted = json.loads(manifest_path.read_text("utf8"))
            aborted.update(live_collection_complete=False, interruption="tavily_plan_http_432")
            manifest_path.write_text(json.dumps(aborted, ensure_ascii=False, indent=2)+"\n","utf8")
            raise
    merge(arg.out,arg.shards,ids,revision,None)
    exposure = arg.out/"data-tool-exposure.jsonl"
    observed = [json.loads(line) for line in exposure.read_text("utf8").splitlines()]
    if len({r["run_id"] for r in observed if r["run_id"]}) != 48 or any(
            r["external_operations"] != {"web_search":"tavily"} for r in observed):
        raise RuntimeError("tool exposure was not observed as expected on 48 treatment runs")
    p = arg.out/"protocol.json"
    protocol = json.loads(p.read_text("utf8"))
    protocol["tools_observation_sha256"] = sha(exposure)
    if arg.shared_calculator:
        from tool_policy import CALC
        path = arg.out/"baseline-tool-exposure.jsonl"
        baseline_rows = [json.loads(line) for line in path.read_text("utf8").splitlines()]
        if len(baseline_rows) != 48 or {r["case_id"] for r in baseline_rows} != set(ids):
            raise RuntimeError("shared calculator baseline exposure did not cover every question")
        entries = [*observed,*baseline_rows]
        if any(r["external_operations"] != {"web_search":"tavily"}
               or r["native_calculator"] is not True or CALC not in r["function_names"] for r in entries):
            raise RuntimeError("shared operation exposure differs")
        serialized = {json.dumps(r["shared_operation_sha256"],sort_keys=True) for r in entries}
        if len(serialized) != 1 or set(json.loads(next(iter(serialized)))) != {"web_search",CALC}:
            raise RuntimeError("tool definition hashes differ across arms")
        protocol["shared_operation_sha256"] = json.loads(next(iter(serialized)))
        protocol["baseline_tools_observation_sha256"] = sha(path)
    protocol["live_collection_complete"] = True
    protocol["live_observation_sha256"] = {a: sha(arg.out/"live"/a/"observations.jsonl")
                                           for a in ("agent","baseline")}
    p.write_text(json.dumps(protocol,ensure_ascii=False,indent=2)+"\n","utf8")

if __name__=="__main__":
    main()

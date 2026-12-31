from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Thread
import gzip
import socket
import sqlite3
import time
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
import uvicorn
from opentelemetry.exporter.otlp.proto.http import Compression
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest, ExportTraceServiceResponse
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode

from app.config import Config
from app.main import create_app
from app.store import TraceStore

PROTO={"Content-Type":"application/x-protobuf"}
TRACE="753f483235d0dfe7194614288dcc7a1c"
ROOT="67a2ab365e714cd9"
CHILD="b086174e058b5871"
HOST="http://127.0.0.1:4318"
T=1_760_000_000_000_000_001

def add_attr(obj,key,value):
    attr=obj.attributes.add()
    attr.key=key
    if type(value) is bool:
        attr.value.bool_value=value
    elif type(value) is int:
        attr.value.int_value=value
    else:
        attr.value.string_value=value

def fixture(segments):
    req=ExportTraceServiceRequest()
    for service,scope,rows in segments:
        r=req.resource_spans.add()
        add_attr(r.resource,"service.name",service)
        add_attr(r.resource,"credentials","dont-store-this")
        s=r.scope_spans.add()
        s.scope.name=scope
        for row in rows:
            span=s.spans.add()
            span.trace_id=bytes.fromhex(row.get("trace",TRACE))
            span.span_id=bytes.fromhex(row.get("id",ROOT))
            if row.get("parent"): span.parent_span_id=bytes.fromhex(row["parent"])
            span.name=row.get("raw_name","untrusted model conversation payload")
            span.start_time_unix_nano=row.get("start",T)
            span.end_time_unix_nano=row.get("end",T+1234)
            span.status.code=row.get("status",1)
            span.status.message="never render this status detail"
            for k,v in row.get("attributes",{}).items(): add_attr(span,k,v)
            label=span.events.add()
            label.name="exception"
            label.time_unix_nano=row.get("start",T)
            add_attr(label,"exception.type","ValueError")
            add_attr(label,"exception.message","never write this exception message")
    return req.SerializeToString()

def loopback(app,peer="127.0.0.1"):
    async def with_peer(scope,receive,send):
        if scope["type"]=="http":
            scope={**scope,"client":(peer,50500)}
        await app(scope,receive,send)
    return with_peer

def post(http,rows,service="invest-test",scope="agentscope",headers=None):
    response=http.post("/v1/traces",content=fixture([(service,scope,rows)]),headers=headers or PROTO)
    assert response.status_code==200,response.text
    return ExportTraceServiceResponse.FromString(response.content)

def config(tmp_path,**kw):
    return replace(Config(db=tmp_path/"traces.db",retention_days=14),**kw)

def current():
    return time.time_ns()-3600*10**9

def test_child_first_duplicate_stale_late_and_restart(tmp_path):
    cfg=config(tmp_path)
    at=current()
    ids={k:str(uuid.uuid4()) for k in ("run_id","conversation_id","message_id","user_id")}
    child={"id":CHILD,"parent":ROOT,"start":at+101,"end":at+300,"status":2,
           "attributes":{"gen_ai.operation.name":"execute_tool","gen_ai.tool.name":"read_fixture","invest.tool_kind":"local"}}
    parent={"start":at,"end":at+500,"attributes":{**{"invest."+k:v for k,v in ids.items()},
               "gen_ai.operation.name":"invoke_agent","gen_ai.agent.name":"invest_chat","invest.question_label":"财报 / 营收"}}
    with TestClient(loopback(create_app(cfg)),base_url=HOST) as http:
        post(http,[child])
        assert http.get("/api/traces").json()["items"][0]["root_span_id"] is None
        post(http,[parent,child])
        post(http,[child,dict(child,end=at+200,status=1)]) # stale duplicate must not roll back
        assert http.get("/api/traces").json()["items"][0]["span_count"]==2
        for key in ("run_id","conversation_id","message_id"):
            assert http.get("/api/traces",params={key:ids[key]}).json()["total"]==1
        assert http.get("/api/traces",params={"question_label":"营收"}).json()["total"]==1
        assert http.get("/api/traces",params={"question_label":"估值"}).json()["total"]==0
        detail=http.get("/api/traces/"+TRACE).json()
        assert detail["trace"]["root_span_id"]==ROOT and detail["trace"]["status"]=="ok"
        assert detail["trace"]["span_count"]==2
        assert detail["trace"]["user_id"]!=ids["user_id"]
        assert detail["trace"]["question_label"]=="财报 / 营收"
        assert detail["spans"][1]["parent_span_id"]==ROOT
        assert detail["spans"][1]["status"]=="error"
        assert detail["spans"][1]["duration_ms"]==199/1e6
        late={"id":"311efd27a61b019d","parent":ROOT,"start":at+501,"end":at+550}
        post(http,[late])
        assert http.get("/api/traces/"+TRACE).json()["trace"]["duration_ms"]==550/1e6
        assert http.get("/api/stats").json()["success"]==1
    assert sqlite3.connect(cfg.db).execute("pragma journal_mode").fetchone()==("wal",)
    with TestClient(loopback(create_app(cfg)),base_url=HOST) as http:
        assert http.get("/api/traces/"+TRACE).json()["trace"]["span_count"]==3
        assert http.delete("/api/traces/"+TRACE).status_code==204
        assert http.get("/api/traces/"+TRACE).status_code==404
        assert http.get("/api/stats").json()["total"]==0
    assert sqlite3.connect(cfg.db).execute("select count(*) from spans").fetchone()==(0,)

def test_resource_scope_batch_and_detail_bounds(tmp_path):
    cfg=config(tmp_path,max_batch_spans=3,max_stored_spans_per_trace=3,max_detail_spans=2)
    at=current()
    rows=[{"id":f"{n:016x}","start":at+n,"end":at+n+10,
           "attributes":{"gen_ai.operation.name":"chat","gen_ai.usage.input_tokens":n}} for n in range(1,6)]
    with TestClient(loopback(create_app(cfg)),base_url=HOST) as http:
        packet=fixture([("svc1","scope-one",rows[:2]),("svc2","scope-two",rows[2:])])
        initial=http.post("/v1/traces",content=packet,headers=PROTO)
        assert ExportTraceServiceResponse.FromString(initial.content).partial_success.rejected_spans==2
        later=post(http,rows[3:])
        assert later.partial_success.rejected_spans==2
        d=http.get("/api/traces/"+TRACE).json()
        assert d["truncated"] and d["trace"]["span_count"]==3 and len(d["spans"])==2
        assert d["spans"][0]["scope"]["name"]=="scope-one"

def test_receiver_rejects_secrets_disguised_contents(tmp_path):
    cfg=config(tmp_path)
    at=current()
    original="sk-proj-1234_private_example_key"
    data={"start":at,"end":at+200,"raw_name":"user raw trace text "+original,
          "attributes":{"gen_ai.operation.name":"execute_tool","gen_ai.tool.name":"mcp__aktools__get_data",
                        "gen_ai.request.model":original,"gen_ai.input_messages":"raw hidden system prompt",
                        "invest.question_label":"财报 / private raw label",
                        "invest.tool_args_summary":'{"chars":4,"interface":"stock_hist","symbol":"000001","api_key":"private raw tool result"}',
                        "invest.user_id":"private user@email.invalid"}}
    with TestClient(loopback(create_app(cfg)),base_url=HOST) as http:
        post(http,[data],service=original,scope=original)
        result=http.get("/api/traces/"+TRACE)
        for secret in (original,"hidden system prompt","private raw","email.invalid","never write","never render","dont-store-this"):
            assert secret not in result.text
        span,=result.json()["spans"]
        assert span["events"][0]["attributes"]=={"exception.type":"ValueError"}
        assert span["attributes"]["invest.tool_args_summary"]=='{"chars":4,"interface":"stock_hist","symbol":"000001"}'
        assert "gen_ai.usage.input_tokens" not in span["attributes"]
    with sqlite3.connect(cfg.db) as conn:
        dump=" ".join(conn.iterdump())
        assert all(x not in dump for x in (original,"hidden system prompt","private raw","never write"))

def test_conflicting_run_ids_not_merged(tmp_path):
    cfg=config(tmp_path)
    at=current()
    a,b=str(uuid.uuid4()),str(uuid.uuid4())
    def row(id,run):
        return {"id":id,"start":at,"end":at+100,"attributes":{"invest.run_id":run}}
    with TestClient(loopback(create_app(cfg)),base_url=HOST) as http:
        assert post(http,[row(ROOT,a),row(CHILD,b)]).partial_success.rejected_spans==2
        assert http.get("/api/traces").json()["total"]==0
        post(http,[row(ROOT,a)])
        assert post(http,[row(CHILD,b)]).partial_success.rejected_spans==1
        assert http.get("/api/traces/"+TRACE).json()["trace"]["run_id"]==a

def test_bad_protobuf_and_body_caps(tmp_path):
    cfg=config(tmp_path,body_bytes=300,compressed_bytes=300)
    with TestClient(loopback(create_app(cfg)),base_url=HOST) as http:
        q="/v1/traces"
        assert http.post(q,content=b"{json}",headers={"Content-Type":"application/json"}).status_code==415
        assert http.post(q,content=b"\xff",headers=PROTO).status_code==400
        assert http.post(q,content=b"X"*301,headers=PROTO).status_code==413
        def chunks():
            yield b"X"*190
            yield b"X"*190
        assert http.post(q,content=chunks(),headers=PROTO).status_code==413
        assert http.post(q,content=gzip.compress(b"X"*900),headers={**PROTO,"Content-Encoding":"gzip"}).status_code==413
        assert http.post(q,content=b"bad",headers={**PROTO,"Content-Encoding":"gzip"}).status_code==400
        assert http.post(q,content=gzip.compress(b"")+gzip.compress(b""),headers={**PROTO,"Content-Encoding":"gzip"}).status_code==400
        response=http.post(q,content=gzip.compress(b""),headers={**PROTO,"Content-Encoding":"gzip"})
        assert response.status_code==200 and response.headers["content-type"]=="application/x-protobuf"

def test_origin_host_and_query_bounds(tmp_path):
    app=create_app(config(tmp_path))
    with TestClient(loopback(app),base_url=HOST) as http:
        assert http.get("/health").status_code==200
        assert http.get("/health",headers={"Host":"attacker.test:4318"}).status_code==403
        assert http.get("/health",headers={"Origin":"http://127.0.0.1:5173"}).status_code==200
        assert http.get("/health",headers={"Origin":"https://attacker.test"}).status_code==403
        assert http.delete("/api/traces/"+TRACE,headers={"Origin":"null"}).status_code==403
        assert http.post("/v1/traces",content=b"",headers={**PROTO,"Sec-Fetch-Site":"cross-site"}).status_code==403
        query="/api/traces"
        assert http.get(query,params={"page":5001}).status_code==422
        assert http.get(query,params={"page":1000,"page_size":100}).status_code==422
        assert http.get(query,params={"start_time":"2026-01-01T00:00:00"}).status_code==422
        no_echo=http.get(query,params={"trace_id":"private_raw_test","page_size":-1})
        assert no_echo.status_code==422 and "private_raw_test" not in no_echo.text
    with TestClient(loopback(app,"192.0.2.10"),base_url=HOST) as http:
        assert http.get("/health").status_code==403

def test_retention_at_start_and_periodically(tmp_path):
    cfg=config(tmp_path,retention_days=1,retention_interval_seconds=0.05)
    old=time.time_ns()-2*86400*10**9
    past={"start":old,"end":old+100}
    store=TraceStore(cfg)
    from app.parser import parse
    results,_=parse(fixture([("svc","agentscope",[past])]),10,store.user_hash_salt)
    assert store.ingest(results)==0
    store.close()
    with TestClient(loopback(create_app(cfg)),base_url=HOST) as http:
        assert http.get("/api/traces").json()["total"]==0
        post(http,[past])
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            if http.get("/api/traces").json()["total"]==0: break
            time.sleep(.05)
        else:
            pytest.fail("periodic retention did not prune old trace")

@contextmanager
def server(cfg):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
        service=uvicorn.Server(uvicorn.Config(create_app(replace(cfg,backend_port=port)),
                                                host="127.0.0.1",port=port,proxy_headers=False,
                                                access_log=False,log_config=None))
        thread=Thread(target=service.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            deadline=time.monotonic()+10
            while not service.started and time.monotonic()<deadline:
                time.sleep(.01)
            assert service.started
            yield f"http://127.0.0.1:{port}"
        finally:
            service.should_exit=True
            thread.join(10)

@pytest.mark.parametrize("compression",[Compression.NoCompression,Compression.Gzip])
def test_real_otlp_sdk_exports_over_loopback_http(tmp_path,compression):
    with server(config(tmp_path)) as url:
        provider=TracerProvider(resource=Resource.create({"service.name":"invest-sdk-test"}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
            endpoint=url+"/v1/traces",compression=compression,timeout=3),
            schedule_delay_millis=10000,max_queue_size=16,max_export_batch_size=8))
        try:
            tracer=provider.get_tracer("agentscope","2.0.12")
            with tracer.start_as_current_span("raw name should not be copied") as root:
                trace_id=f"{root.get_span_context().trace_id:032x}"
                root_id=f"{root.get_span_context().span_id:016x}"
                root.set_attribute("gen_ai.operation.name","invoke_agent")
                root.set_status(Status(StatusCode.OK))
                with tracer.start_as_current_span("untrusted chat") as child:
                    child.set_attribute("gen_ai.operation.name","chat")
                    child.set_attribute("gen_ai.request.model","fixture/model")
                    child.set_attribute("gen_ai.usage.input_tokens",19)
                    child.set_status(Status(StatusCode.ERROR,"confidential reason"))
            assert provider.force_flush(3000)
        finally:
            provider.shutdown()
        response=httpx.get(url+"/api/traces/"+trace_id,timeout=3)
        assert response.status_code==200
        trace=response.json()
        assert trace["trace"]["service_name"]=="invest-sdk-test"
        assert trace["trace"]["root_span_id"]==root_id
        child=next(s for s in trace["spans"] if s["span_type"]=="generation")
        assert child["parent_span_id"]==root_id and child["attributes"]["gen_ai.usage.input_tokens"]==19
        assert "confidential reason" not in response.text


def test_selector_trace_receiver_validates_detail_and_names():
    import json
    from app.parser import parse

    detail = {"rankings": [["stock_zh_a_hist_em", 90, 90, 90, 90, 90]],
              "selected": ["stock_zh_a_hist_em"], "registered": ["stock_zh_a_hist_em"],
              "exclusions": {}, "raw_prompt": "MUST_NOT_PERSIST"}
    rows, rejected = parse(fixture([("invest-test", "agentscope", [{
        "attributes": {"gen_ai.operation.name": "tool_selector",
                       "gen_ai.request.model": "codiv/openjev-latest",
                       "invest.selector.input_tool_count": 392,
                       "invest.selector.detail": json.dumps(detail)}
    }])]), 5, b"test")
    assert rejected == 0
    assert rows[0]["span_name"] == "tool_selector codiv/openjev-latest"
    assert rows[0]["attributes"]["invest.selector.input_tool_count"] == 392
    safe = json.loads(rows[0]["attributes"]["invest.selector.detail"])
    assert safe["selected"] == ["stock_zh_a_hist_em"] and "raw_prompt" not in safe
    detail["rankings"][0][1] = 100
    rows, _ = parse(fixture([("invest-test", "agentscope", [{
        "attributes": {"gen_ai.operation.name": "tool_selector",
                       "invest.selector.detail": json.dumps(detail)}
    }])]), 5, b"test")
    assert "invest.selector.detail" not in rows[0]["attributes"]

def test_discovery_trace_uses_only_valid_catalog_candidate_shape():
    import json
    from app.parser import parse
    data=[{"name":"stock_zcfz_em","rank":1,"score":100.0}]
    def run(rows):
        out,_=parse(fixture([("invest-test","agentscope",[{"attributes":{
            "gen_ai.operation.name":"akshare_search","invest.discovery.phase":"initial",
            "invest.discovery.candidate_count":1,"invest.discovery.candidates":json.dumps(rows),
            "raw_prompt":"DO_NOT_STORE"
        }}])]),5,b"test")
        return out[0]
    valid=run(data)
    assert valid["span_name"]=="akshare_search"
    assert json.loads(valid["attributes"]["invest.discovery.candidates"])==data
    assert valid["attributes"]["invest.discovery.phase"]=="initial"
    assert "raw_prompt" not in valid["attributes"]
    for malformed in ([{**data[0],"raw_text":"DO_NOT_STORE"}],
                      [{**data[0],"name":"key/private"}],
                      [{**data[0],"rank":0}],
                      data*33):
        assert "invest.discovery.candidates" not in run(malformed)["attributes"]


def test_skill_and_registration_trace_only_stores_allowlisted_safe_metadata():
    import json
    from app.parser import parse
    def one(attrs):
        rows,_=parse(fixture([("invest-test","agentscope",[{"attributes":attrs}])]),5,b"test")
        return rows[0]
    s=one({"gen_ai.operation.name":"skill_metadata","invest.skill.stage":"metadata",
           "invest.skill.metadata_count":9,"invest.skill.names":json.dumps(["akshare-stock-financial"]),
           "invest.skill.raw_body":"DO_NOT_STORE"})
    assert s["span_type"]=="tool"
    assert s["attributes"]["invest.skill.metadata_count"]==9
    assert json.loads(s["attributes"]["invest.skill.names"])==["akshare-stock-financial"]
    assert "invest.skill.raw_body" not in s["attributes"]
    v=one({"gen_ai.operation.name":"execute_tool","gen_ai.tool.name":"Skill",
           "invest.skill.name":"akshare-stock-financial","invest.skill.stage":"body_read",
           "invest.skill.status":"success","invest.skill.reference":"secret.txt"})
    assert v["attributes"]["invest.skill.stage"]=="body_read"
    assert "invest.skill.reference" not in v["attributes"]
    q=one({"gen_ai.operation.name":"akshare_search","invest.discovery.search_terms":json.dumps([["利润表","stock_lrb_em"]]),
           "invest.discovery.lookup_count":1,"invest.skill.names":json.dumps(["private user information"])})
    assert json.loads(q["attributes"]["invest.discovery.search_terms"])==[["利润表","stock_lrb_em"]]
    assert "invest.skill.names" not in q["attributes"]
    q=one({"gen_ai.operation.name":"akshare_search","invest.discovery.search_terms":json.dumps([["private user information"]])})
    assert "invest.discovery.search_terms" not in q["attributes"]
    a=one({"gen_ai.operation.name":"dynamic_tool_registration","invest.discovery.registered":json.dumps(["stock_lrb_em"])})
    assert json.loads(a["attributes"]["invest.discovery.registered"])==["stock_lrb_em"]

def test_precise_reference_trace_metadata_and_cache_counts():
    import json
    from app.parser import parse
    attrs={"gen_ai.operation.name":"execute_tool","gen_ai.tool.name":"read_financial_skill_reference",
           "invest.skill.stage":"reference_read","invest.skill.candidates":json.dumps(["stock_lrb_em"]),
           "invest.skill.result_bytes":321,"invest.skill.reused":True,
           "invest.skill.query":"PRIVATE_RAW_USER_QUERY"}
    rows,_=parse(fixture([("invest-test","agentscope",[{"attributes":attrs}])]),5,b"test")
    actual=rows[0]["attributes"]
    assert json.loads(actual["invest.skill.candidates"])==["stock_lrb_em"]
    assert actual["invest.skill.result_bytes"]==321 and actual["invest.skill.reused"] is True
    assert "invest.skill.query" not in actual
    attrs["invest.skill.candidates"]=json.dumps(["secret-key"])
    rows,_=parse(fixture([("invest-test","agentscope",[{"attributes":attrs}])]),5,b"test")
    assert "invest.skill.candidates" not in rows[0]["attributes"]

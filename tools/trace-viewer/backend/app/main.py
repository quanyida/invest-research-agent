"""Local OTLP/HTTP trace viewer. Start Uvicorn with --no-proxy-headers."""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import zlib
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse
from google.protobuf.message import DecodeError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .config import Config
from .parser import MAX_NS, TAG_SET, parse, safe_ident, safe_uuid
from .store import TraceStore

log=logging.getLogger(__name__)
PROTO="application/x-protobuf"
LOCAL_HOSTS={"127.0.0.1","localhost","::1"}
TRACE_ID=re.compile("[0-9a-f]{32}")

def local_authority(netloc,allowed_ports):
    if not netloc or any(ch.isspace() or ord(ch)<32 or ord(ch)==127 for ch in netloc):
        return False
    try:
        uri=urlsplit("http://"+netloc)
        return (uri.hostname in LOCAL_HOSTS and uri.port in allowed_ports and not
                (uri.username or uri.password or uri.path or uri.query or uri.fragment) and "@" not in netloc)
    except ValueError:
        return False

def ns(t):
    if t is None:
        return None
    try:
        if t.tzinfo is None or t.utcoffset() is None:
            raise ValueError()
        d=t.astimezone(timezone.utc)-datetime(1970,1,1,tzinfo=timezone.utc)
        value=(d.days*86400+d.seconds)*10**9+d.microseconds*1000
        if not 0<=value<=MAX_NS:
            raise ValueError()
        return value
    except (ValueError,OverflowError):
        raise HTTPException(422,"expected timezone-aware time within supported range") from None

async def read_otlp(request,cfg):
    content_type=request.headers.get("content-type","").partition(";")[0].strip().lower()
    if content_type!=PROTO:
        raise HTTPException(415,"expected application/x-protobuf")
    encoding=request.headers.get("content-encoding","identity").strip().lower()
    if encoding not in {"identity","gzip"}:
        raise HTTPException(415,"unsupported content encoding")
    cap=cfg.compressed_bytes if encoding=="gzip" else cfg.body_bytes
    size=request.headers.get("content-length")
    if size is not None:
        if not size.isascii() or not size.isdecimal() or len(size)>12:
            raise HTTPException(400,"invalid content length")
        if int(size)>cap:
            raise HTTPException(413,"request body too large")
    body=bytearray()
    try:
        async for chunk in request.stream():
            if len(body)+len(chunk)>cap:
                raise HTTPException(413,"request body too large")
            body.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400,"incomplete request body") from None
    if encoding=="identity":
        return bytes(body)
    decoder=zlib.decompressobj(16+zlib.MAX_WBITS)
    try:
        clear=decoder.decompress(body,cfg.body_bytes+1)
        if len(clear)>cfg.body_bytes or decoder.unconsumed_tail:
            raise HTTPException(413,"decoded request body too large")
        if not decoder.eof or decoder.unused_data:
            raise HTTPException(400,"invalid gzip payload")
    except zlib.error:
        raise HTTPException(400,"invalid gzip payload") from None
    return clear

def create_app(config: Config | None=None):
    cfg=config or Config.from_env()
    @asynccontextmanager
    async def lifespan(app):
        store=await run_in_threadpool(TraceStore,cfg)
        app.state.store=store
        async def retention():
            while True:
                await asyncio.sleep(cfg.retention_interval_seconds)
                try:
                    await run_in_threadpool(store.prune)
                except SQLAlchemyError:
                    log.warning("trace retention deferred")
        task=None
        try:
            await run_in_threadpool(store.prune)
            task=asyncio.create_task(retention())
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            store.close()
    api=FastAPI(title="Local Agent Trace Viewer",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)

    @api.middleware("http")
    async def local_only(request,call_next):
        # Peer check protects an accidental bind to 0.0.0.0; the host/origin
        # check rejects DNS rebinding and prevents browser cross-site requests.
        peer=request.client.host if request.client else ""
        try:
            loopback=ipaddress.ip_address(peer).is_loopback
        except ValueError:
            loopback=False
        host=request.headers.getlist("host")
        origins=request.headers.getlist("origin")
        ports={None,cfg.frontend_port,cfg.backend_port}
        if (not loopback or len(host)!=1 or not local_authority(host[0],ports)
                or len(origins)>1 or origins and (not origins[0].startswith("http://") or
                    not local_authority(origins[0][7:],{cfg.frontend_port,cfg.backend_port}))
                or request.headers.get("sec-fetch-site","")=="cross-site"):
            return JSONResponse({"detail":"local requests only"},status_code=403)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        return response

    @api.exception_handler(RequestValidationError)
    async def invalid_query(_request,_exception):
        # FastAPI's default validation includes the invalid input value; this is
        # intentionally hidden so secret-like query strings cannot be echoed.
        return JSONResponse({"detail":"invalid trace query"},status_code=422)

    @api.exception_handler(SQLAlchemyError)
    async def db_error(_request,_exception):
        return JSONResponse({"detail":"trace store unavailable"},status_code=503)

    @api.post("/v1/traces")
    async def receive(request: Request):
        body=await read_otlp(request,cfg)
        store=request.app.state.store
        try:
            rows,rejected=await run_in_threadpool(parse,body,cfg.max_batch_spans,store.user_hash_salt)
        except (DecodeError,RecursionError,OverflowError):
            raise HTTPException(400,"invalid OTLP trace protobuf") from None
        rejected+=await run_in_threadpool(store.ingest,rows)
        reply=ExportTraceServiceResponse()
        if rejected:
            reply.partial_success.rejected_spans=rejected
            reply.partial_success.error_message="Invalid or over-limit spans discarded"
        return Response(reply.SerializeToString(),media_type=PROTO)

    @api.get("/health")
    def health(request: Request):
        request.app.state.store.check()
        return {"status":"ok"}

    @api.get("/api/traces")
    def list_traces(request: Request,page: int=Query(1,ge=1,le=5000),page_size: int=Query(50,ge=1,le=100),
                    start_time: datetime|None=None,end_time: datetime|None=None,
                    run_id: str|None=Query(None,max_length=36),conversation_id: str|None=Query(None,max_length=36),
                    message_id: str|None=Query(None,max_length=36),trace_id: str|None=Query(None,max_length=32),
                    service_name: str|None=Query(None,max_length=96),status: Literal["ok","error","unset"]|None=None,
                    question_label: str|None=Query(None,max_length=8)):
        if (page-1)*page_size>50_000:
            raise HTTPException(422,"page offset too large; narrow your query")
        start,end=ns(start_time),ns(end_time)
        if start is not None and end is not None and (end<start or end-start>90*86400*10**9):
            raise HTTPException(422,"time range reversed or longer than 90 days")
        filters={}
        for key,value in (("run_id",run_id),("conversation_id",conversation_id),("message_id",message_id)):
            if value is not None:
                canon=safe_uuid(value)
                if canon is None: raise HTTPException(422,"invalid business identifier")
                filters[key]=canon
        if trace_id is not None:
            if not TRACE_ID.fullmatch(trace_id): raise HTTPException(422,"invalid trace identifier")
            filters["trace_id"]=trace_id
        if service_name is not None:
            if safe_ident(service_name) is None: raise HTTPException(422,"invalid service name")
            filters["service_name"]=service_name
        if status is not None: filters["status"]=status
        if question_label is not None and question_label not in TAG_SET:
            raise HTTPException(422,"invalid question tag")
        return request.app.state.store.list(filters,start,end,page,page_size,question_label)

    @api.get("/api/traces/{trace_id}")
    def trace_detail(trace_id: str,request: Request):
        if not TRACE_ID.fullmatch(trace_id): raise HTTPException(422,"invalid trace identifier")
        result=request.app.state.store.detail(trace_id)
        if result is None: raise HTTPException(404,"trace not found")
        return result

    @api.delete("/api/traces/{trace_id}",status_code=204)
    def delete_trace(trace_id: str,request: Request):
        if not TRACE_ID.fullmatch(trace_id): raise HTTPException(422,"invalid trace identifier")
        if not request.app.state.store.remove(trace_id): raise HTTPException(404,"trace not found")
        return Response(status_code=204)

    @api.get("/api/stats")
    def stats(request: Request):
        return request.app.state.store.stats()

    return api

app=create_app()

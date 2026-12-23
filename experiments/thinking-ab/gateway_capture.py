"""Experiment-local forwarding observer. Never persist chain-of-thought or credentials."""
from __future__ import annotations
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock, Thread
from time import perf_counter
from urllib.parse import urlsplit

import httpx


def dump(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),default=str)


def configured_model(env_path):
    mapping = {}
    for raw in Path(env_path).read_text("utf-8-sig").splitlines():
        key, sep, value = raw.strip().partition("=")
        if sep and key in {"LLM_BASE_URL","LLM_API_KEY","LLM_MODEL"}:
            mapping[key] = value.strip().strip("\"'")
    return mapping


class Gateway:
    """Forward unchanged settings to the authenticated upstream; log only experiment evidence."""
    def __init__(self, base_url, api_key, model, out_path):
        base = urlsplit(base_url)
        if base.scheme!="https" or not base.hostname or base.username or base.query or base.fragment:
            raise ValueError("expected a configured trusted HTTPS provider")
        if not api_key or model!="deepseek/deepseek-v4.1-flash-1214":
            raise ValueError("missing provider credentials or wrong frozen model")
        self.target=base_url.rstrip("/")+"/chat/completions"
        self.headers={"Authorization":"Bearer "+api_key}
        self.model=model
        self.out=Path(out_path)
        self.lock=Lock()
        self.active={}
        self.serial=0
        self.client=httpx.Client(timeout=httpx.Timeout(160,connect=12),trust_env=False,follow_redirects=False)

    def __enter__(self):
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_POST(self):
                owner._handle(self)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.url=f"http://127.0.0.1:{self.server.server_port}/v1"
        self.thread=Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        return self

    def __exit__(self,*args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.client.close()

    @contextmanager
    def activate(self,case_id,repetition,arm,question=None):
        if arm not in ("off","on"):
            raise ValueError("invalid arm")
        identity = case_id,repetition
        with self.lock:
            bucket=self.active.setdefault(arm,{})
            if bucket and (question is None or None in bucket.values() or question in bucket.values()):
                raise RuntimeError("concurrent tests require distinct exact questions per arm")
            bucket[identity]=question
        try:
            yield
        finally:
            with self.lock:
                del bucket[identity]

    def _label(self,arm,messages):
        bucket=self.active.get(arm,{})
        if len(bucket)==1 and next(iter(bucket.values())) is None:
            return next(iter(bucket))
        by_question={question:identity for identity,question in bucket.items()}
        for m in reversed(messages):
            if m.get("role")!="user":
                continue
            content=m.get("content")
            if isinstance(content,list):
                content="".join(x.get("text","") for x in content if isinstance(x,dict))
            if isinstance(content,str) and content.strip() in by_question:
                return by_question[content.strip()]
        return None,None

    def _handle(self,request):
        started=perf_counter()
        status_sent=False
        row=None
        try:
            if request.path not in ("/v1/chat/completions","/chat/completions"):
                request.send_error(404)
                return
            n=int(request.headers.get("Content-Length","0"))
            if not 0<n<=8*1024*1024:
                request.send_error(413)
                return
            body=json.loads(request.rfile.read(n))
            flag=body.get("enable_thinking")
            arm={False:"off",True:"on"}.get(flag) if type(flag) is bool else None
            with self.lock:
                self.serial+=1
                case_id, repetition=self._label(arm,body.get("messages",[]))
                serial=self.serial
            row=dict(case_id=case_id,repetition=repetition,arm=arm,request_no=serial,
                     settings={k:body.get(k) for k in ("model","enable_thinking","temperature","max_tokens",
                                                       "max_completion_tokens","seed","stream")},
                     status=None,usage=None,returned_reasoning=False,tool_calls=[],tool_results=[],answer="")
            if body.get("model")!=self.model:
                raise ValueError("model differs from frozen route")
            if case_id is not None:
                if (body.get("temperature")!=.2 or
                    (body.get("max_completion_tokens") or body.get("max_tokens"))!=8192):
                    raise ValueError("test request differs from paired experiment protocol")
                row["tool_results"]=[{"tool_call_id":m.get("tool_call_id"),"output":m.get("content")}
                                     for m in body.get("messages",[]) if m.get("role")=="tool"]
            if body.get("stream"):
                body["stream_options"]={**(body.get("stream_options") or {}),"include_usage":True}
            chunks={}
            def ingest(event):
                u=event.get("usage")
                if isinstance(u,dict):
                    row["usage"]={k:u[k] for k in ("prompt_tokens","completion_tokens","total_tokens",
                        "prompt_tokens_details","completion_tokens_details","cost","total_cost","cost_currency","currency") if k in u}
                row["response_model"]=event.get("model",row.get("response_model"))
                for choice in event.get("choices",[]):
                    part=choice.get("delta") or choice.get("message") or {}
                    if any(part.get(k) for k in ("reasoning","reasoning_content","reasoning_details")):
                        row["returned_reasoning"]=True
                    if choice.get("finish_reason"):
                        row["finish_reason"]=choice["finish_reason"]
                    # Hidden reasoning is never added to a transcript or persisted.
                    if case_id is None:
                        continue
                    if isinstance(part.get("content"),str):
                        row["answer"]+=part["content"]
                    for tc in part.get("tool_calls",[]) or []:
                        piece=chunks.setdefault(tc.get("index",0),{"id":"","tool":"","arguments":""})
                        piece["id"]+=tc.get("id") or ""
                        function=tc.get("function") or {}
                        piece["tool"]+=function.get("name") or ""
                        piece["arguments"]+=function.get("arguments") or ""
            with self.client.stream("POST",self.target,headers=self.headers,json=body) as response:
                row["status"]=response.status_code
                mime=response.headers.get("Content-Type","application/json")
                request.send_response(response.status_code)
                request.send_header("Content-Type",mime)
                request.send_header("Connection","close")
                request.end_headers()
                status_sent=True
                if "text/event-stream" in mime:
                    for line in response.iter_lines():
                        if line.startswith("data: "):
                            try:
                                event=json.loads(line[6:])
                            except ValueError:
                                event=None
                            if isinstance(event,dict):
                                ingest(event)
                        request.wfile.write((line+"\n").encode("utf8"))
                        request.wfile.flush()
                else:
                    buf=response.read()
                    try:
                        event=json.loads(buf)
                    except ValueError:
                        event={}
                    if isinstance(event,dict):
                        ingest(event)
                        error=event.get("error")
                        if isinstance(error,dict):
                            row["provider_error"]={k:str(error[k])[:80] for k in ("type","code") if k in error}
                    request.wfile.write(buf)
            row["tool_calls"]=list(chunks.values())
        except Exception as exc:
            if row is not None:
                row["transport_error"]=type(exc).__name__
            if not status_sent:
                try:
                    request.send_error(502,"experimental provider request not completed")
                except (BrokenPipeError,ConnectionResetError):
                    pass
        finally:
            if row is not None:
                row["elapsed_ms"]=round((perf_counter()-started)*1000,2)
                with self.lock, self.out.open("a",encoding="utf8") as output:
                    output.write(dump(row)+"\n")

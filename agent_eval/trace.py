"""Local-only instrumentation. Run as python -m agent_eval.trace worker|memory."""
from contextvars import ContextVar
import json
from pathlib import Path
import sys
from time import time_ns
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / ".eval_data" / "traces"
HEADER = "x-local-eval-request"
current = ContextVar("request", default=None)


def scope(tenant, user):
    return BASE / str(UUID(str(tenant))) / str(UUID(str(user)))


def emit(directory, kind, data):
    if directory and directory.is_dir():
        path = directory / f"{kind}-{time_ns()}.json"
        temp = path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(data, default=str, ensure_ascii=False), encoding="utf8")
            temp.replace(path)
        except OSError:
            # An unavailable observer must never fail the observed request.
            return


def tool_result(response):
    if response.is_error:
        return {"status": "error"}
    data = response.structured_content
    if not data:
        for block in response.content:
            if block.type == "text":
                try:
                    data = json.loads(block.text)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    break
    if not isinstance(data, dict) or data.get("error"):
        return {"status": "unavailable"}
    hits = data.get("hits")
    if not isinstance(hits, list) or not all(isinstance(h, dict) and "id" in h and "content" in h for h in hits):
        return {"status": "unavailable"}
    return dict(status="done", contents=[h["content"] for h in hits],
                ids=[h["id"] for h in hits], complete=True)


def instrument_worker():
    import httpx
    import mcp
    from agent_service.worker import runner
    from agent_service.application.dispatchers.chat_fast_path import ChatFastPathRunner

    call = mcp.Client.call_tool

    async def invoke(self, name, *args, **kwargs):
        response = await call(self, name, *args, **kwargs)
        if current.get() and name == "memory_search":
            emit(current.get(), "mcp", tool_result(response))
        return response

    mcp.Client.call_tool = invoke
    dispatch = runner.dispatch_stream
    send = httpx.AsyncClient.send

    async def traced(run, *args):
        parent = scope(run.tenant_id, run.user_id)
        folder = None
        if parent.is_dir():
            folder = parent / str(UUID(str(run.request_id)))
            folder.mkdir(exist_ok=True)
        token = current.set(folder)
        try:
            async for event, data in dispatch(run, *args):
                if event == "memory_context":
                    emit(folder, "injection", dict(data, source="middleware"))
                yield event, data
        finally:
            current.reset(token)

    async def forward(self, request, **kwargs):
        folder = current.get()
        if (folder and request.url.host in ("127.0.0.1", "localhost")
                and request.url.path == "/v3/context"):
            request.headers[HEADER] = folder.name
        return await send(self, request, **kwargs)

    def observe(build):
        def messages(self, run, chat, *args, **kwargs):
            result = build(self, run, chat, *args, **kwargs)
            if current.get():
                text = self._as_context(chat).memory_context
                included = any(m["role"] == "system" and text in m["content"] for m in result)
                emit(current.get(), "injection", dict(source=build.__name__, text=text if included else ""))
            return result
        return messages

    runner.dispatch_stream = traced
    httpx.AsyncClient.send = forward
    ChatFastPathRunner._answer_messages = observe(ChatFastPathRunner._answer_messages)
    ChatFastPathRunner._evidence_messages = observe(ChatFastPathRunner._evidence_messages)


def instrument_memory(app, repository):
    from memsvc.v3 import repository as module
    search = repository.hybrid_search
    assemble = repository.assemble_context
    pack = module.pack_context
    target = ContextVar("target", default=None)

    async def assembled(self, **kwargs):
        if not current.get():
            return await assemble(self, **kwargs)
        folder = scope(kwargs["tenant_id"], kwargs["user_id"]) / current.get()
        token = target.set(folder)
        try:
            return await assemble(self, **kwargs)
        finally:
            target.reset(token)

    def packed(profiles, docs, hits, *args):
        result = pack(profiles, docs, hits, *args)
        if target.get():
            emit(target.get(), "assembly", dict(
                profiles=[p["content"] for p in profiles],
                documents=[d["title"] for d in docs],
                contents=[h["content"] for h in hits], complete=True,
                text=result[0], counts=result[1]))
        return result

    repository.assemble_context = assembled
    module.pack_context = packed

    @app.middleware("http")
    async def bind(request, call_next):
        value = request.headers.get(HEADER)
        if request.url.path != "/v3/context" or not value:
            return await call_next(request)
        try:
            request_id = str(UUID(value))
        except ValueError:
            return await call_next(request)
        token = current.set(request_id)
        try:
            return await call_next(request)
        finally:
            current.reset(token)

    async def ranked(self, **kwargs):
        hits = await search(self, **kwargs)
        if target.get() and kwargs.get("l4"):
            emit(target.get(), "recall", dict(source="l4.hybrid_search", complete=True,
                                         contents=[h["content"] for h in hits],
                                         ids=[str(h["id"]) for h in hits]))
        return hits

    repository.hybrid_search = ranked


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        sys.path.insert(0, str(ROOT / "services/agent-service"))
        from agent_service.worker_main import main
        instrument_worker()
        main()
    elif sys.argv[1:] == ["memory"]:
        import os
        os.chdir(ROOT / "services/memory-service")
        sys.path.insert(0, os.getcwd())
        import run
        from memsvc.main import app, MemoryV3Repository
        instrument_memory(app, MemoryV3Repository)
        run.main()
    else:
        raise SystemExit("use worker or memory")

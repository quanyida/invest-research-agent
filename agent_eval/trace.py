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


def tool_result(data):
    if not isinstance(data, dict) or data.get("error"):
        return {"status": "unavailable"}
    hits = data.get("hits")
    if not isinstance(hits, list) or not all(isinstance(h, dict) and "id" in h and "content" in h for h in hits):
        return {"status": "unavailable"}
    return dict(status="done", contents=[h["content"] for h in hits],
                ids=[h["id"] for h in hits], complete=True)


def instrument_worker():
    import httpx
    from agent_service.worker import runner
    from agent_service.skills import http
    from agent_service.agents.profile_context import UserProfileMiddleware

    # Only the opted-in local fixture needs text for memory.context.text.
    reply = UserProfileMiddleware.on_reply

    async def capture_injection(self, *args, **kwargs):
        async for item in reply(self, *args, **kwargs):
            yield item
        emit(current.get(), "injection", dict(text=self.last_injected_text,
             chars=self.last_injected_chars, recall_chars=self.last_memory_chars, source="middleware"))

    UserProfileMiddleware.on_reply = capture_injection

    call = http.request

    async def invoke(ctx, op, connection, /, **kwargs):
        folder = current.get() if op["name"] == "memory_search" else None
        try:
            response = await call(ctx, op, connection, **kwargs)
        except Exception:
            emit(folder, "memory_search", {"status": "error"})
            raise
        if folder:
            emit(folder, "memory_search", tool_result(response.metadata["data"]))
        return response

    http.request = invoke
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
                yield event, data
        finally:
            current.reset(token)

    async def forward(self, request, **kwargs):
        folder = current.get()
        if (folder and request.url.host in ("127.0.0.1", "localhost")
                and request.url.path == "/v3/context"):
            request.headers[HEADER] = folder.name
        return await send(self, request, **kwargs)

    runner.dispatch_stream = traced
    httpx.AsyncClient.send = forward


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

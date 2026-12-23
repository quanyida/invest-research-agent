"""Local V3 process collection. Serve only synthetic transcript fixtures."""
import argparse
import asyncio
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from uuid import uuid4

from .paths import LONG_TERM, ROOT

CASES = LONG_TERM / "main/memory_eval_cases_v1.jsonl"


def local_only(url):
    db = urlsplit(url)
    if (db.hostname, db.port, db.path) != ("127.0.0.1", 55434, "/memory") or db.query:
        raise ValueError("expected local development memory database")


class Transcript(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        items = self.server.rows[body["request_ids"][0]]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"items": items}).encode())


async def collect(out, selected):
    sys.path.insert(0, str(ROOT / "services/memory-service"))
    from memsvc.config import load_settings
    from memsvc.embedding import SiliconFlowEmbedder
    from memsvc.store import MemoryStore
    from memsvc.v3.repository import MemoryV3Repository
    from memsvc.v3.extraction import process_extraction_job

    class Recorder(MemoryV3Repository):
        async def append_memory(self, **data):
            result = await super().append_memory(**data)
            self.events.append({**result, **{k: data[k] for k in (
                "memory_type", "subject", "dimension", "stance", "content", "source_kind", "evidence")}})
            return result

    s = load_settings()
    local_only(s.database_url)
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf8").splitlines()]
    if selected:
        cases = [c for c in cases if c["case_id"] in selected]
        if len(cases) != len(set(selected)):
            raise ValueError("unknown case")
    out.mkdir(parents=True, exist_ok=False)
    embed = SiliconFlowEmbedder(base_url=s.embedding_base_url, api_key=s.embedding_api_key,
        model=s.embedding_model, dim=s.embedding_dim, batch_size=s.embed_batch_size, timeout=s.embed_timeout)
    store = MemoryStore(s.database_url, hnsw_ef_search=s.hnsw_ef_search, pool_size=5)
    await store.start()
    server = HTTPServer(("127.0.0.1", 0), Transcript)
    server.rows = {}
    Thread(target=server.serve_forever, daemon=True).start()
    limit = asyncio.Semaphore(4)
    tenant = "eval013-" + uuid4().hex

    async def run(case):
        key = case["case_id"]
        scope = dict(user_id=case["user_id"], tenant_id=tenant)
        repo = Recorder(store)
        record = dict(case_id=key, **scope, turns=[], probes=[], model=s.llm_model, embedding=s.embedding_model)
        sessions = {}
        for i, turn in enumerate(case["turns"]):
            if turn["role"] != "user":
                continue
            cid = sessions.setdefault(turn["at"][:10], str(uuid4()))
            rid = str(uuid4())
            reply = next(iter(case["turns"][i+1:i+2]), {})
            if reply.get("role") != "assistant":
                reply = dict(role="assistant", content="收到。")
            server.rows[rid] = [dict(t, created_at=turn["at"]) for t in (turn, reply)]
            await repo.upsert_transcript_turn(**scope, request_id=rid, conversation_id=cid,
                turn=i, index_text=turn["content"], embedding=None, created_at=turn["at"])
            repo.events = []
            job = await process_extraction_job(repo=repo, embedder=embed, **scope,
                request_id=rid, conversation_id=cid, api_token="fixture",
                api_url=f"http://127.0.0.1:{server.server_port}",
                llm=dict(base_url=s.llm_base_url, api_key=s.llm_api_key,
                         model=s.llm_model, trust_env=s.llm_trust_env))
            record["turns"].append(dict(turn=i, events=repo.events, original=turn, conversation_id=cid, **job))
        async with store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT id::text,status FROM memory_items_v3 WHERE tenant_id=%s AND user_id=%s",
                                  (tenant, scope["user_id"]))
                record["states"] = dict(await cur.fetchall())
        for p in case["probes"]:
            args = dict(**scope, query=p["query"], embedding=await embed.embed_one(p["query"]))
            hits = await repo.hybrid_search(**args, top_k=p["top_k"])
            context = await repo.assemble_context(**args)
            record["probes"].append(dict(query=p["query"], hits=hits, text=context["text"]))
        (out / (key + ".json")).write_text(json.dumps(record, ensure_ascii=False, default=str), encoding="utf8")
        print(key, flush=True)

    async def bounded(case):
        async with limit:
            await run(case)

    try:
        results = await asyncio.gather(*(bounded(c) for c in cases), return_exceptions=True)
        for error in results:
            if isinstance(error, Exception):
                raise error
    finally:
        server.shutdown()
        server.server_close()
        await store.aclose()
        await embed.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(collect(args.out, args.ids))

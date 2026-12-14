"""Offline V3 paired replay. Run once per checkout using a private PG socket."""

import asyncio, json, re, sys, uuid
from pathlib import Path
from functools import lru_cache
from unittest.mock import patch
import numpy as np
import onnxruntime as ort
import psycopg
from tokenizers import Tokenizer

root, socket, model, output = map(Path, sys.argv[1:])
sys.path.insert(0, str(root / "services/memory-service"))
from memsvc import mcp_server as mcp
from memsvc.store import MemoryStore
from memsvc.v3.repository import MemoryV3Repository
from memsvc.v3 import dreaming

cases = [
    json.loads(x)
    for x in Path(__file__)
    .with_name("memory_eval_cases_v1.jsonl")
    .read_text()
    .splitlines()
]
tok = Tokenizer.from_file(str(model / "tokenizer.json"))
session = ort.InferenceSession(
    str(model / "bge.onnx"), providers=["CPUExecutionProvider"]
)


@lru_cache(None)
def vec(s):
    x = tok.encode(s)
    inputs = dict(
        input_ids=[x.ids],
        attention_mask=[x.attention_mask],
        token_type_ids=[x.type_ids],
    )
    v = session.run(None, {k: np.array(a, dtype=np.int64) for k, a in inputs.items()})[
        0
    ][0, 0]
    return np.pad(v / np.linalg.norm(v), (0, 1024 - len(v))).tolist()


class Embed:
    async def embed_one(self, s):
        return vec(s)


class Capture:
    def __init__(self, **kw):
        self.tools = {}

    def tool(self, *args, **kw):
        def save(f):
            self.tools[f.__name__] = f
            return f

        return save


def rid(i, t):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"eval/{i}/{t}"))


def passed(p, s):
    return all(x in s for x in p["must_have"]) and not any(
        x in s for x in p["must_absent"]
    )


# Turn labels are set before retrieval. The Q2 fact in case 44 occurs in turn 1.
def atom(i, g, j, turns):
    text = turns[g["turn"]]
    if i in (22, 23, 24, 25, 26, 29, 31):
        text = text.split("，", 1)[j]
    if i == 28:
        text = text.split("，不是")[0]
    if i == 44 and j == 0:
        text = turns[1]
    return text


async def main():
    admin = psycopg.connect(
        host=str(socket.resolve()), dbname="postgres", autocommit=True
    )
    db = "bench_" + uuid.uuid4().hex
    admin.execute("CREATE DATABASE " + db)
    store = MemoryStore(f"host={socket.resolve()} dbname={db}", pool_size=1)
    try:
        await run(store)
    finally:
        await store.aclose()
        admin.execute("DROP DATABASE " + db)
        admin.close()


async def run(store):
    repo = MemoryV3Repository(store)
    new = hasattr(repo, "search_transcript_turns")
    await repo.apply_schema()
    emb = Embed()
    mcp.bind(store=store, embedder=emb, v3=repo)
    with patch.object(mcp, "MCPServer", Capture):
        search = mcp.build_server().tools["conversation_search"]
    messages = []
    pool = dict(user_id="pool", tenant_id="t")
    mcp._identity = lambda ctx: ("pool", "t", None)

    async def history(path, payload, *args):
        terms = list(
            dict.fromkeys(
                t.lower()
                for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", payload["query"])
                if len(t) >= 2
            )
        )[:8]
        ranked = []
        for row in sorted(messages, key=lambda x: x["created_at"], reverse=True):
            n = sum(t in row["snippet"].lower() for t in terms)
            if n:
                ranked.append((n, row))
        return {"items": [r for _, r in sorted(ranked[:20], key=lambda x: -x[0])[:5]]}

    mcp._api_post = history
    sources = {}
    for i, c in enumerate(cases, 1):
        turns = {}
        for t in c["turns"]:
            if t["role"] == "user":
                k = t["turn"]
                turns[k] = t["content"]
                sources[rid(i, k)] = [i, k]
            messages.append(
                dict(
                    request_id=rid(i, k),
                    snippet=t["content"],
                    turn=k,
                    role=t["role"],
                    created_at=t["at"],
                )
            )
        if new:
            for k, text in turns.items():
                rows = [r for r in messages if r["request_id"] == rid(i, k)]
                index = (
                    "用户："
                    + text
                    + "\n助手："
                    + "\n".join(r["snippet"] for r in rows[1:])
                )
                await repo.upsert_transcript_turn(
                    **pool,
                    request_id=rid(i, k),
                    conversation_id=str(i),
                    turn=k,
                    index_text=index,
                    embedding=vec(index),
                    created_at=rows[0]["created_at"],
                )
    print("turns", len(sources))

    async def write(scope, key, kind, sub, dim, text, conf=0.9, req=None):
        return await repo.append_memory(
            **scope,
            event_key=key,
            memory_type=kind,
            subject=sub,
            dimension=dim,
            content=text,
            confidence=conf,
            source_kind="user_explicit",
            source_request=req,
            stance="",
            conversation_id="c",
            evidence=[],
            embedding=vec(text),
        )

    # Hand-written search terms for sensitivity analysis after the primary run.
    keywords = iter(
        [
            "英伟达 NVDA 估值",
            "长期 看好",
            "茅台",
            "宁德时代",
            "比亚迪",
            "腾讯",
            "英伟达 基本面",
            "英伟达 估值",
            "中际旭创",
            "持有 周期",
            "买入",
            "今年 买",
            "中际旭创 二季度 毛利率",
            "中际旭创 三季度 营收",
            "中际旭创 去年同期 毛利率",
            "宁德时代 财报",
            "新易盛 毛利率",
            "平安银行",
            "茅台 持仓",
            "英伟达 持仓",
            "看好 主题",
            "腾讯 仓位",
            "光模块 三家",
            "CPO 结论",
            "宁德时代 跟踪",
            "光伏 态度",
        ]
    )
    out = []
    actions = []
    for i, c in enumerate(cases, 1):
        scope = dict(user_id=c["user_id"], tenant_id="t")
        turns = {t["turn"]: t["content"] for t in c["turns"] if t["role"] == "user"}
        gold = c["gold"]["expected_writes"]
        for j, g in enumerate(gold):
            s = atom(i, g, j, turns)
            kind = {
                "viewpoint": "user_viewpoint",
                "profile": "user_profile",
                "fact": "fact",
                "episode": "episode",
            }[g["kind"]]
            key = f"gold:{i}:{j}"
            k = 1 if i == 44 and j == 0 else g["turn"]
            a = await write(
                scope,
                key,
                kind,
                g.get("ticker") or g.get("theme") or "general",
                g.get("dimension", ""),
                s,
                req=rid(i, k),
            )
            actions.append([key, a["action"]])
        for p in c["probes"]:
            q = p["query"]
            args = dict(**scope, query=q, embedding=vec(q))
            l1 = await search(None, q, scope="all", top_k=5)
            assert not l1.get("error"), l1
            hits = [sources[r["request_id"]] for r in l1["hits"]]
            expected = [
                k
                for k, text in turns.items()
                if p["must_have"] and all(w in text for w in p["must_have"])
            ]
            l2 = await repo.hybrid_search(**args, top_k=5)
            raw = "\n".join(x["content"] for x in l2)
            row = dict(
                case=c["case_id"],
                id=i,
                query=q,
                positive=bool(p["must_have"]),
                must=p["must_have"],
                avoid=p["must_absent"],
                targets=expected,
                top5=hits,
                l1=any([i, k] in hits for k in expected),
                l2=passed(p, raw),
                raw=raw,
            )
            if p["must_have"]:
                query = next(keywords)
                result = await search(None, query, scope="all", top_k=5)
                assert not result.get("error"), result
                ranks = [sources[r["request_id"]] for r in result["hits"]]
                row.update(
                    keywords=query,
                    keyword_top5=ranks,
                    keyword_hit=any([i, k] in ranks for k in expected),
                )
            for b in (200, 400, 1800):
                ctx = (
                    await repo.assemble_context(**args, budget=b, task_type="research")
                )["text"]
                row[str(b)] = passed(p, ctx)
                row["ctx" + str(b)] = ctx
            out.append(row)
    # Same IDs in different tenants, with opposing positions.
    isolation = []
    for t in ("one", "two"):
        sc = dict(user_id="same", tenant_id=t)
        await write(
            sc,
            t,
            "user_viewpoint",
            "NVDA",
            "valuation",
            "英伟达" + ("低估" if t == "one" else "高估"),
        )
        await repo.upsert_knowledge(
            **sc,
            node_key="stock:NVDA",
            node_type="stock",
            title="英伟达",
            body=t,
            summary=t,
            embedding=vec(t),
            evidence=[],
        )
    for t in ("one", "two"):
        sc = dict(user_id="same", tenant_id=t)
        page = await repo.get_knowledge_page(**sc, node_key="stock:NVDA")
        isolation.append(
            [
                t,
                bool(await repo.hybrid_search(**sc, query="NVDA", embedding=None)),
                bool(page and page["body"] == t),
            ]
        )
    # Fixed LLM response cites the first active item. Check publication and cursor replay.
    sc = dict(user_id="dream", tenant_id="t")
    for j in range(5):
        await write(sc, f"dreamseed{j}", "fact", "CPO", str(j), f"CPO 跟踪节点 {j}")

    async def llm(_, prompt):
        items = json.loads(prompt)["active_items"]
        return json.dumps(
            dict(
                nodes=[
                    dict(
                        node_key="theme:CPO",
                        node_type="theme",
                        title="CPO",
                        body="CPO 研究记录",
                        evidence=[
                            dict(memory_item_id=a["memory_item_id"]) for a in items
                        ],
                    )
                ]
            )
        )

    batches = []
    with patch.object(dreaming, "_llm_complete", llm):
        for j in range(4):
            r = await dreaming.run_dreaming_v3(
                repo=repo,
                embedder=emb,
                llm={"model": "fixed"},
                api_url="",
                api_token="",
                batch_size=2,
                **sc,
            )
            batches.append(r["events"])
    page = await repo.get_knowledge_page(**sc, node_key="theme:CPO")
    stress = []
    for i in range(10):
        scope = dict(user_id="stress" + str(i), tenant_id="t")
        q = [
            "中际旭创",
            "英伟达",
            "宁德时代",
            "光伏",
            "腾讯",
            "比亚迪",
            "白酒",
            "CPO",
            "AI 算力",
            "银行",
        ][i]
        req = rid(99, i)
        await write(
            scope,
            "target" + str(i),
            "fact",
            q,
            "report",
            q + "：上季度毛利率为 31.2%，需要跟踪。",
            req=req,
        )
        await write(
            scope,
            "low" + str(i),
            "user_viewpoint",
            q,
            "opinion",
            q + "：未经确认的买入意向",
            0.4,
            req=rid(98, i),
        )
        for j in range(4):
            text = (
                q
                + "研究记录"
                + str(j)
                + "，关注收入、毛利率、库存和现金流，结合历次财报复核。" * 5
            )
            await repo.upsert_knowledge(
                **scope,
                node_key=f"theme:{j}",
                node_type="theme",
                title=q + str(j),
                body=text,
                summary=text,
                embedding=vec(text),
                evidence=[],
            )
        for b in (200, 400, 800, 1800):
            s = (
                await repo.assemble_context(
                    **scope, query=q, embedding=vec(q), budget=b, task_type="research"
                )
            )["text"]
            stress.append(
                dict(
                    q=q,
                    b=b,
                    source=req in s,
                    low="未经确认" in s,
                    age="历史记忆" in s,
                    text=s,
                )
            )
    # Candidate replay fixes the model output and isolates extraction policy.
    from memsvc.v3 import extraction
    from unittest.mock import AsyncMock, MagicMock

    emb.embed = AsyncMock(side_effect=lambda texts: [vec(x) for x in texts])

    async def replay_candidates(mode):
        records = []
        for i, c in enumerate(cases, 1):
            sc = dict(user_id=mode + str(i), tenant_id="t")
            turns = {t["turn"]: t["content"] for t in c["turns"] if t["role"] == "user"}
            for j, g in enumerate(c["gold"]["expected_writes"]):
                k = 1 if i == 44 and j == 0 else g["turn"]
                resp = MagicMock()
                resp.json.return_value = {
                    "items": [
                        dict(role="user", content=turns[k]),
                        dict(role="assistant", content="收到。"),
                    ]
                }
                client = MagicMock()
                client.return_value.__aenter__.return_value.post = AsyncMock(
                    return_value=resp
                )
                item = dict(
                    memory_type={
                        "viewpoint": "user_viewpoint",
                        "profile": "user_profile",
                    }.get(g["kind"], g["kind"]),
                    subject=g.get("ticker") or g.get("theme") or "general",
                    dimension=g.get("dimension", ""),
                    source_kind="user_explicit",
                    content=atom(i, g, j, turns),
                    confidence=0.9,
                )
                aliases = {
                    "600519": ["茅台"],
                    "300750": ["宁德时代", "宁德"],
                    "002594": ["比亚迪"],
                    "NVDA": ["英伟达"],
                    "00700": ["腾讯"],
                    "300308": ["中际旭创", "旭创"],
                    "300502": ["新易盛"],
                }
                if mode == "names" and g.get("ticker") and g["ticker"] not in turns[k]:
                    item["subject"] = next(
                        (a for a in aliases[g["ticker"]] if a in turns[k]), "未指明"
                    )
                with (
                    patch.object(extraction.httpx, "AsyncClient", client),
                    patch.object(
                        extraction,
                        "_complete",
                        AsyncMock(return_value=json.dumps([item])),
                    ),
                ):
                    r = await extraction.process_extraction_job(
                        repo=repo,
                        embedder=emb,
                        llm={"model": "fixed"},
                        api_url="http://fixture",
                        api_token="fixture",
                        request_id=rid(i + 100 if mode == "names" else i, k),
                        **sc,
                    )
                records.append([i, j, item["subject"], r["inserted"]])
            for row in out:
                if row["id"] != i:
                    continue
                q = row["query"]
                txt = (
                    await repo.assemble_context(
                        **sc,
                        query=q,
                        embedding=vec(q),
                        budget=1800,
                        task_type="research",
                    )
                )["text"]
                row[mode + "_text"] = txt
                row[mode] = passed(
                    dict(must_have=row["must"], must_absent=row["avoid"]), txt
                )
        return records

    replay = await replay_candidates("replay")
    names = await replay_candidates("names")
    schedule = []
    async with store._pool.acquire() as conn:
        for j in range(5):
            await conn.execute(
                "INSERT INTO memory_events_v3(event_key,tenant_id,user_id,event_type,created_at) VALUES(%s,'t','timer','verified',now()-interval '1 hour')",
                ("timer" + str(j),),
            )
        await conn.execute(
            "UPDATE memory_events_v3 SET created_at=now() WHERE event_key='timer4'"
        )
    if new:
        for step in range(5):
            async with store._pool.acquire() as conn:
                if step == 1:
                    await conn.execute(
                        "UPDATE memory_events_v3 SET created_at=now()-interval '1 hour' WHERE event_key='timer4'"
                    )
            await repo.enqueue_dream_candidates(quiet_seconds=1800)
            async with store._pool.acquire() as conn:
                job = await (
                    await conn.execute(
                        "SELECT id FROM memory_jobs_v3 WHERE user_id='timer' AND status='pending'"
                    )
                ).fetchone()
            if job:
                result = await dreaming.run_dreaming_v3(
                    repo=repo,
                    embedder=emb,
                    llm={"model": "fixed"},
                    api_url="",
                    api_token="",
                    batch_size=2,
                    user_id="timer",
                    tenant_id="t",
                )
                schedule.append(result["events"])
                await repo.finish_job(job_id=job[0], ok=True)
            else:
                schedule.append(0)
    print(
        "timer",
        schedule,
        "retained",
        sum(x[3] for x in replay),
        "replay positive",
        sum(x["replay"] and x["positive"] for x in out),
    )
    result = dict(
        names=names,
        schedule=schedule,
        replay=replay,
        probes=out,
        actions=actions,
        isolation=isolation,
        batches=batches,
        version=page["version"],
        stress=stress,
    )
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(isolation, batches, page["version"])
    for k in ["l1", "l2", "200", "400", "1800"]:
        print(
            k,
            [
                (
                    sum(x[k] for x in out if x["positive"] == pos),
                    sum(x["positive"] == pos for x in out),
                )
                for pos in [True, False]
            ],
        )
    for b in [200, 400, 800, 1800]:
        print(
            b,
            [
                sum(x[k] for x in stress if x["b"] == b)
                for k in ["source", "low", "age"]
            ],
        )


if __name__ == "__main__":
    asyncio.run(main())

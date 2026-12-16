"""REQ-MEM-002. Run from repo root with MEMSVC_DATABASE_URL. Only writes pg_temp."""
import asyncio
import os
import subprocess
import sys
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from statistics import mean
from time import perf_counter
from types import SimpleNamespace

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/memory-service"))
from memsvc.v3.l4 import complete_query, policy, token_cost
from memsvc.v3.repository import MemoryV3Repository

BASE = "23e3791d9c3ed44bf0b1ab85da288057e1980b84"
SEED = """
INSERT INTO pg_temp.memory_items_v3
(id,logical_key,user_id,tenant_id,memory_type,subject,dimension,content,status,source_request)
SELECT md5(k)::uuid,k,u,t,kind,s,d,c,st,md5(k)::uuid FROM (VALUES
 ('risk','u','t','user_profile','投资画像','risk','只投低风险资产','active'),
 ('inferred','u','t','user_profile','投资画像','risk','推断激进型','active'),
 ('old','u','t','user_profile','投资画像','risk','激进型','superseded'),
 ('short','u','t','investment_preference','投资画像','style','今天偏好黄金','active'),
 ('prior','u','t','user_viewpoint','NVDA','valuation','估值偏贵','superseded'),
 ('view','u','t','user_viewpoint','NVDA','valuation','估值合理','active'),
 ('r','u','t','research_conclusion','NVDA','growth','推理需求增长','active'),
 ('gone','u','t','fact','NVDA','','已撤回条目','retracted'),
 ('expired','u','t','fact','NVDA','','过期条目','active'),
 ('weak','u','t','fact','NVDA','','弱证据','active'),
 ('other','other','t','fact','NVDA','','跨用户','active'),
 ('ten','u','other','fact','NVDA','','跨租户','active'),
 ('chip','u','t','fact','芯片','','先进封装供给紧张','active'),
 ('apple','u','t','fact','AAPL','','服务收入增长','active')
) AS v(k,u,t,kind,s,d,c,st);
UPDATE pg_temp.memory_items_v3 SET source_kind='user_inferred' WHERE logical_key='inferred';
UPDATE pg_temp.memory_items_v3 SET embedding=array_fill(0.1::real,ARRAY[1024])::vector WHERE logical_key='chip';
UPDATE pg_temp.memory_items_v3 SET valid_until=now()-interval '1 day' WHERE logical_key='expired';
UPDATE pg_temp.memory_items_v3 SET confidence=0.2 WHERE logical_key='weak';
UPDATE pg_temp.memory_items_v3 SET version=2 WHERE logical_key='view';
UPDATE pg_temp.memory_items_v3 SET logical_key='view' WHERE logical_key='prior';
UPDATE pg_temp.memory_items_v3 SET supersedes_id=(SELECT id FROM pg_temp.memory_items_v3 WHERE logical_key='view' AND status='superseded') WHERE logical_key='view' AND status='active';
INSERT INTO pg_temp.knowledge_nodes_v3(user_id,tenant_id,node_key,node_type,title)
SELECT 'u','t',k,kind,title FROM (VALUES ('stock:NVDA','stock','英伟达'),
 ('theme:算力','theme','算力'),('theme:无关','theme','无关邻居'),('stock:NVDA:stale','stock','失效页面')) v(k,kind,title);
INSERT INTO pg_temp.knowledge_documents_v3(user_id,tenant_id,node_id,version,title,summary,body,evidence)
SELECT 'u','t',n.id,2,n.title,'推理需求增长','正文',jsonb_build_array(jsonb_build_object('memory_item_id',m.id,'request_id',m.source_request))
FROM pg_temp.knowledge_nodes_v3 n JOIN pg_temp.memory_items_v3 m ON m.logical_key=CASE WHEN n.title='失效页面' THEN 'gone' ELSE 'r' END;
INSERT INTO pg_temp.knowledge_evidence_v3(id,document_id,memory_item_id,request_id)
SELECT row_number() over (),id,(evidence->0->>'memory_item_id')::uuid,(evidence->0->>'request_id')::uuid FROM pg_temp.knowledge_documents_v3;
INSERT INTO pg_temp.knowledge_edges_v3(id,user_id,tenant_id,from_node,to_node,relation,confidence,evidence)
SELECT row_number() over (),'u','t',a.id,b.id,'belongs_to',0.9,jsonb_build_array(m.id)
FROM pg_temp.knowledge_nodes_v3 a,pg_temp.knowledge_nodes_v3 b,pg_temp.memory_items_v3 m
WHERE a.title='英伟达' AND b.node_type='theme' AND m.logical_key='r';
"""
HISTORY = ["分析英伟达 NVDA 的投资价值", "重点分析估值"]
CASES = [
    ("新标的", "TSLA", [], [], "chat"),
    ("已讨论", "NVDA", [], ["估值合理", "stock:NVDA", "推理需求增长"], "chat"),
    ("追问", "如果未来 AI 算力需求下降呢？", HISTORY, ["估值合理", "stock:NVDA"], "chat"),
    ("代词", "它呢？", HISTORY, ["估值合理"], "chat"),
    ("切换", "分析 AAPL", HISTORY, ["服务收入增长"], "chat"),
    ("偏好", "投资偏好", [], [], "chat"),
    ("历史", "NVDA 历史观点变化", [], ["估值偏贵", "估值合理"], "chat"),
    ("关系", "NVDA 算力", [], ["stock:NVDA", "belongs_to"], "chat"),
    ("长句", "请分析" + "宏观条件下的" * 200 + "先进封装 和 芯片", [], ["先进封装供给紧张"], "chat"),
    ("研究", "NVDA", [], ["估值合理", "推理需求增长", "stock:NVDA"], "research"),
]

async def evaluate(repo, current):
    timings = defaultdict(list)

    def timed(name, method):
        async def call(*args, **kwargs):
            start = perf_counter()
            result = await method(*args, **kwargs)
            timings[name].append((perf_counter() - start) * 1000)
            return result
        return call

    for name in ("hybrid_search", "search_knowledge", "_profiles"):
        if hasattr(repo, name):
            setattr(repo, name, timed(name, getattr(repo, name)))

    durations, costs, ratios, profiles, duplicate, follow = [], [], [], [], [], []
    for name, query, history, expected, mode in CASES:
        start = perf_counter()
        q, task = complete_query(query, history) if current else (query, "")
        timings["task"].append((perf_counter() - start) * 1000)
        result = await repo.assemble_context(
            user_id="u", tenant_id="t", query=q, embedding=None, task_type=mode,
            budget=policy(mode).chars if current else 1800,
            **({"task_context": task} if current else {}),
        )
        durations.append((perf_counter()-start)*1000)
        text = result["text"]
        costs.append(token_cost(text))
        profiles.append("只投低风险资产" in text and "今天偏好黄金" not in text and "激进型" not in text)
        duplicate.append(text.count("推理需求增长") > 1 or text.count("只投低风险资产") > 1)
        if expected:
            ratios.append(sum(item in text for item in expected)/len(expected))
        if history:
            follow.append(all(item in text for item in expected) and ("NVDA" not in text if name=="切换" else True))
        if current:
            print(name, result["section_tokens"], flush=True)
            assert all(item in text for item in expected) and profiles[-1] and not duplicate[-1], text
            assert not any(item in text for item in ("跨用户","跨租户","过期条目","弱证据","失效页面","无关邻居","已撤回条目")), text
            assert ("估值偏贵" in text) == (name=="历史")
            assert name!="历史" or "已被更新" in text
            assert name!="切换" or "NVDA" not in text
            assert result["estimated_tokens"] == costs[-1] <= result["token_budget"]
            if "stock:NVDA" in text:
                assert result["knowledge_sources"][0]["version"] == 2
                assert result["knowledge_sources"][0]["evidence"][0]["request_id"]
    print("mean_ms_per_call", {k: round(mean(v), 4) for k, v in timings.items()})
    print("new" if current else "base", dict(hit=mean(r>0 for r in ratios), recall=mean(ratios),
          profile=mean(profiles), continuity=mean(follow), duplicate=mean(duplicate),
          tokens=mean(costs), ms=mean(durations)), flush=True)


async def run():
    source = subprocess.check_output(["git","show",BASE+":services/memory-service/memsvc/v3/repository.py"],cwd=ROOT)
    baseline = {"__package__":"memsvc.v3", "__name__":"memsvc.v3.baseline"}
    exec(compile(source,"baseline","exec"),baseline)
    pool = asyncio.Queue()
    connections = []

    @asynccontextmanager
    async def acquire():
        conn = await pool.get()
        try:
            yield conn
        finally:
            pool.put_nowait(conn)

    async def prepare():
        conn = await psycopg.AsyncConnection.connect(os.environ["MEMSVC_DATABASE_URL"],connect_timeout=5)
        connections.append(conn)
        await conn.execute("SET LOCAL statement_timeout='8s'")
        for table in ("memory_items_v3","knowledge_documents_v3","knowledge_nodes_v3",
                      "knowledge_edges_v3","knowledge_evidence_v3"):
            await conn.execute(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING DEFAULTS) ON COMMIT DROP")
        await conn.execute(SEED)
        pool.put_nowait(conn)

    try:
        await asyncio.gather(*(prepare() for _ in range(3)))
        store = SimpleNamespace(_pool=SimpleNamespace(acquire=acquire))
        await evaluate(baseline["MemoryV3Repository"](store), False)
        repo = MemoryV3Repository(store)
        await evaluate(repo, True)
        dense = await repo.assemble_context(user_id="u", tenant_id="t", query="半导体产能",
                                            embedding=[0.1]*1024)
        assert "先进封装供给紧张" in dense["text"]
        for user, tenant, marker in [("other", "t", "跨用户"), ("u", "other", "跨租户")]:
            isolated = await repo.assemble_context(user_id=user, tenant_id=tenant, query="NVDA", embedding=None)
            assert marker in isolated["text"] and "估值合理" not in isolated["text"]
            assert isolated["counts"] == dict(profile=0, knowledge=0, relevant_memories=1)
        print("dense and isolation probes passed")
    finally:
        for conn in connections:
            await conn.rollback()
            await conn.close()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run())

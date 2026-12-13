from __future__ import annotations

import json
import uuid
from typing import Any, Mapping, Sequence

from psycopg.rows import dict_row


def _vec(values: Sequence[float] | None) -> str | None:
    if values is None:
        return None
    return "[" + ",".join(f"{float(v):.8f}" for v in values) + "]"


class MemoryV3Repository:
    """V3 persistence. Uses the MemoryStore connection pool; all ownership stays in Memory DB."""

    def __init__(self, store: Any):
        self.store = store

    async def stats(self) -> dict[str, int]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT
                  (SELECT count(*) FROM transcript_refs) AS transcript_refs,
                  (SELECT count(*) FROM memory_items_v3 WHERE status='active') AS memories_active,
                  (SELECT count(*) FROM knowledge_nodes_v3) AS knowledge_nodes,
                  (SELECT count(*) FROM knowledge_documents_v3 WHERE is_current) AS knowledge_documents,
                  (SELECT count(*) FROM knowledge_events_v3) AS knowledge_events,
                  (SELECT count(*) FROM memory_jobs_v3 WHERE status='pending') AS jobs_pending,
                  (SELECT count(*) FROM memory_jobs_v3 WHERE status='dead') AS jobs_dead""")
                row=await cur.fetchone()
        return {k:int(v or 0) for k,v in dict(row or {}).items()}

    async def apply_schema(self) -> None:
        from pathlib import Path
        path = Path(__file__).resolve().parents[2] / "sql" / "migrations" / "003_memory_v3.sql"
        sql = path.read_text(encoding="utf-8")
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql)

    async def add_transcript_ref(self, *, request_id: str, user_id: str, tenant_id: str | None,
                                 conversation_id: str, turn: int, message_ids: Sequence[str],
                                 content_hash: str | None = None) -> dict[str, Any]:
        ids = list(message_ids or [])
        user_mid = ids[0] if ids else None
        assistant_mid = ids[1] if len(ids) > 1 else None
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""INSERT INTO transcript_refs
                  (request_id,user_id,tenant_id,conversation_id,turn,user_message_id,assistant_message_id,content_hash)
                  VALUES(%(rid)s::uuid,%(uid)s,%(tid)s,%(cid)s,%(turn)s,%(um)s::uuid,%(am)s::uuid,%(hash)s)
                  ON CONFLICT(request_id) DO UPDATE SET user_message_id=EXCLUDED.user_message_id,
                  assistant_message_id=EXCLUDED.assistant_message_id,content_hash=EXCLUDED.content_hash,
                  indexed_at=now() WHERE transcript_refs.user_id=EXCLUDED.user_id
                    AND transcript_refs.tenant_id IS NOT DISTINCT FROM EXCLUDED.tenant_id
                  RETURNING request_id""",
                  {"rid":request_id,"uid":user_id,"tid":tenant_id,"cid":conversation_id,
                   "turn":int(turn),"um":user_mid,"am":assistant_mid,"hash":content_hash})
                row = await cur.fetchone()
        if not row:
            raise PermissionError("request_id 已属于其他用户或租户")
        return dict(row)

    async def append_memory(self, *, event_key: str, user_id: str, tenant_id: str | None,
                            conversation_id: str | None, memory_type: str, subject: str,
                            dimension: str, stance: str, content: str, confidence: float,
                            source_kind: str, source_request: str | None,
                            evidence: list[dict[str, Any]], embedding: Sequence[float] | None,
                            logical_key: str | None = None) -> dict[str, Any]:
        if not logical_key:
            base_key = f"{memory_type}:{subject.strip().lower()}:{dimension.strip().lower()}"
            # Only stable preference/viewpoint dimensions should replace one another.
            # Episodes and conclusions are independent unless an explicit logical key is supplied.
            if memory_type in {"user_profile", "investment_preference", "user_viewpoint"} and subject and dimension:
                logical_key = base_key
            else:
                import hashlib
                digest = hashlib.sha256(content.strip().encode("utf-8")).hexdigest()[:16]
                logical_key = f"{base_key}:{digest}"
        logical_key = logical_key[:500] or f"{memory_type}:{uuid.uuid4()}"
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user_id + ":" + logical_key,))
                    await cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (event_key,))
                    await cur.execute("SELECT item_id FROM memory_events_v3 WHERE event_key=%s", (event_key,))
                    prior = await cur.fetchone()
                    if prior and prior.get("item_id"):
                        await cur.execute("SELECT id,version FROM memory_items_v3 WHERE id=%s", (prior["item_id"],))
                        existing = await cur.fetchone()
                        if existing:
                            return {"id": str(existing["id"]), "version": int(existing["version"]), "action": "duplicate"}
                    await cur.execute("SELECT id,version,content,source_kind,status FROM memory_items_v3 WHERE logical_key=%s AND user_id=%s ORDER BY version DESC LIMIT 1 FOR UPDATE", (logical_key,user_id))
                    old = await cur.fetchone()
                    if old and old.get("status") == "active" and str(old.get("content") or "").strip() == content.strip():
                        return {"id": str(old["id"]), "version": int(old["version"]), "action": "duplicate"}
                    # Inferred extraction must never overwrite a user-explicit statement.
                    if old and old.get("status") == "active" and old.get("source_kind") == "user_explicit" and source_kind != "user_explicit":
                        return {"id": str(old["id"]), "version": int(old["version"]), "action": "protected_explicit"}
                    version = int(old["version"])+1 if old else 1
                    await cur.execute("""INSERT INTO memory_items_v3
                      (logical_key,version,user_id,tenant_id,conversation_id,memory_type,subject,dimension,stance,
                       content,confidence,source_kind,source_request,evidence,supersedes_id,embedding)
                      VALUES(%(key)s,%(version)s,%(uid)s,%(tid)s,%(cid)s,%(type)s,%(subject)s,%(dimension)s,%(stance)s,
                       %(content)s,%(confidence)s,%(source)s,%(request)s::uuid,%(evidence)s::jsonb,%(old)s::uuid,%(vec)s::vector)
                      RETURNING id,version,created_at""", {
                        "key":logical_key,"version":version,"uid":user_id,"tid":tenant_id,"cid":conversation_id,
                        "type":memory_type,"subject":subject,"dimension":dimension,"stance":stance,
                        "content":content,"confidence":max(0,min(1,float(confidence))),"source":source_kind,
                        "request":source_request,"evidence":json.dumps(evidence,ensure_ascii=False),
                        "old":str(old["id"]) if old else None,"vec":_vec(embedding)})
                    new = await cur.fetchone()
                    if old and old.get("status") == "active":
                        await cur.execute("UPDATE memory_items_v3 SET status='superseded',valid_until=now() WHERE id=%s",(old["id"],))
                        await cur.execute("INSERT INTO memory_events_v3(event_key,user_id,tenant_id,item_id,event_type,payload) VALUES(%s,%s,%s,%s,'superseded',%s::jsonb) ON CONFLICT(event_key) DO NOTHING",
                            (event_key+":superseded",user_id,tenant_id,old["id"],json.dumps({"by":str(new["id"])})))
                    await cur.execute("INSERT INTO memory_events_v3(event_key,user_id,tenant_id,item_id,event_type,payload) VALUES(%s,%s,%s,%s,'created',%s::jsonb) ON CONFLICT(event_key) DO NOTHING",
                        (event_key,user_id,tenant_id,new["id"],json.dumps({"logical_key":logical_key,"version":version})))
                    await cur.execute("""INSERT INTO memory_jobs_v3(job_type,idempotency_key,user_id,tenant_id,payload)
                      VALUES('dream_candidate',%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING""",
                      ("dream_candidate:"+event_key,user_id,tenant_id,json.dumps({"event_key":event_key})))
        return {"id":str(new["id"]),"version":version,"action":"supersede" if old and old.get("status") == "active" else "insert"}

    async def hybrid_search(self, *, user_id: str, tenant_id: str | None, query: str,
                            embedding: Sequence[float] | None, top_k: int = 8,
                            kinds: Sequence[str] | None = None, topic: str | None = None,
                            sources: Sequence[str] | None = None,
                            time_from: str | None = None, time_to: str | None = None) -> list[dict[str, Any]]:
        # Candidate union + reciprocal-rank fusion; exact subject/alias is an independent recall path.
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""WITH dense_candidates AS (
                  SELECT id,content,memory_type,subject,dimension,stance,source_kind,source_request,confidence,created_at,
                         row_number() OVER(ORDER BY embedding <=> %(vec)s::vector) AS rnk,'dense' AS src
                  FROM memory_items_v3 WHERE user_id=%(uid)s AND status='active' AND embedding IS NOT NULL
                    AND %(vec)s::vector IS NOT NULL AND (tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                    AND (%(kinds)s::text[] IS NULL OR memory_type=ANY(%(kinds)s::text[]))
                    AND (%(topic)s::text IS NULL OR upper(subject)=upper(%(topic)s))
                    AND (%(sources)s::text[] IS NULL OR source_kind=ANY(%(sources)s::text[]))
                    AND (%(time_from)s::timestamptz IS NULL OR created_at >= %(time_from)s::timestamptz)
                    AND (%(time_to)s::timestamptz IS NULL OR created_at <= %(time_to)s::timestamptz)
                  ORDER BY embedding <=> %(vec)s::vector LIMIT %(fetch)s
                ), lexical_candidates AS (
                  SELECT id,content,memory_type,subject,dimension,stance,source_kind,source_request,confidence,created_at,
                         row_number() OVER(ORDER BY (CASE WHEN upper(subject)=upper(%(q)s) THEN 1 ELSE 0 END) DESC, similarity(content,%(q)s) DESC,created_at DESC) AS rnk,'lexical' AS src
                  FROM memory_items_v3 WHERE user_id=%(uid)s AND status='active'
                    AND (tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                    AND (%(kinds)s::text[] IS NULL OR memory_type=ANY(%(kinds)s::text[]))
                    AND (%(topic)s::text IS NULL OR upper(subject)=upper(%(topic)s))
                    AND (%(sources)s::text[] IS NULL OR source_kind=ANY(%(sources)s::text[]))
                    AND (%(time_from)s::timestamptz IS NULL OR created_at >= %(time_from)s::timestamptz)
                    AND (%(time_to)s::timestamptz IS NULL OR created_at <= %(time_to)s::timestamptz)
                    AND (content ILIKE '%%'||%(q)s||'%%' OR subject ILIKE '%%'||%(q)s||'%%' OR upper(subject)=upper(%(q)s))
                  ORDER BY (CASE WHEN upper(subject)=upper(%(q)s) THEN 1 ELSE 0 END) DESC,
                    similarity(content,%(q)s) DESC LIMIT %(fetch)s
                ), candidates AS (SELECT * FROM dense_candidates UNION ALL SELECT * FROM lexical_candidates), fused AS (
                  SELECT id,max(content) content,max(memory_type) memory_type,max(subject) subject,max(dimension) dimension,
                    max(stance) stance,max(source_kind) source_kind,max(source_request::text) source_request,
                    max(confidence) confidence,max(created_at) created_at,
                    sum(1.0/(60+rnk)) AS rrf_score FROM candidates GROUP BY id
                ) SELECT * FROM fused ORDER BY rrf_score DESC,created_at DESC LIMIT %(limit)s""",
                {"uid":user_id,"tid":tenant_id,"q":query,"vec":_vec(embedding),"fetch":max(top_k*4,20),"limit":top_k,
                 "kinds":list(kinds) if kinds else None,"topic":topic,"sources":list(sources) if sources else None,
                 "time_from":time_from,"time_to":time_to})
                rows = [dict(r) for r in await cur.fetchall()]
        for row in rows:
            row["id"] = str(row["id"])
            if row.get("source_request"):
                row["source_request"] = str(row["source_request"])
        return rows

    async def search_knowledge(self, *, user_id: str, tenant_id: str | None, query: str,
                               embedding: Sequence[float] | None, limit: int = 8) -> list[dict[str, Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""WITH dense AS (
                  SELECT d.id,d.node_id,d.title,d.summary,d.body,d.evidence,
                    row_number() OVER(ORDER BY d.embedding <=> %(vec)s::vector) AS rnk
                  FROM knowledge_documents_v3 d WHERE d.user_id=%(uid)s AND d.is_current
                    AND d.embedding IS NOT NULL AND %(vec)s::vector IS NOT NULL
                    AND (d.tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                  ORDER BY d.embedding <=> %(vec)s::vector LIMIT %(fetch)s
                ), lexical AS (
                  SELECT d.id,d.node_id,d.title,d.summary,d.body,d.evidence,
                    row_number() OVER(ORDER BY similarity(d.title||' '||d.summary||' '||d.body,%(q)s) DESC) AS rnk
                  FROM knowledge_documents_v3 d JOIN knowledge_nodes_v3 n ON n.id=d.node_id
                  WHERE d.user_id=%(uid)s AND d.is_current
                    AND (d.tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                    AND (d.title ILIKE '%%'||%(q)s||'%%' OR d.body ILIKE '%%'||%(q)s||'%%'
                         OR n.node_key ILIKE '%%'||%(q)s||'%%' OR EXISTS (SELECT 1 FROM unnest(n.aliases) AS alias(value) WHERE upper(alias.value)=upper(%(q)s)))
                  ORDER BY (CASE WHEN upper(n.node_key)=upper(%(q)s) THEN 1 ELSE 0 END) DESC,
                    similarity(d.title||' '||d.summary||' '||d.body,%(q)s) DESC LIMIT %(fetch)s
                ), fused AS (
                  SELECT id,node_id,max(title) title,max(summary) summary,max(body) body,(array_agg(evidence))[1] evidence,
                    sum(1.0/(60+rnk)) score FROM (
                      SELECT * FROM dense UNION ALL SELECT * FROM lexical
                    ) c GROUP BY id,node_id
                ) SELECT f.*,n.node_key,n.node_type FROM fused f JOIN knowledge_nodes_v3 n ON n.id=f.node_id
                  ORDER BY score DESC LIMIT %(limit)s""",
                  {"uid":user_id,"tid":tenant_id,"q":query,"vec":_vec(embedding),"fetch":max(limit*3,12),"limit":limit})
                docs=[dict(r) for r in await cur.fetchall()]
                # One-hop graph expansion: add neighboring node labels as navigable context, not raw full pages.
                if docs:
                    ids=[r["node_id"] for r in docs]
                    await cur.execute("""SELECT e.from_node AS anchor_node,n.title,n.node_key,e.relation,'out' AS direction,e.confidence
                      FROM knowledge_edges_v3 e JOIN knowledge_nodes_v3 n ON n.id=e.to_node
                      JOIN knowledge_documents_v3 nd ON nd.node_id=n.id AND nd.is_current
                      WHERE e.user_id=%s AND e.from_node=ANY(%s::uuid[]) AND e.tenant_id IS NOT DISTINCT FROM %s::text
                      UNION ALL
                      SELECT e.to_node AS anchor_node,n.title,n.node_key,e.relation,'in' AS direction,e.confidence
                      FROM knowledge_edges_v3 e JOIN knowledge_nodes_v3 n ON n.id=e.from_node
                      JOIN knowledge_documents_v3 nd ON nd.node_id=n.id AND nd.is_current
                      WHERE e.user_id=%s AND e.to_node=ANY(%s::uuid[]) AND e.tenant_id IS NOT DISTINCT FROM %s::text
                      ORDER BY confidence DESC LIMIT 12""",(user_id,ids,tenant_id,user_id,ids,tenant_id))
                    edges=[dict(r) for r in await cur.fetchall()]
                    for d in docs:
                        d["neighbors"]=[e for e in edges if str(e.get("anchor_node")) == str(d.get("node_id"))]
                        d["id"]=str(d["id"]); d["node_id"]=str(d["node_id"])
        return docs

    async def assemble_context(self, *, user_id: str, tenant_id: str | None, query: str,
                               embedding: Sequence[float] | None, budget: int = 1800,
                               task_type: str = "chat") -> dict[str, Any]:
        hits = await self.hybrid_search(user_id=user_id,tenant_id=tenant_id,query=query,embedding=embedding,top_k=16) if query.strip() else []
        priorities = {
            "research": {"research_conclusion": 4, "hypothesis": 3, "user_viewpoint": 2, "investment_preference": 1},
            "portfolio": {"user_profile": 4, "investment_preference": 3, "user_viewpoint": 2, "fact": 1},
            "chat": {"user_profile": 4, "investment_preference": 3, "user_viewpoint": 2, "research_conclusion": 1},
        }.get(task_type, {})
        hits = [row for row in hits if row.get("memory_type") not in ("user_profile", "investment_preference")]
        hits.sort(key=lambda row: (priorities.get(str(row.get("memory_type")), 0), float(row.get("rrf_score") or 0)), reverse=True)
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT content,confidence FROM memory_items_v3
                  WHERE user_id=%s AND status='active' AND memory_type IN ('user_profile','investment_preference')
                  AND tenant_id IS NOT DISTINCT FROM %s::text
                  ORDER BY confidence DESC,created_at DESC LIMIT 8""",(user_id,tenant_id))
                profiles=[dict(x) for x in await cur.fetchall()]
        docs = await self.search_knowledge(user_id=user_id,tenant_id=tenant_id,query=query,
                                           embedding=embedding,limit=6) if query.strip() else []
        # Small stable profile preload + task-relevant retrieval; no full profile dump.
        sections=[]
        if profiles:
            p="\n".join("- "+str(x["content"]) for x in profiles)
            sections.append("[USER_PROFILE]\n"+p)
        if docs:
            selected=docs[:4]
            sections.append("[KNOWLEDGE_INDEX]\n"+"\n".join(f"- {x['title']}（{x['node_key']}）：{x['summary'] or x['body'][:180]}" + ("；关联：" + ", ".join(n.get("title","") for n in x.get("neighbors",[])[:3]) if x.get("neighbors") else "") for x in selected))
        if hits:
            sections.append("[RELEVANT_MEMORIES]\n"+"\n".join(
                f"- [{x['memory_type']}|{x['subject'] or 'general'}|confidence={x['confidence']:.2f}] {x['content']} (source_request={x.get('source_request') or 'n/a'})" for x in hits[:8]))
        text="\n\n".join(sections)
        if len(text)>budget:
            text=text[:budget].rsplit("\n",1)[0]+"…"
        return {"text":text,"chars":len(text),"budget":budget,"task_type":task_type,
                "counts":{"profile":len(profiles),"knowledge":len(docs),"relevant_memories":len(hits)},
                "provenance":"When source_request is present, resolve transcript_refs against API Service before quoting; L1 original messages remain authoritative."}


    async def claim_jobs(self, *, worker_id: str, limit: int = 4, lease_seconds: int = 180,
                         job_types: Sequence[str] | None = None) -> list[dict[str, Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""WITH picked AS (
                  SELECT id FROM memory_jobs_v3 WHERE
                    ((status='pending' AND available_at<=now()) OR (status='running' AND locked_until<now()))
                    AND (%s::text[] IS NULL OR job_type=ANY(%s::text[]))
                  ORDER BY available_at,id FOR UPDATE SKIP LOCKED LIMIT %s
                ) UPDATE memory_jobs_v3 j SET status='running',attempts=j.attempts+1,
                  locked_by=%s,locked_until=now()+make_interval(secs=>%s),updated_at=now()
                  FROM picked WHERE j.id=picked.id RETURNING j.id,j.job_type,j.user_id,j.tenant_id,j.payload,j.attempts,j.checkpoint""",
                  (list(job_types) if job_types else None,list(job_types) if job_types else None,
                   max(1,int(limit)),worker_id,max(30,int(lease_seconds))))
                return [dict(r) for r in await cur.fetchall()]

    async def finish_job(self, *, job_id: int, ok: bool, error: str | None = None,
                         retry_seconds: int = 60) -> None:
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    if ok:
                        await cur.execute("""UPDATE memory_jobs_v3 SET status='done',locked_by=NULL,locked_until=NULL,
                          last_error=NULL,updated_at=now() WHERE id=%s RETURNING job_type,user_id,tenant_id""",(job_id,))
                        finished=await cur.fetchone()
                        if finished and finished["job_type"] in ("dream_candidate","dream_reconcile"):
                            await cur.execute("""SELECT max(e.event_id) AS latest_event_id
                              FROM memory_events_v3 e LEFT JOIN dreaming_cursors_v3 c ON c.user_id=e.user_id
                              WHERE e.user_id=%s AND e.event_id>coalesce(c.last_event_id,0)""",
                              (finished["user_id"],))
                            pending=await cur.fetchone()
                            latest=int(pending["latest_event_id"] or 0) if pending else 0
                            if latest:
                                key=f"dream-followup:{finished['user_id']}:{latest}"
                                await cur.execute("""INSERT INTO memory_jobs_v3(job_type,idempotency_key,user_id,tenant_id,payload)
                                  VALUES('dream_reconcile',%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING""",
                                  (key,finished["user_id"],finished["tenant_id"],json.dumps({"user_id":finished["user_id"],"mode":"followup"})))
                    else:
                        await cur.execute("""UPDATE memory_jobs_v3 SET
                          status=CASE WHEN attempts>=max_attempts THEN 'dead' ELSE 'pending' END,
                          available_at=now()+make_interval(secs=>%s),locked_by=NULL,locked_until=NULL,
                          last_error=%s,updated_at=now() WHERE id=%s""",
                          (max(10,int(retry_seconds)),(error or '')[:2000],job_id))

    async def events_since(self, *, user_id: str, after_event_id: int, limit: int = 100) -> list[dict[str,Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT e.event_id,e.event_key,e.item_id,e.event_type,e.payload,e.created_at,
                  i.logical_key,i.version,i.memory_type,i.subject,i.dimension,i.stance,i.content,i.confidence,
                  i.source_kind,i.source_request,i.evidence,i.status
                  FROM memory_events_v3 e LEFT JOIN memory_items_v3 i ON i.id=e.item_id
                  WHERE e.user_id=%s AND e.event_id>%s ORDER BY e.event_id LIMIT %s""",
                  (user_id,max(0,int(after_event_id)),max(1,int(limit))))
                rows=[dict(r) for r in await cur.fetchall()]
        for r in rows:
            if r.get('item_id'): r['item_id']=str(r['item_id'])
            if r.get('source_request'): r['source_request']=str(r['source_request'])
        return rows

    async def users_with_pending_events(self, *, limit: int = 500) -> list[dict[str,Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT e.user_id,max(e.tenant_id) AS tenant_id,max(e.event_id) AS latest_event_id
                  FROM memory_events_v3 e LEFT JOIN dreaming_cursors_v3 c ON c.user_id=e.user_id
                  WHERE e.event_id>coalesce(c.last_event_id,0)
                  GROUP BY e.user_id ORDER BY max(e.event_id) DESC LIMIT %s""",(max(1,int(limit)),))
                return [dict(r) for r in await cur.fetchall()]

    async def get_cursor(self, *, user_id: str) -> int:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT last_event_id FROM dreaming_cursors_v3 WHERE user_id=%s",(user_id,))
                row=await cur.fetchone()
        return int(row[0]) if row else 0

    async def advance_cursor(self, *, user_id: str, event_id: int, error: str | None = None) -> None:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""INSERT INTO dreaming_cursors_v3(user_id,last_event_id,last_run_at,last_success_at,status,last_error)
                  VALUES(%s,%s,now(),CASE WHEN %s::text IS NULL THEN now() ELSE NULL END,CASE WHEN %s::text IS NULL THEN 'idle' ELSE 'error' END,%s::text)
                  ON CONFLICT(user_id) DO UPDATE SET last_event_id=GREATEST(dreaming_cursors_v3.last_event_id,EXCLUDED.last_event_id),
                  last_run_at=now(),last_success_at=CASE WHEN EXCLUDED.last_error IS NULL THEN now() ELSE dreaming_cursors_v3.last_success_at END,
                  status=EXCLUDED.status,last_error=EXCLUDED.last_error,updated_at=now()""",
                  (user_id,event_id,error,error,error))

    async def retract_item(self, *, item_id: str, user_id: str, tenant_id: str | None, event_key: str) -> bool:
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("UPDATE memory_items_v3 SET status='retracted',valid_until=now() WHERE id=%s::uuid AND user_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text AND status='active' RETURNING id,tenant_id",(item_id,user_id,tenant_id))
                    row=await cur.fetchone()
                    if not row: return False
                    await cur.execute("INSERT INTO memory_events_v3(event_key,user_id,tenant_id,item_id,event_type,payload) VALUES(%s,%s,%s,%s,'retracted','{}'::jsonb) ON CONFLICT(event_key) DO NOTHING",(event_key,user_id,row["tenant_id"],item_id))
                    await cur.execute("""INSERT INTO memory_jobs_v3(job_type,idempotency_key,user_id,tenant_id,payload)
                      VALUES('dream_reconcile',%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING""",
                      (f"dream-retract:{event_key}",user_id,row["tenant_id"],json.dumps({"user_id":user_id,"mode":"reconcile_retraction"})))
        return True

    async def upsert_knowledge(self, *, user_id: str, tenant_id: str | None, node_key: str,
                               node_type: str, title: str, body: str, summary: str,
                               embedding: Sequence[float] | None, evidence: list[dict[str,Any]],
                               edges: list[dict[str,Any]] | None = None,
                               aliases: Sequence[str] | None = None,
                               source_batch_key: str | None = None) -> dict[str,Any]:
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("""INSERT INTO knowledge_nodes_v3(user_id,tenant_id,node_key,node_type,title,aliases)
                      VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(user_id,node_key) DO UPDATE SET title=EXCLUDED.title,
                      node_type=EXCLUDED.node_type,aliases=EXCLUDED.aliases,updated_at=now() RETURNING id""",
                      (user_id,tenant_id,node_key,node_type,title,list(aliases or [])))
                    node=await cur.fetchone()
                    if source_batch_key:
                        await cur.execute("SELECT id,version FROM knowledge_documents_v3 WHERE node_id=%s AND source_batch_key=%s",(node["id"],source_batch_key))
                        prior_doc=await cur.fetchone()
                        if prior_doc:
                            return {"node_id":str(node["id"]),"document_id":str(prior_doc["id"]),"version":int(prior_doc["version"]),"action":"duplicate"}
                    await cur.execute("SELECT coalesce(max(version),0)+1 AS next_version FROM knowledge_documents_v3 WHERE node_id=%s",(node["id"],))
                    version=(await cur.fetchone())["next_version"]
                    await cur.execute("UPDATE knowledge_documents_v3 SET is_current=false WHERE node_id=%s AND is_current",(node["id"],))
                    await cur.execute("""INSERT INTO knowledge_documents_v3(user_id,tenant_id,node_id,version,title,body,summary,evidence,embedding,source_batch_key)
                      VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::vector,%s) RETURNING id""",
                      (user_id,tenant_id,node["id"],version,title,body,summary,json.dumps(evidence,ensure_ascii=False),_vec(embedding),source_batch_key))
                    doc=await cur.fetchone()
                    for ev in evidence:
                        await cur.execute("""INSERT INTO knowledge_evidence_v3(document_id,memory_item_id,request_id,evidence_role,excerpt)
                          VALUES(%s,%s::uuid,%s::uuid,%s,%s) ON CONFLICT DO NOTHING""",
                          (doc["id"],ev.get("memory_item_id"),ev.get("request_id"),ev.get("role","supports"),ev.get("excerpt","")))
                    for edge in edges or []:
                        await cur.execute("SELECT id FROM knowledge_nodes_v3 WHERE user_id=%s AND node_key=%s",(user_id,edge["to_node_key"]))
                        target=await cur.fetchone()
                        if not target: continue
                        await cur.execute("""INSERT INTO knowledge_edges_v3(user_id,tenant_id,from_node,to_node,relation,confidence,evidence)
                          VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT(from_node,to_node,relation)
                          DO UPDATE SET confidence=EXCLUDED.confidence,evidence=EXCLUDED.evidence""",
                          (user_id,tenant_id,node["id"],target["id"],edge["relation"],edge.get("confidence",0.8),json.dumps(edge.get("evidence",[]))))
                    page_event_key=f"knowledge:{source_batch_key}:{node_key}" if source_batch_key else f"knowledge-doc:{doc['id']}"
                    page_event_type="published" if int(version)==1 else "updated"
                    await cur.execute("""INSERT INTO knowledge_events_v3(event_key,user_id,tenant_id,node_id,event_type,payload)
                      VALUES(%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT(event_key) DO NOTHING""",
                      (page_event_key,user_id,tenant_id,node["id"],page_event_type,
                       json.dumps({"document_id":str(doc["id"]),"version":int(version),"source_batch_key":source_batch_key})))
        return {"node_id":str(node["id"]),"document_id":str(doc["id"]),"version":version}

    async def relevant_knowledge_pages(self, *, user_id: str, tenant_id: str | None,
                                       subjects: Sequence[str], limit: int = 12) -> list[dict[str,Any]]:
        terms=[str(x).strip()[:100] for x in subjects if str(x).strip()]
        if not terms: return []
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT n.node_key,n.node_type,n.title,n.aliases,d.summary,d.body,d.evidence,d.version
                  FROM knowledge_nodes_v3 n JOIN knowledge_documents_v3 d ON d.node_id=n.id AND d.is_current
                  WHERE n.user_id=%s AND n.tenant_id IS NOT DISTINCT FROM %s::text
                    AND d.tenant_id IS NOT DISTINCT FROM %s::text
                    AND EXISTS (SELECT 1 FROM unnest(%s::text[]) q(term)
                      WHERE n.node_key ILIKE '%%'||q.term||'%%' OR n.title ILIKE '%%'||q.term||'%%'
                        OR EXISTS (SELECT 1 FROM unnest(n.aliases) a(value) WHERE upper(a.value)=upper(q.term)))
                  ORDER BY d.created_at DESC LIMIT %s""",(user_id,tenant_id,tenant_id,terms,max(1,int(limit))))
                rows=[dict(r) for r in await cur.fetchall()]
        for row in rows:
            row["body"]=str(row.get("body") or "")[:1800]
        return rows

    async def archive_knowledge_page(self, *, user_id: str, tenant_id: str | None,
                                     node_key: str, event_key: str) -> bool:
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT id FROM knowledge_nodes_v3 WHERE user_id=%s AND node_key=%s AND tenant_id IS NOT DISTINCT FROM %s::text",(user_id,node_key,tenant_id))
                    node=await cur.fetchone()
                    if not node: return False
                    await cur.execute("""UPDATE knowledge_documents_v3 SET is_current=false
                      WHERE node_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text AND is_current""",(node[0],tenant_id))
                    changed=cur.rowcount>0
                    if changed:
                        await cur.execute("UPDATE knowledge_nodes_v3 SET updated_at=now() WHERE id=%s",(node[0],))
                        await cur.execute("""INSERT INTO knowledge_events_v3(event_key,user_id,tenant_id,node_id,event_type,payload)
                          VALUES(%s,%s,%s,%s,'archived','{}'::jsonb) ON CONFLICT(event_key) DO NOTHING""",
                          (event_key,user_id,tenant_id,node[0]))
        return changed

    async def get_knowledge_page(self, *, user_id: str, tenant_id: str | None, node_key: str) -> dict[str,Any] | None:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT n.node_key,n.node_type,n.title,n.aliases,d.version,d.body,d.summary,d.evidence,d.created_at
                  FROM knowledge_nodes_v3 n JOIN knowledge_documents_v3 d ON d.node_id=n.id AND d.is_current
                  WHERE n.user_id=%s AND n.node_key=%s AND n.tenant_id IS NOT DISTINCT FROM %s::text
                    AND d.tenant_id IS NOT DISTINCT FROM %s::text LIMIT 1""",(user_id,node_key,tenant_id,tenant_id))
                row=await cur.fetchone()
        return dict(row) if row else None

    async def list_knowledge_pages(self, *, user_id: str, tenant_id: str | None, limit: int = 20) -> list[dict[str,Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT n.node_key,n.node_type,n.title,d.summary,d.version,d.created_at
                  FROM knowledge_nodes_v3 n JOIN knowledge_documents_v3 d ON d.node_id=n.id AND d.is_current
                  WHERE n.user_id=%s AND n.tenant_id IS NOT DISTINCT FROM %s::text
                    AND d.tenant_id IS NOT DISTINCT FROM %s::text
                  ORDER BY d.created_at DESC LIMIT %s""",(user_id,tenant_id,tenant_id,max(1,int(limit))))
                return [dict(r) for r in await cur.fetchall()]

    async def conversation_overview(self, *, user_id: str, tenant_id: str | None,
                                    conversation_id: str) -> dict[str,Any]:
        """会话集合事实：轮次数、讨论过的标的、最近一条结论。

        全部来自 V3：轮次用 ``transcript_refs``，标的与结论用 ``memory_items_v3``。
        不依赖已删除的 V2 表。
        """
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT count(*) AS turn_count, max(created_at) AS last_turn_at
                  FROM transcript_refs
                  WHERE user_id=%s AND conversation_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text""",
                  (user_id,conversation_id,tenant_id))
                counts = dict(await cur.fetchone() or {})
                await cur.execute("""SELECT subject, max(dimension) AS dimension, count(*) AS note_count
                  FROM memory_items_v3
                  WHERE user_id=%s AND conversation_id=%s AND status='active'
                    AND tenant_id IS NOT DISTINCT FROM %s::text AND coalesce(subject,'') <> ''
                  GROUP BY subject ORDER BY count(*) DESC, subject LIMIT 40""",
                  (user_id,conversation_id,tenant_id))
                subjects = [dict(r) for r in await cur.fetchall()]
                await cur.execute("""SELECT memory_type, subject, content, created_at
                  FROM memory_items_v3
                  WHERE user_id=%s AND conversation_id=%s AND status='active'
                    AND tenant_id IS NOT DISTINCT FROM %s::text
                    AND memory_type IN ('episode','research_conclusion','hypothesis')
                  ORDER BY created_at DESC LIMIT 1""",
                  (user_id,conversation_id,tenant_id))
                conclusion = await cur.fetchone()
        return {
            "turn_count": int(counts.get("turn_count") or 0),
            "last_turn_at": counts.get("last_turn_at"),
            "topics": subjects,
            "last_conclusion": dict(conclusion) if conclusion else None,
        }

    async def add_knowledge_edges(self, *, user_id: str, tenant_id: str | None,
                                  from_node_key: str, edges: list[dict[str,Any]]) -> int:
        count=0
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT id FROM knowledge_nodes_v3 WHERE user_id=%s AND node_key=%s",(user_id,from_node_key))
                    source=await cur.fetchone()
                    if not source: return 0
                    for edge in edges:
                        await cur.execute("SELECT id FROM knowledge_nodes_v3 WHERE user_id=%s AND node_key=%s",(user_id,edge["to_node_key"]))
                        target=await cur.fetchone()
                        if not target: continue
                        await cur.execute("""INSERT INTO knowledge_edges_v3(user_id,tenant_id,from_node,to_node,relation,confidence,evidence)
                          VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT(from_node,to_node,relation)
                          DO UPDATE SET confidence=EXCLUDED.confidence,evidence=EXCLUDED.evidence""",
                          (user_id,tenant_id,source[0],target[0],edge["relation"],edge.get("confidence",0.8),json.dumps(edge.get("evidence",[]))))
                        count+=1
        return count

    async def get_job(self, *, job_id: int, user_id: str, tenant_id: str) -> dict[str,Any] | None:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT id,job_type,status,attempts,max_attempts,last_error,created_at,updated_at
                  FROM memory_jobs_v3 WHERE id=%s AND user_id=%s AND tenant_id=%s""",(job_id,user_id,tenant_id))
                row=await cur.fetchone()
        if row:
            row["id"]=int(row["id"])
        return dict(row) if row else None

    async def enqueue(self, *, job_type: str, idempotency_key: str, user_id: str,
                      tenant_id: str | None, payload: Mapping[str,Any]) -> int | None:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""INSERT INTO memory_jobs_v3(job_type,idempotency_key,user_id,tenant_id,payload)
                  VALUES(%s,%s,%s,%s,%s::jsonb) ON CONFLICT(idempotency_key) DO NOTHING RETURNING id""",
                  (job_type,idempotency_key,user_id,tenant_id,json.dumps(dict(payload),ensure_ascii=False)))
                row=await cur.fetchone()
        return int(row[0]) if row else None

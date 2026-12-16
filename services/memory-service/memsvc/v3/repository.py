from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from psycopg.rows import dict_row

from .l4 import keywords, pack_context
from .semantics import Scope, aliases, canonical, dimension_key, entities, wants_history


def _source_time(evidence):
    if not isinstance(evidence, list) or not evidence or not isinstance(evidence[0], dict):
        return None
    try:
        stamp = datetime.fromisoformat(str(evidence[0].get("created_at")))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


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
                  (SELECT count(*) FROM memory_items_v3 WHERE status='active') AS memories_active,
                  (SELECT count(*) FROM knowledge_nodes_v3) AS knowledge_nodes,
                  (SELECT count(*) FROM knowledge_documents_v3 WHERE is_current) AS knowledge_documents,
                  (SELECT count(*) FROM knowledge_events_v3) AS knowledge_events,
                  (SELECT count(*) FROM memory_jobs_v3 WHERE status='pending') AS jobs_pending,
                  (SELECT count(*) FROM memory_jobs_v3 WHERE status='dead') AS jobs_dead,
                  (SELECT extract(epoch FROM now()-min(created_at)) FROM memory_jobs_v3 WHERE status='pending') AS oldest_pending_seconds,
                  (SELECT count(*) FROM memory_events_v3 e LEFT JOIN dreaming_cursors_v3 c
                    ON c.tenant_id=e.tenant_id AND c.user_id=e.user_id
                    WHERE e.event_id>coalesce(c.last_event_id,0)) AS dream_pending_events,
                  (SELECT to_regclass('transcript_turns_v3') IS NOT NULL) AS l1_turn_index""")
                row=await cur.fetchone()
        return {k:int(v or 0) for k,v in dict(row or {}).items()}

    async def apply_schema(self) -> None:
        # 启动时应用的是当前形状的建表脚本，而不是历史迁移 003——
        # 003 里还留着已删除的 transcript_refs 建表语句，重放会把表建回来。
        from pathlib import Path
        path = Path(__file__).resolve().parents[2] / "sql" / "schema.sql"
        sql = path.read_text(encoding="utf-8")
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT to_regclass('memory_items_v3') IS NOT NULL")
                if (await cur.fetchone())[0]:
                    await cur.execute("SELECT count(*) FROM memory_v3_schema_version WHERE version BETWEEN 7 AND 10")
                    if (await cur.fetchone())[0] != 4:
                        raise RuntimeError("现有 Memory V3 库须先执行 007–010 迁移")
                await cur.execute(sql)

    async def upsert_transcript_turn(self, *, request_id: str, user_id: str, tenant_id: str,
                                     conversation_id: str, turn: int, index_text: str,
                                     embedding: Sequence[float] | None,
                                     user_message_id: str | None = None,
                                     assistant_message_id: str | None = None,
                                     created_at: str | None = None) -> None:
        """Store only a bounded retrieval index. Full messages remain in API Service."""
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""INSERT INTO transcript_turns_v3
                  (request_id,user_id,tenant_id,conversation_id,turn,user_message_id,assistant_message_id,index_text,embedding,created_at,indexed_at)
                  VALUES(%s::uuid,%s,%s,%s,%s,%s::uuid,%s::uuid,%s,%s::vector,coalesce(%s::timestamptz,now()),now())
                  ON CONFLICT(request_id) DO UPDATE SET
                    user_id=EXCLUDED.user_id,tenant_id=EXCLUDED.tenant_id,
                    conversation_id=EXCLUDED.conversation_id,turn=EXCLUDED.turn,
                    user_message_id=EXCLUDED.user_message_id,assistant_message_id=EXCLUDED.assistant_message_id,
                    index_text=EXCLUDED.index_text,embedding=coalesce(EXCLUDED.embedding,transcript_turns_v3.embedding),
                    created_at=EXCLUDED.created_at,indexed_at=now()
                  WHERE transcript_turns_v3.user_id=EXCLUDED.user_id
                    AND transcript_turns_v3.tenant_id=EXCLUDED.tenant_id""",
                  (request_id,user_id,tenant_id,conversation_id,int(turn),user_message_id,assistant_message_id,
                   index_text,_vec(embedding),created_at))

    async def search_transcript_turns(self, *, user_id: str, tenant_id: str,
                                      query: str, embedding: Sequence[float] | None,
                                      conversation_id: str | None = None,
                                      limit: int = 5) -> list[dict[str, Any]]:
        import re
        terms=[]
        for part in re.findall(r"[0-9A-Za-z]+|[\u4e00-\u9fff]{2,}", query or ""):
            if part not in terms:
                terms.append(part)
        terms=terms[:12]
        patterns=["%"+x.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%" for x in terms]
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""WITH dense AS (
                  SELECT request_id,1.0/(60+row_number() OVER(ORDER BY embedding <=> %(vec)s::vector)) AS score
                  FROM transcript_turns_v3 WHERE user_id=%(uid)s AND tenant_id=%(tid)s
                    AND %(vec)s::vector IS NOT NULL AND embedding IS NOT NULL AND embedding <=> %(vec)s::vector <= 0.65
                    AND (%(conv)s::text IS NULL OR conversation_id=%(conv)s)
                  ORDER BY embedding <=> %(vec)s::vector LIMIT %(fetch)s
                ), lexical AS (
                  SELECT request_id,1.0/(60+row_number() OVER(ORDER BY
                    (SELECT count(*) FROM unnest(%(terms)s::text[]) t WHERE index_text ILIKE '%%'||t||'%%') DESC,
                    created_at DESC)) AS score
                  FROM transcript_turns_v3 WHERE user_id=%(uid)s AND tenant_id=%(tid)s
                    AND (%(conv)s::text IS NULL OR conversation_id=%(conv)s)
                    AND cardinality(%(patterns)s::text[])>0
                    AND index_text ILIKE ANY(%(patterns)s::text[])
                  ORDER BY (SELECT count(*) FROM unnest(%(terms)s::text[]) t WHERE index_text ILIKE '%%'||t||'%%') DESC,
                    created_at DESC LIMIT %(fetch)s
                ), fused AS (
                  SELECT request_id,sum(score) AS score FROM
                    (SELECT * FROM dense UNION ALL SELECT * FROM lexical) c GROUP BY request_id
                ) SELECT t.request_id::text,t.conversation_id,t.turn,t.created_at,t.index_text,f.score
                  FROM fused f JOIN transcript_turns_v3 t USING(request_id)
                  WHERE t.user_id=%(uid)s AND t.tenant_id=%(tid)s
                  ORDER BY f.score DESC,t.created_at DESC LIMIT %(limit)s""",
                  {"uid":user_id,"tid":tenant_id,"vec":_vec(embedding),"conv":conversation_id,
                   "terms":terms,"patterns":patterns or None,"fetch":max(limit*4,20),"limit":max(1,min(int(limit),20))})
                return [dict(row) for row in await cur.fetchall()]

    async def previous_company(self, user_id, tenant_id, conversation_id, timestamp, query):
        """Resolve ellipsis from user turns only. Across sessions require two shared metrics."""
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT request_id,conversation_id,index_text FROM transcript_turns_v3
                    WHERE user_id=%s AND tenant_id=%s AND created_at < %s::timestamptz
                    AND created_at >= %s::timestamptz - interval '120 days'
                    ORDER BY created_at DESC LIMIT 5""", (user_id, tenant_id, timestamp, timestamp))
                turns = await cur.fetchall()
        for turn in turns:
            text = turn["index_text"].split("\n助手：", 1)[0]
            if (turn is turns[0] and "季度" in query and "看下来" in query and not entities(text)):
                # A follow-up may refer to the immediately preceding anchored report.
                async with self.store._pool.acquire() as conn:
                    async with conn.cursor() as cur:
                        await cur.execute("""SELECT DISTINCT subject FROM memory_items_v3
                            WHERE tenant_id=%s AND user_id=%s AND source_request=%s
                            AND status='active' AND memory_type='fact' AND dimension LIKE 'report:%%'
                            AND source_kind='user_explicit' AND evidence->0->>'anchor_request' IS NOT NULL""",
                            (tenant_id, user_id, turn["request_id"]))
                        subjects = await cur.fetchall()
                if len(subjects) == 1:
                    return subjects[0][0], str(turn["request_id"])
            if turn["conversation_id"] != conversation_id and len(Scope(text).metrics & Scope(query).metrics) < 2:
                break
            names = entities(text)
            if names:
                if len(names) == 1 and "000001" not in names:
                    return names.pop(), str(turn["request_id"])
                break
        return None, None

    async def append_memory(self, *, event_key: str, user_id: str, tenant_id: str | None,
                            conversation_id: str | None, memory_type: str, subject: str,
                            dimension: str, stance: str, content: str, confidence: float,
                            source_kind: str, source_request: str | None,
                            evidence: list[dict[str, Any]], embedding: Sequence[float] | None,
                            logical_key: str | None = None, expected_id: str | None = None,
                            restates_position: bool = False) -> dict[str, Any]:
        subject = canonical(subject)
        if memory_type == "user_viewpoint":
            dimension = dimension_key(dimension) or "fundamental"
        if not logical_key:
            base_key = f"{memory_type}:{subject.strip().lower()}:{dimension.strip().lower()}"
            # Stable dimensions and period-specific metrics replace their own versions.
            # Episodes and conclusions are independent unless an explicit logical key is supplied.
            if subject and dimension and (memory_type in {"user_profile", "investment_preference", "user_viewpoint"}
                                          or (memory_type == "fact" and dimension.startswith("report:"))):
                logical_key = base_key
            else:
                import hashlib
                digest = hashlib.sha256(content.strip().encode("utf-8")).hexdigest()[:16]
                logical_key = f"{base_key}:{digest}"
        logical_key = logical_key[:500] or f"{memory_type}:{uuid.uuid4()}"
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    scope_key = (tenant_id or "") + ":" + user_id + ":" + logical_key
                    await cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (scope_key,))
                    await cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ((tenant_id or "") + ":" + user_id + ":event:" + event_key,))
                    await cur.execute("SELECT item_id FROM memory_events_v3 WHERE event_key=%s AND user_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text", (event_key,user_id,tenant_id))
                    prior = await cur.fetchone()
                    if prior and prior.get("item_id"):
                        await cur.execute("SELECT id,version FROM memory_items_v3 WHERE id=%s AND user_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text", (prior["item_id"],user_id,tenant_id))
                        existing = await cur.fetchone()
                        if existing:
                            return {"id": str(existing["id"]), "version": int(existing["version"]), "action": "duplicate"}
                    # Older extraction events were keyed by model-generated content.
                    # Replaying their source under the stable slot key must not add
                    # another version, even when the old item was later superseded.
                    if event_key.startswith("extract:") and memory_type == "user_viewpoint" and subject and source_request:
                        await cur.execute("""SELECT id,version FROM memory_items_v3
                          WHERE user_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text
                            AND logical_key=%s AND source_request=%s::uuid
                          ORDER BY version DESC LIMIT 1""", (user_id,tenant_id,logical_key,source_request))
                        existing = await cur.fetchone()
                        if existing:
                            return {"id": str(existing["id"]), "version": int(existing["version"]), "action": "duplicate"}
                    await cur.execute("SELECT id,version,content,stance,source_kind,status,evidence FROM memory_items_v3 WHERE logical_key=%s AND user_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text ORDER BY version DESC LIMIT 1 FOR UPDATE", (logical_key,user_id,tenant_id))
                    old = await cur.fetchone()
                    if expected_id and (not old or str(old["id"]) != expected_id or old["status"] != "active"):
                        return {"action": "stale"}
                    # Delayed jobs must not reverse a newer explicit correction.
                    if old and old["status"] == "active" and event_key.startswith("extract:"):
                        before = _source_time(old["evidence"])
                        after = _source_time(evidence)
                        if before and after and after < before:
                            return {"id": str(old["id"]), "version": old["version"], "action": "stale"}
                    if old and old.get("status") == "active" and str(old.get("content") or "").strip() == content.strip():
                        return {"id": str(old["id"]), "version": int(old["version"]), "action": "duplicate"}
                    if (old and old["status"] == "active" and restates_position and stance
                            and old["stance"] == stance and old["source_kind"] == source_kind):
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
                        await cur.execute("INSERT INTO memory_events_v3(event_key,user_id,tenant_id,item_id,event_type,payload) VALUES(%s,%s,%s,%s,'superseded',%s::jsonb) ON CONFLICT DO NOTHING",
                            (event_key+":superseded",user_id,tenant_id,old["id"],json.dumps({"by":str(new["id"])})))
                    await cur.execute("INSERT INTO memory_events_v3(event_key,user_id,tenant_id,item_id,event_type,payload) VALUES(%s,%s,%s,%s,'created',%s::jsonb) ON CONFLICT DO NOTHING",
                        (event_key,user_id,tenant_id,new["id"],json.dumps({"logical_key":logical_key,"version":version})))
        return {"id":str(new["id"]),"version":version,"action":"supersede" if old and old.get("status") == "active" else "insert"}

    async def hybrid_search(self, *, user_id: str, tenant_id: str | None, query: str,
                            embedding: Sequence[float] | None, top_k: int = 8,
                            kinds: Sequence[str] | None = None, topic: str | None = None,
                            sources: Sequence[str] | None = None,
                            time_from: str | None = None, time_to: str | None = None, l4: bool = False) -> list[dict[str, Any]]:
        # Candidate union + reciprocal-rank fusion; exact subject/alias is an independent recall path.
        scope = Scope(query)
        names = aliases(scope.keys)
        fetch = max(top_k * 4, 40)
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""WITH dense_candidates AS (
                  SELECT id,content,memory_type,subject,dimension,stance,source_kind,source_request,confidence,created_at,
                         row_number() OVER(ORDER BY embedding <=> %(vec)s::vector) AS rnk,'dense' AS src
                  FROM memory_items_v3 WHERE user_id=%(uid)s AND status='active'
                    AND (NOT %(l4)s OR (confidence>=0.65 AND source_request IS NOT NULL AND valid_from<=now()
                         AND (valid_until IS NULL OR valid_until>now())
                         AND (memory_type NOT IN ('investment_preference','user_profile') OR source_kind='user_explicit'))) AND embedding IS NOT NULL
                    AND embedding <=> %(vec)s::vector <= 0.65
                    AND %(vec)s::vector IS NOT NULL AND (tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                    AND (%(kinds)s::text[] IS NULL OR memory_type=ANY(%(kinds)s::text[]))
                    AND (%(topics)s::text[] IS NULL OR upper(subject)=ANY(%(topics)s::text[]))
                    AND (%(names)s::text[] IS NULL OR upper(subject)=ANY(%(names)s::text[]))
                    AND (%(sources)s::text[] IS NULL OR source_kind=ANY(%(sources)s::text[]))
                    AND (%(time_from)s::timestamptz IS NULL OR created_at >= %(time_from)s::timestamptz)
                    AND (%(time_to)s::timestamptz IS NULL OR created_at <= %(time_to)s::timestamptz)
                  ORDER BY embedding <=> %(vec)s::vector LIMIT %(fetch)s
                ), lexical_candidates AS (
                  SELECT id,content,memory_type,subject,dimension,stance,source_kind,source_request,confidence,created_at,
                         row_number() OVER(ORDER BY (CASE WHEN upper(subject)=upper(%(q)s) THEN 1 ELSE 0 END) DESC, similarity(content,%(q)s) DESC,created_at DESC) AS rnk,'lexical' AS src
                  FROM memory_items_v3 WHERE user_id=%(uid)s AND status='active'
                    AND (NOT %(l4)s OR (confidence>=0.65 AND source_request IS NOT NULL AND valid_from<=now()
                         AND (valid_until IS NULL OR valid_until>now())
                         AND (memory_type NOT IN ('investment_preference','user_profile') OR source_kind='user_explicit')))
                    AND (tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                    AND (%(kinds)s::text[] IS NULL OR memory_type=ANY(%(kinds)s::text[]))
                    AND (%(topics)s::text[] IS NULL OR upper(subject)=ANY(%(topics)s::text[]))
                    AND (%(names)s::text[] IS NULL OR upper(subject)=ANY(%(names)s::text[]))
                    AND (%(sources)s::text[] IS NULL OR source_kind=ANY(%(sources)s::text[]))
                    AND (%(time_from)s::timestamptz IS NULL OR created_at >= %(time_from)s::timestamptz)
                    AND (%(time_to)s::timestamptz IS NULL OR created_at <= %(time_to)s::timestamptz)
                    AND (%(names)s::text[] IS NOT NULL OR strpos(lower(content),lower(%(q)s))>0
                         OR strpos(lower(subject),lower(%(q)s))>0
                         OR EXISTS (SELECT 1 FROM unnest(%(terms)s::text[]) term
                           WHERE strpos(lower(content),lower(term))>0 OR upper(subject)=upper(term)) OR upper(subject)=upper(%(q)s))
                  ORDER BY (CASE WHEN upper(subject)=upper(%(q)s) THEN 1 ELSE 0 END) DESC,
                    similarity(content,%(q)s) DESC LIMIT %(fetch)s
                ), candidates AS (SELECT * FROM dense_candidates UNION ALL SELECT * FROM lexical_candidates), fused AS (
                  SELECT id,max(content) content,max(memory_type) memory_type,max(subject) subject,max(dimension) dimension,
                    max(stance) stance,max(source_kind) source_kind,max(source_request::text) source_request,
                    max(confidence) confidence,max(created_at) created_at,
                    sum(1.0/(60+rnk)) AS rrf_score FROM candidates GROUP BY id
                ) SELECT * FROM fused ORDER BY rrf_score DESC,created_at DESC LIMIT %(limit)s""",
                {"uid":user_id,"l4":l4,"terms":keywords(query) if l4 else [],"tid":tenant_id,"q":query,"vec":_vec(embedding),"fetch":fetch,"limit":fetch,
                 "kinds":list(kinds) if kinds else None,"topics":aliases({canonical(topic)}) if topic else None,"names":names or None,"sources":list(sources) if sources else None,
                 "time_from":time_from,"time_to":time_to})
                rows = [dict(r) for r in await cur.fetchall()]
        # Old deployments could store the same view under both name and code.
        # Prefer the latest matching version without changing archived user data.
        latest = {}
        eligible = []
        for row in rows:
            if not scope.matches(row):
                continue
            eligible.append(row)
            if row["memory_type"] == "user_viewpoint" and row["subject"] and row["dimension"]:
                key = (canonical(row["subject"]), dimension_key(row["dimension"]))
                if key not in latest or row["created_at"] > latest[key]["created_at"]:
                    latest[key] = row
        rows = [row for row in eligible if row["memory_type"] != "user_viewpoint"
                or not row["subject"] or not row["dimension"]
                or latest[(canonical(row["subject"]), dimension_key(row["dimension"]))] is row][:top_k]
        for row in rows:
            row["id"] = str(row["id"])
            if row.get("source_request"):
                row["source_request"] = str(row["source_request"])
        return rows

    async def search_knowledge(self, *, user_id: str, tenant_id: str | None, query: str,
                               embedding: Sequence[float] | None, limit: int = 8, l4: bool = False) -> list[dict[str, Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""WITH dense AS (
                  SELECT d.id,d.node_id,d.title,d.summary,d.body,d.evidence,
                    row_number() OVER(ORDER BY d.embedding <=> %(vec)s::vector) AS rnk
                  FROM knowledge_documents_v3 d WHERE d.user_id=%(uid)s AND d.is_current
                    AND d.embedding IS NOT NULL AND d.embedding <=> %(vec)s::vector <= 0.65 AND %(vec)s::vector IS NOT NULL
                    AND (d.tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                  ORDER BY d.embedding <=> %(vec)s::vector LIMIT %(fetch)s
                ), lexical AS (
                  SELECT d.id,d.node_id,d.title,d.summary,d.body,d.evidence,
                    row_number() OVER(ORDER BY similarity(d.title||' '||d.summary||' '||d.body,%(q)s) DESC) AS rnk
                  FROM knowledge_documents_v3 d JOIN knowledge_nodes_v3 n ON n.id=d.node_id
                  WHERE d.user_id=%(uid)s AND d.is_current
                    AND (d.tenant_id IS NOT DISTINCT FROM %(tid)s::text)
                    AND (EXISTS (SELECT 1 FROM unnest(%(terms)s::text[]) term
                           WHERE strpos(lower(d.title||' '||d.summary||' '||n.node_key),lower(term))>0
                             OR upper(term)=ANY(SELECT upper(a) FROM unnest(n.aliases) a))
                         OR strpos(lower(d.title),lower(%(q)s))>0 OR strpos(lower(d.body),lower(%(q)s))>0
                         OR strpos(lower(n.node_key),lower(%(q)s))>0 OR EXISTS (SELECT 1 FROM unnest(n.aliases) AS alias(value) WHERE upper(alias.value)=upper(%(q)s)))
                  ORDER BY (CASE WHEN upper(n.node_key)=upper(%(q)s) THEN 1 ELSE 0 END) DESC,
                    similarity(d.title||' '||d.summary||' '||d.body,%(q)s) DESC LIMIT %(fetch)s
                ), fused AS (
                  SELECT id,node_id,max(title) title,max(summary) summary,max(body) body,(array_agg(evidence))[1] evidence,
                    sum(1.0/(60+rnk)) score FROM (
                      SELECT * FROM dense UNION ALL SELECT * FROM lexical
                    ) c GROUP BY id,node_id
                ) SELECT f.*,n.node_key,n.node_type,d.version FROM fused f
                  JOIN knowledge_nodes_v3 n ON n.id=f.node_id JOIN knowledge_documents_v3 d ON d.id=f.id
                  WHERE n.user_id=%(uid)s AND n.tenant_id=%(tid)s
                    AND (NOT %(l4)s OR (
                      n.node_type <> 'profile'
                      AND EXISTS (SELECT 1 FROM knowledge_evidence_v3 k WHERE k.document_id=f.id)
                      AND NOT EXISTS (
                        SELECT 1 FROM knowledge_evidence_v3 k LEFT JOIN memory_items_v3 m
                          ON m.id=k.memory_item_id AND m.user_id=%(uid)s AND m.tenant_id=%(tid)s
                          AND m.status='active' AND m.confidence>=0.65 AND m.valid_from<=now()
                          AND (m.valid_until IS NULL OR m.valid_until>now()) AND m.source_request IS NOT NULL
                          AND (k.request_id IS NULL OR k.request_id=m.source_request)
                        WHERE k.document_id=f.id AND m.id IS NULL)))
                  ORDER BY score DESC LIMIT %(limit)s""",
                  {"uid":user_id,"l4":l4,"terms":keywords(query) if l4 else [],"tid":tenant_id,"q":query,"vec":_vec(embedding),"fetch":max(limit*3,12),"limit":limit})
                docs=[dict(r) for r in await cur.fetchall()]
                # One-hop graph expansion: add neighboring node labels as navigable context, not raw full pages.
                labels = {alias.casefold() for alias in aliases(entities(query))}
                related_terms = [term for term in keywords(query) if term.casefold() not in labels]
                edges = []
                if docs and (not l4 or related_terms):
                    ids=[r["node_id"] for r in docs]
                    await cur.execute("""SELECT anchor.id AS anchor_node,n.title,n.node_key,e.relation,
                        CASE WHEN e.from_node=anchor.id THEN 'out' ELSE 'in' END AS direction,
                        e.confidence,e.evidence,nd.version
                      FROM knowledge_edges_v3 e
                      JOIN unnest(%(ids)s::uuid[]) anchor(id) ON anchor.id IN (e.from_node,e.to_node)
                      JOIN knowledge_nodes_v3 n ON n.id=CASE WHEN e.from_node=anchor.id THEN e.to_node ELSE e.from_node END
                      JOIN knowledge_documents_v3 nd ON nd.node_id=n.id AND nd.is_current
                      WHERE n.user_id=e.user_id AND n.tenant_id=e.tenant_id
                        AND nd.user_id=e.user_id AND nd.tenant_id=e.tenant_id
                        AND e.user_id=%(uid)s AND e.tenant_id=%(tid)s
                        AND (NOT %(l4)s OR (e.confidence>=0.75
                          AND EXISTS (SELECT 1 FROM knowledge_evidence_v3 k WHERE k.document_id=nd.id)
                          AND NOT EXISTS (
                            SELECT 1 FROM knowledge_evidence_v3 k LEFT JOIN memory_items_v3 m
                              ON m.id=k.memory_item_id AND m.user_id=e.user_id AND m.tenant_id=e.tenant_id
                              AND m.status='active' AND m.confidence>=0.65 AND m.valid_from<=now()
                              AND (m.valid_until IS NULL OR m.valid_until>now()) AND m.source_request IS NOT NULL
                              AND (k.request_id IS NULL OR k.request_id=m.source_request)
                            WHERE k.document_id=nd.id AND m.id IS NULL)
                          AND n.node_type<>'profile'
                          AND jsonb_typeof(e.evidence)='array' AND e.evidence<>'[]'::jsonb
                          AND NOT EXISTS (
                            SELECT 1 FROM jsonb_array_elements_text(e.evidence) ev(mid)
                            WHERE NOT EXISTS (SELECT 1 FROM memory_items_v3 m
                              WHERE m.id::text=ev.mid AND m.user_id=e.user_id AND m.tenant_id=e.tenant_id
                                AND m.status='active' AND m.confidence>=0.65 AND m.source_request IS NOT NULL
                                AND m.valid_from<=now() AND (m.valid_until IS NULL OR m.valid_until>now())))
                          AND EXISTS (SELECT 1 FROM unnest(%(terms)s::text[]) term
                            WHERE strpos(lower(n.title||' '||n.node_key),lower(term))>0)))
                      ORDER BY e.confidence DESC LIMIT 12""",
                      {"uid":user_id,"tid":tenant_id,"ids":ids,"l4":l4,"terms":related_terms})
                    edges=[dict(r) for r in await cur.fetchall()]
                for d in docs:
                    d["neighbors"]=[e for e in edges if str(e.get("anchor_node")) == str(d.get("node_id"))]
                    d["id"]=str(d["id"]); d["node_id"]=str(d["node_id"])
        return docs

    async def _profiles(self, user_id, tenant_id):
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT content,dimension,confidence,source_request FROM memory_items_v3
                  WHERE user_id=%s AND tenant_id=%s AND status='active' AND valid_from<=now()
                    AND (valid_until IS NULL OR valid_until>now()) AND source_request IS NOT NULL
                    AND memory_type IN ('user_profile','investment_preference')
                    AND source_kind='user_explicit' AND confidence>=0.65
                    AND (memory_type='user_profile' OR content ~ '长期|偏好|只投|不投|禁止|不碰|风险|期限|配置|风格|目标|承受')
                  ORDER BY (dimension IN ('risk','constraint','风险承受能力') OR content ~ '禁止|不投|只投|不碰') DESC,
                    created_at DESC,confidence DESC,id DESC LIMIT 12""",(user_id,tenant_id))
                return [dict(x) for x in await cur.fetchall()]

    async def _pages(self, user_id, tenant_id, query, embedding, scope):
        # Entity-only requests may use verified pages. Narrow personal/financial
        # requests must not bypass Scope.matches via a broad summary.
        if query.strip() and not (scope.personal or scope.position or scope.attribute or scope.periods
                                  or scope.metrics or scope.previous):
            docs = await self.search_knowledge(user_id=user_id,tenant_id=tenant_id,query=query,
                                               embedding=embedding,limit=6,l4=True)
            if scope.keys:
                docs = [d for d in docs if entities(d["node_key"] + " " + d["title"]) & scope.keys
                        and not entities((d["summary"] or d["body"]) + " " + d["title"]) - scope.keys]
            return docs
        return []

    async def assemble_context(self, *, user_id: str, tenant_id: str | None, query: str,
                               embedding: Sequence[float] | None, budget: int = 1800,
                               task_type: str = "chat", task_context: str = "") -> dict[str, Any]:
        if task_type == "deep_research":
            task_type = "research"
        scope = Scope(query)
        kinds = ("user_viewpoint", "research_conclusion", "hypothesis", "episode", "fact", "investment_preference")
        if scope.profile:
            kinds += ("user_profile",)
        if query.strip():
            profiles, hits, docs = await asyncio.gather(
                self._profiles(user_id, tenant_id),
                self.hybrid_search(user_id=user_id, tenant_id=tenant_id, query=query,
                                   embedding=embedding, top_k=16, kinds=kinds, l4=True),
                self._pages(user_id, tenant_id, query, embedding, scope),
            )
        else:
            profiles, hits, docs = await self._profiles(user_id, tenant_id), [], []
        criteria_ids = set()
        if scope.criteria_reference and not (
            scope.keys or scope.periods or scope.metrics or scope.attribute or scope.position or scope.theme
        ):
            # A deictic query has no words from the original criteria. Retrieve
            # explicit preferences independently of embedding similarity.
            async with self.store._pool.acquire() as conn:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("""SELECT id,subject,memory_type,dimension,stance,content,
                        confidence,source_kind,source_request,created_at
                      FROM memory_items_v3 WHERE user_id=%s AND tenant_id=%s AND status='active'
                        AND memory_type='investment_preference' AND source_kind='user_explicit'
                        AND source_request IS NOT NULL AND confidence>=0.65 AND valid_from<=now()
                        AND (valid_until IS NULL OR valid_until>now())
                      ORDER BY created_at DESC,id DESC LIMIT 3""", (user_id,tenant_id))
                    criteria = [dict(row) for row in await cur.fetchall()]
            criteria = [row for row in criteria if scope.matches(row)]
            criteria_ids = {str(row["id"]) for row in criteria}
            for row in criteria:
                row["id"] = str(row["id"])
                row["source_request"] = str(row["source_request"])
            hits = criteria + [row for row in hits if str(row["id"]) not in criteria_ids]
        priorities = {
            "research": {"research_conclusion": 4, "hypothesis": 3, "user_viewpoint": 2},
            "portfolio": {"user_viewpoint": 2, "fact": 1},
            "chat": {"user_viewpoint": 2, "research_conclusion": 1},
        }.get(task_type, {})
        now=datetime.now(timezone.utc)
        hits = [row for row in hits if float(row.get("confidence") or 0) >= 0.65
                and (row["memory_type"] not in ("investment_preference", "user_profile")
                     or row["source_kind"] == "user_explicit")]
        terms = keywords(query)
        hits.sort(key=lambda row: (
            str(row["id"]) in criteria_ids,
            canonical(row.get("subject") or "") in scope.keys,
            sum(term.casefold() in row["content"].casefold() for term in terms),
            priorities.get(str(row.get("memory_type")), 0),
            float(row.get("rrf_score") or 0), row.get("source_kind") == "user_explicit",
            float(row.get("confidence") or 0), str(row.get("created_at") or ""),
        ), reverse=True)
        if wants_history(query.removeprefix(task_context)) and hits:
            # Only expose the immediate superseded version of an active hit. Never retracted rows.
            async with self.store._pool.acquire() as conn:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("""SELECT p.id,p.subject,p.memory_type,p.content,p.confidence,p.source_request,
                        p.source_kind,p.created_at,p.dimension,c.id AS current_id
                        FROM memory_items_v3 c JOIN memory_items_v3 p ON p.id=c.supersedes_id
                        AND p.user_id=c.user_id AND p.tenant_id=c.tenant_id AND p.logical_key=c.logical_key
                        WHERE c.id=ANY(%s::uuid[]) AND c.user_id=%s AND c.tenant_id=%s AND c.status='active'
                        AND (p.memory_type NOT IN ('user_profile','investment_preference') OR p.source_kind='user_explicit')
                        AND p.source_request IS NOT NULL AND p.status='superseded' AND p.confidence>=0.65""",
                        ([row["id"] for row in hits], user_id, tenant_id))
                    prior = {str(r["current_id"]): dict(r) for r in await cur.fetchall()}
            timeline = []
            for hit in hits:
                timeline.append(hit)
                previous = prior.get(hit["id"])
                if previous and scope.matches(previous):
                    previous["content"] = "[已被更新，仅供回溯] " + previous["content"]
                    timeline.append(previous)
            hits = timeline
        # Version validity is enforced by SQL search. Add visible recency/source metadata
        # so historical financial facts cannot be mistaken for live market data.
        for row in hits:
            created=row.get("created_at")
            age_days=None
            if created:
                if created.tzinfo is None:
                    created=created.replace(tzinfo=timezone.utc)
                age_days=max(0,(now-created).days)
            if row.get("memory_type")=="fact" or row.get("memory_type")=="research_conclusion":
                row["original"] = row["content"]
                row["content"]=f"[历史记忆，约 {age_days if age_days is not None else '未知'} 天前] {row['content']}"
        text, counts, usage = pack_context(profiles, docs, hits, budget, task_type, task_context)
        return {"text":text,"chars":len(text),"budget":budget,"task_type":task_type,
                "counts": counts, **usage,
                "provenance":"When source_request is present, resolve that request against API Service /internal/v1/messages/by-ids before quoting; L1 original messages remain authoritative."}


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
                          last_error=NULL,updated_at=now() WHERE id=%s""",(job_id,))
                    else:
                        await cur.execute("""UPDATE memory_jobs_v3 SET
                          status=CASE WHEN attempts>=max_attempts THEN 'dead' ELSE 'pending' END,
                          available_at=now()+make_interval(secs=>%s),locked_by=NULL,locked_until=NULL,
                          last_error=%s,updated_at=now() WHERE id=%s""",
                          (max(10,int(retry_seconds)),(error or '')[:2000],job_id))

    async def events_since(self, *, user_id: str, tenant_id: str, after_event_id: int, limit: int = 100) -> list[dict[str,Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT e.event_id,e.event_key,e.item_id,e.event_type,e.payload,e.created_at,
                  i.conversation_id,i.logical_key,i.version,i.memory_type,i.subject,i.dimension,i.stance,i.content,i.confidence,
                  i.source_kind,i.source_request,i.evidence,i.status
                  FROM memory_events_v3 e LEFT JOIN memory_items_v3 i ON i.id=e.item_id AND i.user_id=e.user_id AND i.tenant_id=e.tenant_id
                  WHERE e.user_id=%s AND e.tenant_id=%s AND e.event_id>%s ORDER BY e.event_id LIMIT %s""",
                  (user_id,tenant_id,max(0,int(after_event_id)),max(1,int(limit))))
                rows=[dict(r) for r in await cur.fetchall()]
        for r in rows:
            if r.get('item_id'): r['item_id']=str(r['item_id'])
            if r.get('source_request'): r['source_request']=str(r['source_request'])
        return rows

    async def users_with_pending_events(self, *, limit: int = 500) -> list[dict[str,Any]]:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("""SELECT e.user_id,e.tenant_id,max(e.event_id) AS latest_event_id,
                  min(e.created_at) AS oldest_event_at
                  FROM memory_events_v3 e LEFT JOIN dreaming_cursors_v3 c ON c.user_id=e.user_id AND c.tenant_id=e.tenant_id
                  WHERE e.event_id>coalesce(c.last_event_id,0)
                  GROUP BY e.tenant_id,e.user_id ORDER BY min(e.created_at) ASC LIMIT %s""",(max(1,int(limit)),))
                return [dict(r) for r in await cur.fetchall()]

    async def enqueue_dream_candidates(self, *, limit: int = 100,
                                       quiet_seconds: int = 1800) -> int:
        """Queue one bounded reconcile per quiet user, oldest backlog first."""
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""WITH ready AS (
                  SELECT e.tenant_id,e.user_id,min(e.event_id) first_id,max(e.event_id) latest_id
                  FROM memory_events_v3 e LEFT JOIN dreaming_cursors_v3 c ON c.user_id=e.user_id AND c.tenant_id=e.tenant_id
                  WHERE e.event_id>coalesce(c.last_event_id,0)
                    AND e.tenant_id IS NOT NULL
                  GROUP BY e.tenant_id,e.user_id
                  HAVING max(e.created_at) < now()-make_interval(secs=>%s) ORDER BY min(e.created_at) ASC LIMIT %s
                ), inserted AS (
                  INSERT INTO memory_jobs_v3(job_type,idempotency_key,user_id,tenant_id,payload)
                  SELECT 'dream_reconcile','dream-quiet:'||tenant_id||':'||user_id||':'||first_id||':'||latest_id,user_id,tenant_id,
                    jsonb_build_object('user_id',user_id,'mode','quiet','through_event_id',latest_id)
                  FROM ready ON CONFLICT DO NOTHING RETURNING id
                ) SELECT count(*) FROM inserted""",
                  (max(60,int(quiet_seconds)),max(1,min(int(limit),500))))
                row=await cur.fetchone()
        return int(row[0] or 0)

    async def enqueue_dream_catchup(self, *, limit: int = 500,
                                    quiet_seconds: int = 1800,
                                    older_than_days: int = 1) -> int:
        """Daily safety net for old quiet backlogs, without bypassing the quiet window."""
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""WITH ready AS (
                  SELECT e.tenant_id,e.user_id,min(e.event_id) first_id,max(e.event_id) latest_id
                  FROM memory_events_v3 e LEFT JOIN dreaming_cursors_v3 c ON c.user_id=e.user_id AND c.tenant_id=e.tenant_id
                  WHERE e.event_id>coalesce(c.last_event_id,0)
                    AND e.tenant_id IS NOT NULL
                  GROUP BY e.tenant_id,e.user_id
                  HAVING max(e.created_at) < now()-make_interval(secs=>%s)
                  AND min(e.created_at)<now()-make_interval(days=>%s)
                  ORDER BY min(e.created_at) ASC LIMIT %s
                ), inserted AS (
                  INSERT INTO memory_jobs_v3(job_type,idempotency_key,user_id,tenant_id,payload)
                  SELECT 'dream_reconcile','dream-catchup:'||tenant_id||':'||user_id||':'||first_id||':'||latest_id,user_id,tenant_id,
                    jsonb_build_object('user_id',user_id,'mode','catch_up','through_event_id',latest_id)
                  FROM ready ON CONFLICT DO NOTHING RETURNING id
                ) SELECT count(*) FROM inserted""",
                  (max(60,int(quiet_seconds)),max(1,int(older_than_days)),max(1,min(int(limit),1000))))
                row=await cur.fetchone()
        return int(row[0] or 0)

    async def get_cursor(self, *, user_id: str, tenant_id: str) -> int:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT last_event_id FROM dreaming_cursors_v3 WHERE user_id=%s AND tenant_id=%s",(user_id,tenant_id))
                row=await cur.fetchone()
        return int(row[0]) if row else 0

    async def advance_cursor(self, *, user_id: str, tenant_id: str, event_id: int, error: str | None = None) -> None:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""INSERT INTO dreaming_cursors_v3(tenant_id,user_id,last_event_id,last_run_at,last_success_at,status,last_error)
                  VALUES(%s,%s,%s,now(),CASE WHEN %s::text IS NULL THEN now() ELSE NULL END,CASE WHEN %s::text IS NULL THEN 'idle' ELSE 'error' END,%s::text)
                  ON CONFLICT(tenant_id,user_id) DO UPDATE SET last_event_id=GREATEST(dreaming_cursors_v3.last_event_id,EXCLUDED.last_event_id),
                  last_run_at=now(),last_success_at=CASE WHEN EXCLUDED.last_error IS NULL THEN now() ELSE dreaming_cursors_v3.last_success_at END,
                  status=EXCLUDED.status,last_error=EXCLUDED.last_error,updated_at=now()""",
                  (tenant_id,user_id,event_id,error,error,error))

    async def retract_item(self, *, item_id: str, user_id: str, tenant_id: str | None, event_key: str) -> bool:
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute("UPDATE memory_items_v3 SET status='retracted',valid_until=now() WHERE id=%s::uuid AND user_id=%s AND tenant_id IS NOT DISTINCT FROM %s::text AND status='active' RETURNING id,tenant_id",(item_id,user_id,tenant_id))
                    row=await cur.fetchone()
                    if not row: return False
                    await cur.execute("INSERT INTO memory_events_v3(event_key,user_id,tenant_id,item_id,event_type,payload) VALUES(%s,%s,%s,%s,'retracted','{}'::jsonb) ON CONFLICT DO NOTHING",(event_key,user_id,row["tenant_id"],item_id))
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
                      VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(tenant_id,user_id,node_key) DO UPDATE SET title=EXCLUDED.title,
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
                        await cur.execute("SELECT id FROM knowledge_nodes_v3 WHERE user_id=%s AND tenant_id=%s AND node_key=%s",(user_id,tenant_id,edge["to_node_key"]))
                        target=await cur.fetchone()
                        if not target: continue
                        await cur.execute("""INSERT INTO knowledge_edges_v3(user_id,tenant_id,from_node,to_node,relation,confidence,evidence)
                          VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT(from_node,to_node,relation)
                          DO UPDATE SET confidence=EXCLUDED.confidence,evidence=EXCLUDED.evidence""",
                          (user_id,tenant_id,node["id"],target["id"],edge["relation"],edge.get("confidence",0.8),json.dumps(edge.get("evidence",[]))))
                    page_event_key=f"knowledge:{source_batch_key}:{node_key}" if source_batch_key else f"knowledge-doc:{doc['id']}"
                    page_event_type="published" if int(version)==1 else "updated"
                    await cur.execute("""INSERT INTO knowledge_events_v3(event_key,user_id,tenant_id,node_id,event_type,payload)
                      VALUES(%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING""",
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
                          VALUES(%s,%s,%s,%s,'archived','{}'::jsonb) ON CONFLICT DO NOTHING""",
                          (event_key,user_id,tenant_id,node[0]))
        return changed

    async def archive_knowledge_with_stale_evidence(
        self, *, user_id: str, tenant_id: str | None, item_ids: Sequence[str],
        request_ids: Sequence[str], batch_key: str,
    ) -> None:
        """Retire stale prose even when only part of its evidence has been replaced."""
        if not item_ids and not request_ids:
            return
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("""WITH retired AS (
                  UPDATE knowledge_documents_v3 d SET is_current=false
                  WHERE d.user_id=%(uid)s AND d.tenant_id IS NOT DISTINCT FROM %(tid)s::text
                    AND d.is_current AND EXISTS (
                      SELECT 1 FROM knowledge_evidence_v3 e WHERE e.document_id=d.id
                        AND (e.memory_item_id=ANY(%(items)s::uuid[])
                             OR (e.memory_item_id IS NULL AND e.request_id=ANY(%(requests)s::uuid[])))
                    )
                  RETURNING d.id,d.node_id
                ) INSERT INTO knowledge_events_v3(event_key,user_id,tenant_id,node_id,event_type,payload)
                  SELECT %(batch)s||':'||id,%(uid)s,%(tid)s,node_id,'archived',
                         jsonb_build_object('document_id',id,'reason','stale_evidence') FROM retired
                  ON CONFLICT DO NOTHING""",
                  {"uid":user_id,"tid":tenant_id,"items":list(item_ids),"requests":list(request_ids),
                   "batch":f"dream-stale:{batch_key}"})
                await conn.execute("""DELETE FROM knowledge_edges_v3 e
                  WHERE e.user_id=%s AND e.tenant_id IS NOT DISTINCT FROM %s::text
                    AND EXISTS (
                      SELECT 1 FROM jsonb_array_elements_text(
                        CASE WHEN jsonb_typeof(e.evidence)='array' THEN e.evidence ELSE '[]'::jsonb END
                      ) AS ev(id) WHERE ev.id=ANY(%s::text[])
                    )""", (user_id,tenant_id,[*item_ids,*request_ids]))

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
        """会话集合事实：讨论过的标的、最近一条结论。

        只读 ``memory_items_v3``。轮次数不在这里算——记忆库不再存任何会话索引，
        轮次属于 API Service 的 ``messages``，由调用方按需去拿。
        """
        async with self.store._pool.acquire() as conn:
            async with conn.cursor(row_factory=dict_row) as cur:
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
            "topics": subjects,
            "last_conclusion": dict(conclusion) if conclusion else None,
        }

    async def add_knowledge_edges(self, *, user_id: str, tenant_id: str | None,
                                  from_node_key: str, edges: list[dict[str,Any]]) -> int:
        count=0
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT id FROM knowledge_nodes_v3 WHERE user_id=%s AND tenant_id=%s AND node_key=%s",(user_id,tenant_id,from_node_key))
                    source=await cur.fetchone()
                    if not source: return 0
                    for edge in edges:
                        await cur.execute("SELECT id FROM knowledge_nodes_v3 WHERE user_id=%s AND tenant_id=%s AND node_key=%s",(user_id,tenant_id,edge["to_node_key"]))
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

    async def enqueue_turn(self, jobs: list[dict[str, Any]]) -> list[int | None]:
        """Commit both tasks together. Replays also repair a missing legacy index job."""
        ids = []
        async with self.store._pool.acquire() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    for job in jobs:
                        await cur.execute("""INSERT INTO memory_jobs_v3
                          (job_type,idempotency_key,user_id,tenant_id,payload)
                          VALUES(%(job_type)s,%(idempotency_key)s,%(user_id)s,%(tenant_id)s,%(payload)s::jsonb)
                          ON CONFLICT(idempotency_key) DO NOTHING RETURNING id""",
                          {**job, "payload": json.dumps(job["payload"])})
                        row = await cur.fetchone()
                        ids.append(int(row[0]) if row else None)
        return ids

    async def enqueue(self, *, job_type: str, idempotency_key: str, user_id: str,
                      tenant_id: str | None, payload: Mapping[str,Any]) -> int | None:
        async with self.store._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""INSERT INTO memory_jobs_v3(job_type,idempotency_key,user_id,tenant_id,payload)
                  VALUES(%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING RETURNING id""",
                  (job_type,idempotency_key,user_id,tenant_id,json.dumps(dict(payload),ensure_ascii=False)))
                row=await cur.fetchone()
        return int(row[0]) if row else None

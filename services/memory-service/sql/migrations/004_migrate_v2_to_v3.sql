-- One-time, idempotent data migration from V2 tables to V3.
-- Run after 003_memory_v3.sql and after taking a database backup.
-- 必须在 005_drop_legacy_v2_tables.sql 之前执行：005 会删掉这里读的 V2 表。
-- 已在 2026-12-13 执行完毕，历史库无需重跑。

-- L1: retain stable pointers to API Service source messages. No transcript body is copied here.
INSERT INTO transcript_refs(request_id,user_id,tenant_id,conversation_id,turn,user_message_id,assistant_message_id,indexed_at)
SELECT request_id,user_id,tenant_id,conversation_id,turn,
       message_ids[1],message_ids[2],created_at
FROM mem_turns
ON CONFLICT(request_id) DO NOTHING;

-- L2: preserve every historical version and its vector. Existing V2 IDs are retained.
WITH base AS (
  SELECT m.*,
    CASE m.kind WHEN 'profile' THEN 'user_profile'
      WHEN 'viewpoint' THEN 'user_viewpoint'
      WHEN 'fact' THEN 'fact' ELSE 'episode' END AS v3_type,
    (CASE m.kind WHEN 'profile' THEN 'user_profile'
      WHEN 'viewpoint' THEN 'user_viewpoint'
      WHEN 'fact' THEN 'fact' ELSE 'episode' END)||':'||lower(coalesce(m.topic,''))||':'||lower(coalesce(m.dimension,'')) AS v3_key
  FROM memories m
), ranked AS (
  SELECT b.*,
    row_number() OVER(PARTITION BY user_id,v3_key ORDER BY created_at,id) AS v3_version,
    lag(id) OVER(PARTITION BY user_id,v3_key ORDER BY created_at,id) AS previous_id
  FROM base b
)
INSERT INTO memory_items_v3(
  id,logical_key,version,user_id,tenant_id,conversation_id,memory_type,subject,dimension,stance,
  content,confidence,source_kind,source_request,evidence,valid_from,valid_until,supersedes_id,status,embedding,created_at
)
SELECT id,v3_key,v3_version,user_id,tenant_id,conversation_id,v3_type,coalesce(topic,''),coalesce(dimension,''),coalesce(stance,''),
  content,0.8,coalesce(source,'user_explicit'),source_request,
  CASE WHEN source_request IS NULL THEN '[]'::jsonb
       ELSE jsonb_build_array(jsonb_build_object('request_id',source_request::text,'role','v2_migration')) END,
  valid_from,valid_until,previous_id,
  CASE WHEN valid_until IS NULL THEN 'active'
       WHEN superseded_by IS NOT NULL THEN 'superseded' ELSE 'retracted' END,
  embedding,created_at
FROM ranked
ON CONFLICT DO NOTHING;

-- Event log for audit/reconstruction. Historical events are marked as imported, not re-dreamed.
INSERT INTO memory_events_v3(event_key,user_id,tenant_id,item_id,event_type,payload,created_at)
SELECT 'v2-migration:'||id::text,user_id,tenant_id,id,'created',
       jsonb_build_object('migration','v2_to_v3','logical_key',logical_key,'version',version),created_at
FROM memory_items_v3
WHERE id IN (SELECT id FROM memories)
ON CONFLICT(event_key) DO NOTHING;

-- L3: import V2 topic pages as version 1 knowledge documents.
INSERT INTO knowledge_nodes_v3(id,user_id,tenant_id,node_key,node_type,title,properties,created_at,updated_at)
SELECT (md5(p.user_id||':'||p.page_key))::uuid,p.user_id,
       coalesce((SELECT max(t.tenant_id) FROM mem_turns t WHERE t.user_id=p.user_id),
                (SELECT max(m.tenant_id) FROM memories m WHERE m.user_id=p.user_id)),
       p.page_key,
       CASE WHEN p.page_type IN ('stock','theme','strategy','profile') THEN p.page_type ELSE 'concept' END,
       p.title,coalesce(p.meta,'{}'::jsonb),p.created_at,p.updated_at
FROM memory_pages p
ON CONFLICT(user_id,node_key) DO NOTHING;

INSERT INTO knowledge_documents_v3(user_id,tenant_id,node_id,version,title,body,summary,evidence,is_current,created_at)
SELECT p.user_id,n.tenant_id,n.id,1,p.title,p.body,left(regexp_replace(p.body,'\s+',' ','g'),500),
       coalesce((SELECT jsonb_agg(jsonb_build_object('memory_item_id',x.value))
                 FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(p.meta->'from_memory_ids')='array' THEN p.meta->'from_memory_ids' ELSE '[]'::jsonb END) x), '[]'::jsonb),
       true,p.created_at
FROM memory_pages p JOIN knowledge_nodes_v3 n ON n.user_id=p.user_id AND n.node_key=p.page_key
WHERE NOT EXISTS(SELECT 1 FROM knowledge_documents_v3 d WHERE d.node_id=n.id)
ON CONFLICT(node_id,version) DO NOTHING;

INSERT INTO knowledge_events_v3(event_key,user_id,tenant_id,node_id,event_type,payload,created_at)
SELECT 'v2-page-migration:'||d.id::text,d.user_id,d.tenant_id,d.node_id,'published',
       jsonb_build_object('migration','v2_to_v3','version',d.version),d.created_at
FROM knowledge_documents_v3 d
WHERE d.version=1 AND d.source_batch_key IS NULL
ON CONFLICT(event_key) DO NOTHING;

INSERT INTO knowledge_events_v3(event_key,user_id,tenant_id,node_id,event_type,payload,created_at)
SELECT 'v2-page-event:'||e.id::text,p.user_id,n.tenant_id,n.id,
       CASE WHEN e.delta ILIKE '%archive%' THEN 'archived'
            WHEN e.delta ILIKE '%create%' THEN 'published' ELSE 'updated' END,
       jsonb_build_object('migration','v2_to_v3','delta',e.delta,'request_id',e.request_id,'memory_id',e.memory_id),
       e.created_at
FROM memory_page_events e JOIN memory_pages p ON p.id=e.page_id
JOIN knowledge_nodes_v3 n ON n.user_id=p.user_id AND n.node_key=p.page_key
ON CONFLICT(event_key) DO NOTHING;

INSERT INTO knowledge_evidence_v3(document_id,memory_item_id,evidence_role,excerpt)
SELECT d.id,(e.value->>'memory_item_id')::uuid,'supports','Imported from V2 page metadata'
FROM knowledge_documents_v3 d
CROSS JOIN LATERAL jsonb_array_elements(d.evidence) e(value)
WHERE e.value ? 'memory_item_id'
  AND (e.value->>'memory_item_id') ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
ON CONFLICT DO NOTHING;

-- Set each user's cursor after imported historical events; future V3 events are processed normally.
INSERT INTO dreaming_cursors_v3(user_id,last_event_id,last_run_at,last_success_at,status)
SELECT user_id,max(event_id),now(),now(),'migrated'
FROM memory_events_v3 WHERE event_key LIKE 'v2-migration:%'
GROUP BY user_id
ON CONFLICT(user_id) DO UPDATE SET
  last_event_id=GREATEST(dreaming_cursors_v3.last_event_id,EXCLUDED.last_event_id),
  last_success_at=coalesce(dreaming_cursors_v3.last_success_at,EXCLUDED.last_success_at),
  status='migrated',updated_at=now();

INSERT INTO memory_v3_schema_version(version) VALUES (4) ON CONFLICT DO NOTHING;

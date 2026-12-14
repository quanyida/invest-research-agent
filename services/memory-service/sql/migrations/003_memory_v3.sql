-- Memory V3: append-only evidence, knowledge representation, hybrid retrieval and durable dreaming.
-- Apply after the existing v2 schema. Safe to run repeatedly.
-- 注意：本文件里的 transcript_refs 建表语句已过时——该表在 006 中被删除，
-- 新库直接用 sql/schema.sql（已不含此表）。服务启动时执行的也是 schema.sql，
-- 本文件只在历史库按序重放时使用。
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS memory_v3_schema_version (
  version integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

-- L1: references only. api_db.messages remains the sole transcript source of truth.
CREATE TABLE IF NOT EXISTS transcript_refs (
  request_id uuid PRIMARY KEY,
  user_id text NOT NULL,
  tenant_id text,
  conversation_id text NOT NULL,
  turn integer NOT NULL DEFAULT 0,
  user_message_id uuid,
  assistant_message_id uuid,
  source_service text NOT NULL DEFAULT 'api-service',
  source_version bigint,
  content_hash text,
  indexed_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_transcript_refs_user_conv ON transcript_refs(user_id, conversation_id, turn DESC);
CREATE INDEX IF NOT EXISTS ix_transcript_refs_tenant ON transcript_refs(tenant_id, user_id);

-- L2: immutable memory versions. A correction inserts a new row and supersedes the previous row.
CREATE TABLE IF NOT EXISTS memory_items_v3 (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  logical_key text NOT NULL,
  version integer NOT NULL DEFAULT 1,
  user_id text NOT NULL,
  tenant_id text,
  conversation_id text,
  memory_type text NOT NULL CHECK (memory_type IN ('user_profile','investment_preference','user_viewpoint','research_conclusion','hypothesis','episode','fact')),
  subject text NOT NULL DEFAULT '',
  dimension text NOT NULL DEFAULT '',
  stance text NOT NULL DEFAULT '',
  content text NOT NULL,
  confidence real NOT NULL DEFAULT 0.8 CHECK (confidence >= 0 AND confidence <= 1),
  source_kind text NOT NULL DEFAULT 'user_explicit',
  source_request uuid,
  evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
  valid_from timestamptz NOT NULL DEFAULT now(),
  valid_until timestamptz,
  supersedes_id uuid REFERENCES memory_items_v3(id),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','retracted','disputed')),
  embedding vector(1024),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(user_id, logical_key, version)
);
CREATE INDEX IF NOT EXISTS ix_memv3_user_active ON memory_items_v3(user_id, memory_type, created_at DESC) WHERE status='active';
CREATE INDEX IF NOT EXISTS ix_memv3_subject ON memory_items_v3(user_id, subject, dimension) WHERE status='active';
CREATE INDEX IF NOT EXISTS ix_memv3_content_trgm ON memory_items_v3 USING gin(content gin_trgm_ops) WHERE status='active';
CREATE INDEX IF NOT EXISTS ix_memv3_embedding ON memory_items_v3 USING hnsw(embedding vector_cosine_ops) WITH (m=16, ef_construction=64);

-- Immutable audit stream: every create/correct/retire is reconstructable.
CREATE TABLE IF NOT EXISTS memory_events_v3 (
  event_id bigserial PRIMARY KEY,
  event_key text NOT NULL UNIQUE,
  user_id text NOT NULL,
  tenant_id text,
  item_id uuid REFERENCES memory_items_v3(id),
  event_type text NOT NULL CHECK (event_type IN ('created','superseded','retracted','verified','disputed','linked','dream_completed')),
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_mem_events_user_id ON memory_events_v3(user_id,event_id);

-- L3: wiki-like representation. Documents are versioned; nodes and edges are stable identities.
CREATE TABLE IF NOT EXISTS knowledge_nodes_v3 (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id text NOT NULL,
  tenant_id text,
  node_key text NOT NULL,
  node_type text NOT NULL CHECK (node_type IN ('stock','industry','theme','strategy','profile','concept','portfolio')),
  title text NOT NULL,
  aliases text[] NOT NULL DEFAULT '{}',
  properties jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(user_id,node_key)
);
CREATE TABLE IF NOT EXISTS knowledge_edges_v3 (
  id bigserial PRIMARY KEY,
  user_id text NOT NULL,
  tenant_id text,
  from_node uuid NOT NULL REFERENCES knowledge_nodes_v3(id) ON DELETE CASCADE,
  to_node uuid NOT NULL REFERENCES knowledge_nodes_v3(id) ON DELETE CASCADE,
  relation text NOT NULL,
  confidence real NOT NULL DEFAULT 0.8 CHECK(confidence>=0 AND confidence<=1),
  evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(from_node,to_node,relation)
);
CREATE TABLE IF NOT EXISTS knowledge_documents_v3 (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id text NOT NULL,
  tenant_id text,
  node_id uuid NOT NULL REFERENCES knowledge_nodes_v3(id) ON DELETE CASCADE,
  version integer NOT NULL,
  title text NOT NULL,
  body text NOT NULL,
  summary text NOT NULL DEFAULT '',
  evidence jsonb NOT NULL DEFAULT '[]'::jsonb,
  embedding vector(1024),
  source_batch_key text,
  is_current boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(node_id,version)
);
ALTER TABLE knowledge_documents_v3 ADD COLUMN IF NOT EXISTS source_batch_key text;
CREATE UNIQUE INDEX IF NOT EXISTS uq_knowdoc_node_batch ON knowledge_documents_v3(node_id,source_batch_key) WHERE source_batch_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_knowdoc_user_current ON knowledge_documents_v3(user_id,node_id) WHERE is_current;
CREATE INDEX IF NOT EXISTS ix_knowdoc_body_trgm ON knowledge_documents_v3 USING gin(body gin_trgm_ops) WHERE is_current;
CREATE INDEX IF NOT EXISTS ix_knowdoc_embedding ON knowledge_documents_v3 USING hnsw(embedding vector_cosine_ops) WITH(m=16,ef_construction=64);
CREATE TABLE IF NOT EXISTS knowledge_evidence_v3 (
  id bigserial PRIMARY KEY,
  document_id uuid NOT NULL REFERENCES knowledge_documents_v3(id) ON DELETE CASCADE,
  memory_item_id uuid REFERENCES memory_items_v3(id),
  request_id uuid,
  evidence_role text NOT NULL DEFAULT 'supports',
  excerpt text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(document_id,memory_item_id,request_id,evidence_role)
);

-- Durable work queue: leases, idempotency, bounded retries and a dead-letter state.
CREATE TABLE IF NOT EXISTS knowledge_events_v3 (
  event_id bigserial PRIMARY KEY,
  event_key text NOT NULL UNIQUE,
  user_id text NOT NULL,
  tenant_id text,
  node_id uuid NOT NULL REFERENCES knowledge_nodes_v3(id) ON DELETE CASCADE,
  event_type text NOT NULL CHECK (event_type IN ('published','updated','archived')),
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_knowledge_events_user ON knowledge_events_v3(user_id,event_id);

CREATE TABLE IF NOT EXISTS memory_jobs_v3 (
  id bigserial PRIMARY KEY,
  job_type text NOT NULL,
  idempotency_key text NOT NULL UNIQUE,
  user_id text NOT NULL,
  tenant_id text,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','done','dead')),
  attempts integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 8,
  available_at timestamptz NOT NULL DEFAULT now(),
  locked_until timestamptz,
  locked_by text,
  checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_memjobs_due ON memory_jobs_v3(available_at,id) WHERE status='pending';
CREATE INDEX IF NOT EXISTS ix_memjobs_lease ON memory_jobs_v3(locked_until) WHERE status='running';
CREATE UNIQUE INDEX IF NOT EXISTS uq_memjobs_one_dream_per_user
  ON memory_jobs_v3(user_id) WHERE job_type IN ('dream_candidate','dream_reconcile') AND status IN ('pending','running');

-- Dreaming consumes monotonic event IDs, never timestamp watermarks.
CREATE TABLE IF NOT EXISTS dreaming_cursors_v3 (
  user_id text PRIMARY KEY,
  last_event_id bigint NOT NULL DEFAULT 0,
  last_run_at timestamptz,
  last_success_at timestamptz,
  status text NOT NULL DEFAULT 'idle',
  last_error text,
  updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO memory_v3_schema_version(version) VALUES (3) ON CONFLICT DO NOTHING;

-- L1 turn search index. API Service messages remain the only full transcript copy.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS transcript_turns_v3 (
  request_id uuid PRIMARY KEY,
  user_id text NOT NULL,
  tenant_id text NOT NULL,
  conversation_id text NOT NULL,
  turn integer NOT NULL DEFAULT 0,
  user_message_id uuid,
  assistant_message_id uuid,
  index_text text NOT NULL DEFAULT '',
  embedding vector(1024),
  created_at timestamptz NOT NULL,
  indexed_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(tenant_id,user_id,request_id)
);
CREATE INDEX IF NOT EXISTS ix_transcript_turns_scope_time
  ON transcript_turns_v3(tenant_id,user_id,conversation_id,created_at DESC);
CREATE INDEX IF NOT EXISTS ix_transcript_turns_text_trgm
  ON transcript_turns_v3 USING gin(index_text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_transcript_turns_embedding
  ON transcript_turns_v3 USING hnsw(embedding vector_cosine_ops) WITH(m=16,ef_construction=64);

INSERT INTO memory_v3_schema_version(version) VALUES (7) ON CONFLICT DO NOTHING;

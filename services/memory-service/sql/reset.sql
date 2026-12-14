-- 破坏性重置：删掉记忆库里的全部表，再交给 schema.sql 重建。
-- 只用于开发期重构，不要在已有生产数据的库上跑。
--
--   psql "postgresql://.../memory" -f sql/reset.sql
--   psql "postgresql://.../memory" -f sql/schema.sql

-- V3 业务表（建表顺序的逆序，CASCADE 兜底）
DROP TABLE IF EXISTS knowledge_events_v3 CASCADE;
DROP TABLE IF EXISTS knowledge_evidence_v3 CASCADE;
DROP TABLE IF EXISTS knowledge_edges_v3 CASCADE;
DROP TABLE IF EXISTS knowledge_documents_v3 CASCADE;
DROP TABLE IF EXISTS knowledge_nodes_v3 CASCADE;
DROP TABLE IF EXISTS memory_jobs_v3 CASCADE;
DROP TABLE IF EXISTS memory_events_v3 CASCADE;
DROP TABLE IF EXISTS memory_items_v3 CASCADE;
DROP TABLE IF EXISTS dreaming_cursors_v3 CASCADE;
DROP TABLE IF EXISTS memory_v3_schema_version CASCADE;

-- V2/V1 残留（正常情况下已由 005 迁移删掉，这里兜底）
DROP TABLE IF EXISTS transcript_refs CASCADE;
DROP TABLE IF EXISTS memory_page_events CASCADE;
DROP TABLE IF EXISTS memory_pages CASCADE;
DROP TABLE IF EXISTS memories CASCADE;
DROP TABLE IF EXISTS mem_turns CASCADE;
DROP TABLE IF EXISTS pending_jobs CASCADE;
DROP TABLE IF EXISTS dream_state CASCADE;
DROP TABLE IF EXISTS session_blocks CASCADE;
DROP TABLE IF EXISTS tmp_dim_1024 CASCADE;
DROP TABLE IF EXISTS tmp_dim_4096 CASCADE;
DROP TABLE IF EXISTS demo_fts CASCADE;
DROP TABLE IF EXISTS demo_kw CASCADE;

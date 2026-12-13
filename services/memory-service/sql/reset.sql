-- 破坏性重置：删掉记忆库里的全部表，再交给 schema.sql 重建。
-- 只用于 v2 重构，不要在已有生产数据的库上跑。
--
--   psql "postgresql://.../memory" -f sql/reset.sql
--   psql "postgresql://.../memory" -f sql/schema.sql

DROP TABLE IF EXISTS memory_page_events CASCADE;
DROP TABLE IF EXISTS memory_pages CASCADE;
DROP TABLE IF EXISTS memories CASCADE;
DROP TABLE IF EXISTS mem_turns CASCADE;
DROP TABLE IF EXISTS pending_jobs CASCADE;
DROP TABLE IF EXISTS dream_state CASCADE;

-- v1 遗留
DROP TABLE IF EXISTS session_blocks CASCADE;
DROP TABLE IF EXISTS tmp_dim_1024 CASCADE;
DROP TABLE IF EXISTS tmp_dim_4096 CASCADE;
DROP TABLE IF EXISTS demo_fts CASCADE;
DROP TABLE IF EXISTS demo_kw CASCADE;

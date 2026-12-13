-- 删除 V2/V1 遗留表。执行前务必先备份：
--   pg_dump -Fp ... > .pg/backup_memory_pre_v2drop.sql
--
-- 替换关系（用户确认过的清单）：
--   mem_turns           -> transcript_refs（只留引用，原文回 API 库读）
--   memories            -> memory_items_v3（logical_key + version 追加式）
--   memory_pages        -> knowledge_nodes_v3 + knowledge_documents_v3
--   memory_page_events  -> knowledge_events_v3
--   pending_jobs        -> memory_jobs_v3
--   dream_state         -> dreaming_cursors_v3
--   session_blocks      -> V1 残留，代码早已无引用，直接删
--
-- 幂等：IF EXISTS + CASCADE，重复执行无副作用。

DROP TABLE IF EXISTS memory_page_events CASCADE;
DROP TABLE IF EXISTS memory_pages CASCADE;
DROP TABLE IF EXISTS memories CASCADE;
DROP TABLE IF EXISTS mem_turns CASCADE;
DROP TABLE IF EXISTS pending_jobs CASCADE;
DROP TABLE IF EXISTS dream_state CASCADE;
DROP TABLE IF EXISTS session_blocks CASCADE;

-- V1 时代的临时表，若还残留一并清掉
DROP TABLE IF EXISTS tmp_dim_1024 CASCADE;
DROP TABLE IF EXISTS tmp_dim_4096 CASCADE;
DROP TABLE IF EXISTS demo_fts CASCADE;
DROP TABLE IF EXISTS demo_kw CASCADE;

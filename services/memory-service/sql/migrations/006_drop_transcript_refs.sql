-- 删除 transcript_refs（V3 的 L1 索引表）。
--
-- 理由：L1 的原文和轮次都在 API Service 的 api_db.messages，这张表只是
-- 指针副本。它唯一还在被读的地方是 session_overview 的轮次数，已改为调
-- API Service 的 /internal/v1/conversations/{id}/stats。
--
-- 幂等：IF EXISTS + CASCADE。

DROP TABLE IF EXISTS transcript_refs CASCADE;

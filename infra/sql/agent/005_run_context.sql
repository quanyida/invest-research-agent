-- chat_runs 自带本轮问题与轮次。
--
-- Worker 起跑时直接从这两列还原本轮上下文，不再回查 API 侧的 messages。
-- 存量 run 的 question/turn 由 scripts/migrate_split_db.py 在迁移时从旧库
-- messages 读取并写入，本迁移不做跨库回填。
begin;

alter table chat_runs add column if not exists question text;
alter table chat_runs add column if not exists turn integer;

commit;
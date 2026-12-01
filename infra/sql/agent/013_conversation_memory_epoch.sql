-- 记忆失效围栏（memory_epoch）。
--
-- conversation_memories.memory_epoch 是结构化记忆写入的围栏令牌：
-- * 正常轮次保存 AgentState 不改变 memory_epoch；
-- * 会话删除 / 记忆失效时，在同一事务内 memory_epoch = memory_epoch + 1；
-- * Worker 在 run 开始时读取 epoch，写入 conversation_memory_items 前校验；
-- * epoch 不匹配时整批不写，避免在途 Worker 把已失效会话的记忆写回 ACTIVE。
--
-- 该列位于 conversation_memories 表上。该表已 enable/force RLS，并已有
-- conversation_memories_owner 策略（按 app.tenant_id / app.user_id 隔离），
-- 因此 memory_epoch 自动受既有 RLS 保护，无需新增策略或授权。
-- 迁移只新增列，不修改已发布的 004 / 012。
begin;

alter table conversation_memories
  add column if not exists memory_epoch integer not null default 0;

comment on column conversation_memories.memory_epoch is
  '结构化记忆写入围栏版本；记忆失效时在同一事务内自增';

commit;
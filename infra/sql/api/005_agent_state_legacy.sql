-- 遗留列：单库阶段的 AgentState 曾保存在 conversations 上。
--
-- 拆库后 AgentState 的唯一事实来源是 Agent DB 的 conversation_memories，
-- API Service 不再读写这三列。保留它们只为两件事：
--   1. 数据迁移时作为 AgentState 的原始副本落进 API DB，便于回滚/重放；
--   2. 迁移后可用它重新推导 conversation_memories，而不必依赖已被替换的旧库。
-- 阶段 5 目录/依赖收尾时再决定是否删除（届时需先确认不需要重新推导记忆）。
begin;

alter table conversations
  add column if not exists agent_state jsonb not null default '{}'::jsonb,
  add column if not exists agent_state_version integer not null default 0,
  add column if not exists agent_state_updated_at timestamptz;

commit;
-- 会话记忆（AgentState）归属 Agent DB。
--
-- AgentState 的序列化/压缩/摘要逻辑不变，只是存储位置从 API 侧
-- conversations.agent_state 搬到 Agent 自己的表。
--
-- 拆库后这里不做任何从 API 表回填：存量 AgentState 由
-- scripts/migrate_split_db.py 从旧单库读取后写入，避免 Agent DB 迁移脚本
-- 依赖一个它无权访问的库。
begin;

create table if not exists conversation_memories (
  conversation_id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  agent_state jsonb not null default '{}'::jsonb,
  agent_state_version integer not null default 0,
  agent_state_updated_at timestamptz not null default now(),
  last_processed_message_id uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists conversation_memories_owner_idx
  on conversation_memories (tenant_id, user_id);

alter table conversation_memories enable row level security;
alter table conversation_memories force row level security;

drop policy if exists conversation_memories_owner on conversation_memories;
create policy conversation_memories_owner on conversation_memories
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;
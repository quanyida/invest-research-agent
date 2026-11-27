-- 012: 会话记忆迁移到 Agent 侧 conversation_memories
--
-- 阶段 2 把 AgentState 从 API 侧的 conversations 行上拆出来，交给 Agent 服务
-- 自己的 conversation_memories 表。阶段 4 物理拆库后，本表随 Agent DB 一起迁移。
-- conversation_id 只作为业务关联标识，不建跨库外键。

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

-- 回填已有 AgentState，避免迁移后首轮丢失记忆。
-- 必须在启用 FORCE RLS 之前执行：迁移账号不带 app.tenant_id，强制 RLS 后会挡住插入。
insert into conversation_memories (
  conversation_id,
  tenant_id,
  user_id,
  agent_state,
  agent_state_version,
  agent_state_updated_at
)
select
  c.id,
  c.tenant_id,
  c.user_id,
  c.agent_state,
  coalesce(c.agent_state_version, 0),
  coalesce(c.agent_state_updated_at, now())
from conversations c
where c.agent_state is not null
  and c.agent_state <> '{}'::jsonb
on conflict (conversation_id) do nothing;

alter table conversation_memories enable row level security;
alter table conversation_memories force row level security;

drop policy if exists conversation_memories_owner on conversation_memories;
create policy conversation_memories_owner on conversation_memories
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;
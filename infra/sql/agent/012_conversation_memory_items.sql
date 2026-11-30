-- 结构化长期记忆条目（Phase 4a）。
--
-- 与 conversation_memories 同属 Agent DB：conversation_memories 保存 AgentState
-- 和 Rolling Summary 游标，本表按条目保存研究假设、结论、研究口径、未决问题等。
--
-- 设计要点：
-- * 不物理删除；失效用 status = INVALIDATED / SUPERSEDED 表达并保留审计；
-- * 每条记录必须有来源锚点（message / run+turn / event seq / summary version / source_ref）；
-- * dedupe_key 保证 Worker 重试或重复抽取不会写入重复条目；
-- * RLS 与 conversation_memories 保持一致，按 app.tenant_id / app.user_id 隔离。
begin;

create table if not exists conversation_memory_items (
  id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  conversation_id uuid not null,

  kind text not null,
  content text not null,
  status text not null default 'ACTIVE',
  confidence numeric(4, 3),

  source_message_id uuid,
  source_run_id uuid,
  source_turn integer,
  source_seq bigint,
  source_summary_version integer,
  source_ref jsonb,

  dedupe_key text not null,
  supersedes_id uuid,
  invalidated_reason text,
  schema_version integer not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create unique index if not exists conversation_memory_items_dedupe_idx
  on conversation_memory_items (conversation_id, dedupe_key);

create index if not exists conversation_memory_items_active_idx
  on conversation_memory_items
     (tenant_id, user_id, conversation_id, status, kind, updated_at desc);

create index if not exists conversation_memory_items_source_message_idx
  on conversation_memory_items (conversation_id, source_message_id);

alter table conversation_memory_items enable row level security;
alter table conversation_memory_items force row level security;

drop policy if exists conversation_memory_items_owner on conversation_memory_items;
create policy conversation_memory_items_owner on conversation_memory_items
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;
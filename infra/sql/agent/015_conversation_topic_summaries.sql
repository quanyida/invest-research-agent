-- 主题阶段摘要（三级摘要的 L2）。
--
-- L1 conversation_summary_segments 每 10~15 轮一份；L2 每 memory_topic_segments
-- 份 L1 归纳一份（默认 5 份，约 50 轮）。L2 生成后保留全部子阶段，不物理删除。
--
-- 设计要点：
-- * (conversation_id, topic_index) 唯一：Worker 重试或重复生成不会产生重复主题；
-- * source_segment_indexes / source_segment_versions 记录生成时引用的子阶段及版本；
-- * needs_rebuild 用于 L1 修订后的上层失效：不删除旧行，只标记待重建；
-- * status 支持 ACTIVE / INVALIDATED；上下文组装只摄取 ACTIVE 且未过期（needs_rebuild=false）的行；
-- * RLS 与 conversation_memories 保持一致，按 app.tenant_id / app.user_id 隔离。
begin;

create table if not exists conversation_topic_summaries (
  id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  conversation_id uuid not null,

  topic_index integer not null,
  start_segment integer not null,
  end_segment integer not null,
  start_turn integer not null,
  end_turn integer not null,

  summary text not null,
  summary_version integer not null default 1,
  status text not null default 'ACTIVE',

  source_segment_indexes jsonb not null default '[]'::jsonb,
  source_segment_versions jsonb not null default '{}'::jsonb,
  needs_rebuild boolean not null default false,
  rebuild_reason text,

  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),

  constraint conversation_topic_summaries_index_check
    check (topic_index >= 1),
  constraint conversation_topic_summaries_segment_check
    check (start_segment >= 1 and end_segment >= start_segment),
  constraint conversation_topic_summaries_range_check
    check (start_turn >= 1 and end_turn >= start_turn)
);

create unique index if not exists conversation_topic_summaries_index_uidx
  on conversation_topic_summaries (conversation_id, topic_index);

create index if not exists conversation_topic_summaries_range_idx
  on conversation_topic_summaries (conversation_id, start_turn, end_turn);

create index if not exists conversation_topic_summaries_active_idx
  on conversation_topic_summaries
     (tenant_id, user_id, conversation_id, status, needs_rebuild, end_turn desc);

create index if not exists conversation_topic_summaries_rebuild_idx
  on conversation_topic_summaries (conversation_id, topic_index)
  where needs_rebuild = true;

alter table conversation_topic_summaries enable row level security;
alter table conversation_topic_summaries force row level security;

drop policy if exists conversation_topic_summaries_owner
  on conversation_topic_summaries;
create policy conversation_topic_summaries_owner
  on conversation_topic_summaries
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;
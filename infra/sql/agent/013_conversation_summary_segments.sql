-- 阶段摘要（两级摘要的 L1）。Rolling Summary 升级后，每个研究阶段独立成行，
-- 生成后不再与全部旧摘要反复合并压缩。
--
-- 设计要点：
-- * (conversation_id, segment_index) 唯一：Worker 重试或重复生成不会产生重复阶段；
-- * start_turn/end_turn 记录覆盖范围，由应用层校验连续性，避免静默丢轮；
-- * summary_version 在内容变化时递增，便于追溯阶段版本；
-- * status 支持 ACTIVE / INVALIDATED，重建时只做状态流转，不物理删除；
-- * 阶段正文只存 Agent DB，不进入 AgentState JSONB；
-- * RLS 与 conversation_memories 保持一致，按 app.tenant_id / app.user_id 隔离。
begin;

create table if not exists conversation_summary_segments (
  id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  conversation_id uuid not null,

  segment_index integer not null,
  start_turn integer not null,
  end_turn integer not null,

  summary text not null,
  summary_version integer not null default 1,
  status text not null default 'ACTIVE',

  source_message_ids jsonb not null default '[]'::jsonb,
  source_run_ids jsonb not null default '[]'::jsonb,

  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),

  constraint conversation_summary_segments_index_check
    check (segment_index >= 1),
  constraint conversation_summary_segments_range_check
    check (start_turn >= 1 and end_turn >= start_turn)
);

create unique index if not exists conversation_summary_segments_index_uidx
  on conversation_summary_segments (conversation_id, segment_index);

create index if not exists conversation_summary_segments_range_idx
  on conversation_summary_segments (conversation_id, start_turn, end_turn);

create index if not exists conversation_summary_segments_active_idx
  on conversation_summary_segments
     (tenant_id, user_id, conversation_id, status, end_turn desc);

alter table conversation_summary_segments enable row level security;
alter table conversation_summary_segments force row level security;

drop policy if exists conversation_summary_segments_owner
  on conversation_summary_segments;
create policy conversation_summary_segments_owner
  on conversation_summary_segments
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;
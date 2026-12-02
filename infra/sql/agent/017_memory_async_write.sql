-- 异步记忆写入所需的两处表结构补充。
--
-- 1) conversation_summary_segments.source_fingerprint
--    记录生成该段时引用的 10 轮内容指纹（message_id + updated_at）。
--    retry / 编辑 / 重新生成会改变指纹，worker 据此判断是否需要重算，
--    避免“段内容与 API 侧真实回答不一致”。
--
-- 2) conversation_memory_overview
--    会话总览独立成表，不再写 conversation_memories.agent_state。
--    原因：worker 异步刷新总览时，agent 可能正在写同一份 AgentState，
--    写 JSONB 会产生版本冲突；总览只是派生数据，独立表天然避开并发。
begin;

alter table conversation_summary_segments
  add column if not exists source_fingerprint text;

create table if not exists conversation_memory_overview (
  conversation_id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,

  body text not null default '',
  covered_turn integer not null default 0,
  version integer not null default 1,
  source_segment_through integer not null default 0,

  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),

  constraint conversation_memory_overview_turn_check
    check (covered_turn >= 0 and source_segment_through >= 0)
);

alter table conversation_memory_overview enable row level security;
alter table conversation_memory_overview force row level security;

drop policy if exists conversation_memory_overview_owner
  on conversation_memory_overview;
create policy conversation_memory_overview_owner
  on conversation_memory_overview
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;

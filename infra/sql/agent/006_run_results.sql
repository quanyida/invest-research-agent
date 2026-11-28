-- Agent 侧最终结果表。
--
-- 阶段 3 起 Worker 不再写 API 侧的 messages / conversations，而是把可重复查询的
-- 最终结果写进 run_results，由 API Service 按 run_id 幂等回填 Assistant Message。
--
-- message_id / conversation_id 只是业务关联 ID，不建跨库外键。
-- 存量终态 run 由 scripts/migrate_split_db.py 从旧库 chat_runs + messages 回填。
begin;

create table if not exists run_results (
  run_id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  conversation_id uuid not null,
  message_id uuid not null,
  run_type text not null default 'research',
  status text not null,
  answer text not null default '',
  usage jsonb not null default '{}'::jsonb,
  meta jsonb not null default '{}'::jsonb,
  turn integer,
  artifact_id uuid,
  error_code text,
  error_message text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists run_results_owner_idx
  on run_results (tenant_id, user_id);

create index if not exists run_results_message_idx
  on run_results (message_id);

alter table run_results enable row level security;
alter table run_results force row level security;

drop policy if exists run_results_owner on run_results;
create policy run_results_owner on run_results
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;
-- 014: Agent 侧最终结果表 + 跨租户结果对账扫描
--
-- 阶段 3：Agent Worker 不再写 API 侧的 messages / conversations，
-- 改为把可重复查询的最终结果写进 run_results，由 API Service 按 run_id
-- 幂等回填 Assistant Message。阶段 4 物理拆库后本表随 Agent DB 迁移，
-- message_id / conversation_id 只作为业务关联 ID，不建跨库外键。
--
-- pending_reconcile_messages 供 API 侧补偿任务找出仍处于 queued/running 的
-- 消息。messages 是 FORCE RLS，必须由 BYPASSRLS 角色持有的函数跨租户读取；
-- 该函数在 bootstrap 的迁移窗口内转交给 invest_auth，并对 public 收回执行权。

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

-- 回填存量终态任务，避免升级后按 run_id 取不到旧回答。
-- messages 是 FORCE RLS：必须先逐租户 set_config 再关联。
do $$
declare
  scoped record;
begin
  for scoped in
    select distinct tenant_id, user_id
      from chat_runs
     where status in ('done', 'failed', 'cancelled')
  loop
    perform set_config('app.tenant_id', scoped.tenant_id::text, true);
    perform set_config('app.user_id', scoped.user_id::text, true);

    insert into run_results (
      run_id, tenant_id, user_id, conversation_id, message_id,
      run_type, status, answer, usage, meta, turn, created_at, updated_at
    )
    select
      r.id,
      r.tenant_id,
      r.user_id,
      r.conversation_id,
      r.message_id,
      coalesce(r.run_type, 'research'),
      case when m.status in ('done', 'degraded') then m.status else r.status end,
      coalesce(m.content, ''),
      '{}'::jsonb,
      coalesce(m.meta, '{}'::jsonb),
      r.turn,
      coalesce(r.finished_at, now()),
      now()
    from chat_runs r
    left join messages m
      on m.id = r.message_id
     and m.tenant_id = r.tenant_id
    where r.status in ('done', 'failed', 'cancelled')
      and r.tenant_id = scoped.tenant_id
      and r.user_id = scoped.user_id
    on conflict (run_id) do nothing;
  end loop;
end $$;

alter table run_results enable row level security;
alter table run_results force row level security;

drop policy if exists run_results_owner on run_results;
create policy run_results_owner on run_results
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

create or replace function pending_reconcile_messages(p_limit integer default 50)
returns table (tenant_id uuid, user_id uuid, message_id uuid)
language sql
security definer
set search_path = public, pg_temp
as $$
  select m.tenant_id, m.user_id, m.id
    from messages m
   where m.role = 'assistant'
     and m.status in ('queued', 'running')
   order by m.updated_at
   limit greatest(1, coalesce(p_limit, 50));
$$;

revoke all on function pending_reconcile_messages(integer) from public;
grant execute on function pending_reconcile_messages(integer) to invest_app;

do $$
begin
  begin
    alter function pending_reconcile_messages(integer) owner to invest_auth;
  exception when insufficient_privilege then
    raise warning 'pending_reconcile_messages 仍属于 invest_app；请用管理员账号重新执行 bootstrap 以转交 invest_auth';
  end;
end $$;

commit;
-- API DB: 跨服务投递恢复状态。submission_status 与回答 status 分离，
-- 网络超时只进入 unknown，不能把可能已执行的 Run 标成 failed。
begin;

alter table messages
  add column if not exists submission_status text default 'delivered',
  add column if not exists submission_attempts integer not null default 0,
  add column if not exists submission_last_error text,
  add column if not exists submission_next_retry_at timestamptz,
  add column if not exists submission_lease_until timestamptz,
  add column if not exists submission_lease_owner text;

-- 列默认值只用于回填历史行；随后新写入的消息恢复为 pending。
alter table messages alter column submission_status set default 'pending';
alter table messages alter column submission_status set not null;

create index if not exists messages_submission_recovery_idx
  on messages (submission_status, submission_next_retry_at, submission_lease_until)
  where submission_status in ('pending', 'unknown');

create or replace function claim_submission_recoveries(
  p_limit integer default 50,
  p_owner text default '',
  p_lease_seconds integer default 60
)
returns table (tenant_id uuid, user_id uuid, message_id uuid)
language plpgsql
security definer
set search_path = public, pg_temp
as $$
begin
  return query
  with picked as (
    select m.id
      from messages m
     where m.role = 'assistant'
       and m.submission_status in ('pending', 'unknown')
       and (
         (m.submission_status = 'unknown' and m.submission_next_retry_at <= now())
         or (m.submission_status = 'pending' and m.updated_at < now() - interval '30 seconds')
       )
       and (m.submission_lease_until is null or m.submission_lease_until < now())
     order by m.updated_at
     limit greatest(1, coalesce(p_limit, 50))
     for update skip locked
  )
  update messages m
     set submission_lease_owner = p_owner,
         submission_lease_until = now() + (greatest(1, coalesce(p_lease_seconds, 60)) * interval '1 second'),
         updated_at = now()
    from picked
   where m.id = picked.id
  returning m.tenant_id, m.user_id, m.id;
end;
$$;

revoke all on function claim_submission_recoveries(integer, text, integer) from public;

do $$
begin
  begin
    alter function claim_submission_recoveries(integer, text, integer) owner to invest_auth;
  exception when insufficient_privilege then
    raise warning 'claim_submission_recoveries 仍属于当前角色；请用管理员账号重新执行 bootstrap 以转交 invest_auth';
  end;
end $$;

grant execute on function claim_submission_recoveries(integer, text, integer) to invest_api;

commit;

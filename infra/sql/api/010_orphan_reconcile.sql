-- API DB: 后台扫描可能成为孤儿的 running 消息。
-- GET 接口不再承担状态修复；只有 Agent 确认 Run 不存在时才允许标失败。
begin;

create or replace function pending_orphan_messages(
  p_limit integer default 50,
  p_threshold_seconds double precision default 90
)
returns table (
  tenant_id uuid,
  user_id uuid,
  message_id uuid,
  request_id uuid
)
language sql
security definer
set search_path = public, pg_temp
as $$
  select m.tenant_id, m.user_id, m.id, m.request_id
    from messages m
   where m.role = 'assistant'
     and m.status = 'running'
     and m.submission_status = 'delivered'
     and m.updated_at < now() - (greatest(0, coalesce(p_threshold_seconds, 90)) * interval '1 second')
   order by m.updated_at
   limit greatest(1, coalesce(p_limit, 50))
   for update skip locked
$$;

revoke all on function pending_orphan_messages(integer, double precision) from public;

do $$
begin
  begin
    alter function pending_orphan_messages(integer, double precision) owner to invest_auth;
  exception when insufficient_privilege then
    raise warning 'pending_orphan_messages 仍属于当前角色；请用管理员账号重新执行 bootstrap 以转交 invest_auth';
  end;
end $$;

grant execute on function pending_orphan_messages(integer, double precision) to invest_api;

commit;

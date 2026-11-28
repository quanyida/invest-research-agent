-- API DB: 跨租户结果对账扫描。
--
-- pending_reconcile_messages 供 API 侧补偿任务找出仍停在 queued/running 的助手消息。
-- messages 是 FORCE RLS，必须由持有 BYPASSRLS 的角色拥有的函数跨租户读取；
-- bootstrap 的迁移窗口内把它转交 invest_auth，并对 public 收回执行权，
-- 只授权给应用账号 invest_api。
begin;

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

do $$
begin
  begin
    alter function pending_reconcile_messages(integer) owner to invest_auth;
  exception when insufficient_privilege then
    raise warning 'pending_reconcile_messages 仍属于当前角色；请用管理员账号重新执行 bootstrap 以转交 invest_auth';
  end;
end $$;

-- ALTER ... OWNER TO 会撤销旧 owner 的显式授权，因此必须在转交 owner 之后再授权。
grant execute on function pending_reconcile_messages(integer) to invest_api;

commit;
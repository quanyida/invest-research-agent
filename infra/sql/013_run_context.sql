-- 013: chat_runs 自带本轮问题与轮次
--
-- 阶段 2 增量 B：Agent Worker 不再为了还原一轮对话回查 messages。
-- 单库阶段用 messages 回填存量行；阶段 4 拆库后应删除回填语句。

begin;

alter table chat_runs add column if not exists question text;
alter table chat_runs add column if not exists turn integer;

-- messages 是 FORCE RLS：必须逐租户 set_config 才能回填存量任务。
do $$
declare
  scoped record;
begin
  for scoped in select distinct tenant_id, user_id from chat_runs loop
    perform set_config('app.tenant_id', scoped.tenant_id::text, true);
    perform set_config('app.user_id', scoped.user_id::text, true);

    update chat_runs r
       set question = m.content
      from messages m
     where m.id = r.message_id
       and r.question is null
       and r.tenant_id = scoped.tenant_id
       and r.user_id = scoped.user_id;

    update chat_runs r
       set turn = ranked.ord
      from (
        select id,
               row_number() over (
                 partition by conversation_id order by created_at, id
               ) as ord
          from messages
         where role = 'assistant'
      ) ranked
     where ranked.id = r.message_id
       and r.turn is null
       and r.tenant_id = scoped.tenant_id
       and r.user_id = scoped.user_id;
  end loop;
end $$;

commit;
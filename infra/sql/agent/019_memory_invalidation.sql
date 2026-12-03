-- 消息删除/修改后的记忆失效状态。
--
-- 失效是"数据已不可信、但还没重算完"的中间状态：读取路径必须能识别它，
-- 只注入 ACTIVE 条目与段；重建任务成功追平水位后才恢复 ACTIVE。修复失败
-- 时保持 DIRTY，下一轮任务继续重试，不能假装成功。
--
-- 状态放在 cursor 表而不是 AgentState：删除事件发生在别的请求/进程里，
-- 内存里的状态传不过去。
begin;

alter table conversation_memory_cursor
  add column if not exists status text not null default 'ACTIVE',
  add column if not exists dirty_reason text,
  add column if not exists dirty_since timestamptz;

do $$
begin
  if not exists (
    select 1 from pg_constraint
     where conname = 'conversation_memory_cursor_status_check'
  ) then
    alter table conversation_memory_cursor
      add constraint conversation_memory_cursor_status_check
      check (status in ('ACTIVE', 'DIRTY'));
  end if;
end $$;

commit;

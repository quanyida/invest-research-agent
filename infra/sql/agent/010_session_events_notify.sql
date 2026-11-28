-- SSE Gateway 唤醒：session_events 插入提交时 pg_notify('run_events', run_id)。
--
-- 用语句级 AFTER INSERT 触发器 + transition table：一次批量 INSERT（可能包含
-- delta 与关键事件）只发一条通知，通知内容只有 run_id，事件正文仍由 Gateway
-- 回表读取。pg_notify 在事务提交后投递，因此消费者看不到未提交事件。
--
-- LISTEN 依赖是可选的：Gateway 断线或未启用时会退化为低频轮询，事件完整性
-- 由 session_events 保证，不依赖通知是否送达。
begin;

create or replace function session_events_notify() returns trigger
language plpgsql as $$
begin
  perform pg_notify('run_events', s.run_id::text)
    from (
      select distinct run_id
        from new_rows
       where run_id is not null
    ) as s;
  return null;
end;
$$;

drop trigger if exists session_events_notify on session_events;

create trigger session_events_notify
  after insert on session_events
  referencing new table as new_rows
  for each statement execute function session_events_notify();

commit;
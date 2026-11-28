-- 运行类型、抢占优先级、事件归属。
--
--   1. chat_runs.run_type 区分普通聊天与深度研究，供 worker 分队列抢占；
--   2. chat_runs.priority 让短任务插队（chat=10, research=100）；
--   3. session_events.run_id 区分同一消息的多次尝试：重试时事件不能混。
--
-- 单库阶段的 009 还顺带加了 chat_runs.last_seq，但没有任何读取方
-- （run_detached.last_seq 取自事件表 id），只会让每条 append_event 多一次
-- 行更新，因此新库直接不建该列。
begin;

alter table chat_runs
  add column if not exists run_type text not null default 'research',
  add column if not exists priority integer not null default 100;

alter table session_events
  add column if not exists run_id uuid;

create index if not exists session_events_run_seq_idx
  on session_events (run_id, id)
  where run_id is not null;

create index if not exists chat_runs_pick_chat_idx
  on chat_runs (priority, created_at)
  where status = 'queued' and run_type = 'chat';

create index if not exists chat_runs_pick_research_idx
  on chat_runs (priority, created_at)
  where status = 'queued' and run_type = 'research';

commit;
-- 回放事件的过期标记。
--
-- 写入方按 run_type 设置 expires_at（chat / research 保留时长可配置），
-- Worker 定时调用 purge_expired_events 分批删除过期事件。
-- 运行中的任务不设置 expires_at，因此永远不会被清理。
begin;

alter table session_events
  add column if not exists expires_at timestamptz;

create index if not exists session_events_expiry_idx
  on session_events (expires_at)
  where expires_at is not null;

commit;
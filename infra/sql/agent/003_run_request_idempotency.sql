-- run 创建幂等。
--
-- API 通过 AgentClient 创建 run 时，request_id 是稳定的幂等键：HTTP 超时后重试
-- 必须命中同一条 run，而不是把同一个问题跑两遍。依赖该唯一索引 +
-- enqueue_run 的 "on conflict (request_id) do nothing"。
--
-- 新库 chat_runs 为空，不需要先查历史重复。
begin;

create unique index if not exists chat_runs_request_id_uidx
  on chat_runs (request_id);

commit;
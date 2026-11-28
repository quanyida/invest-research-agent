-- 011: run 创建幂等
--
-- API 通过 AgentClient 创建 run 时，``request_id`` 是稳定的幂等键：
-- HTTP 超时后重试必须命中同一条 run，而不是把同一个问题跑两遍。
-- 建唯一索引前先确认历史数据没有重复 request_id。

begin;

do $$
declare
  dup_count integer;
begin
  select count(*) into dup_count
    from (
      select request_id
        from chat_runs
       group by request_id
      having count(*) > 1
    ) duplicated;
  if dup_count > 0 then
    raise exception 'duplicate request_id in chat_runs: % groups', dup_count;
  end if;
end
$$;

create unique index if not exists chat_runs_request_id_uidx
  on chat_runs (request_id);

commit;
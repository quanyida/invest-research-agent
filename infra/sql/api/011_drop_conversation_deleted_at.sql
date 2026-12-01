-- API DB: 下架会话删除功能，去掉软删列。
--
-- 前端从未提供删除会话的入口，DELETE 路由、AgentClient.invalidate_memory、
-- Agent 侧 /memory/invalidate 接口和 memory_epoch 围栏一并移除。
-- 执行前先统计会被恢复显示的软删会话；这些行在列删除后重新出现在会话列表里，
-- 需要清掉请先手工处理。
begin;

do $$
declare
  pending int;
begin
  select count(*) into pending from conversations where deleted_at is not null;
  if pending > 0 then
    raise warning '删除 deleted_at 后，% 条已软删的会话会重新出现在列表中', pending;
  end if;
end $$;

alter table conversations drop column if exists deleted_at;

commit;

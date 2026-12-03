-- 完整重建与正常增量任务分离。
--
-- 正常增量任务只拉各水位之后的历史；只有在首次初始化、数据损坏恢复或
-- 人工触发时才走完整重建（从第 1 轮开始分页读取）。两种模式不能混用，
-- 否则一次重建失败会让增量任务反复全量拉取。
--
-- rebuild_requested 由入队方置位，worker 领取时读取；重建未走完（任务
-- partial）时标记保留，直到任务完成出队。
begin;

alter table conversation_memory_queue
  add column if not exists rebuild_requested boolean not null default false;

commit;

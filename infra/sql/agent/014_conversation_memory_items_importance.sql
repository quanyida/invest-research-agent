-- LLM 语义抽取：新增 fact 类型后，用 importance 表示条目对本会话研究的重要性，
-- 供上下文组装在预算内优先注入。
--
-- 说明：
-- * kind 在白名单中维护（Python 侧 MEMORY_ITEM_KINDS），本表原本没有 kind CHECK 约束，
--   因此新增 fact 不需要改已有约束；
-- * importance 与 confidence 分离：confidence 表示抽取可信度，importance 表示研究价值；
-- * 只新增可空列，历史条目保持 NULL，读取时按 nulls last 处理。
begin;

alter table conversation_memory_items
  add column if not exists importance numeric(4, 3);

create index if not exists conversation_memory_items_importance_idx
  on conversation_memory_items
     (tenant_id, user_id, conversation_id, status, importance desc nulls last);

commit;
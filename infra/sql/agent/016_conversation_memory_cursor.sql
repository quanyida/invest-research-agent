-- 业务记忆水位（异步写入的唯一状态）。
--
-- 设计要点：
-- * 每轮结束只投递一个 memory_task，四部分记忆由任务按水位增量写入；
-- * 四个水位各自单调递增，任一部分落后不影响其它部分；
-- * 水位不是唯一真相：item/segment/topic/overview 均可由各自表重建；
-- * 本表只被 worker 写，对话线程只读水位用于判定（压缩时不写）；
-- * RLS 与 conversation_summary_segments 保持一致。
begin;

create table if not exists conversation_memory_cursor (
  conversation_id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,

  item_through_turn integer not null default 0,
  segment_through integer not null default 0,
  topic_through_segment integer not null default 0,
  overview_covered_turn integer not null default 0,
  last_task_turn integer not null default 0,

  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),

  constraint conversation_memory_cursor_watermark_check
    check (
      item_through_turn >= 0
      and segment_through >= 0
      and topic_through_segment >= 0
      and overview_covered_turn >= 0
      and last_task_turn >= 0
    )
);

create index if not exists conversation_memory_cursor_lag_idx
  on conversation_memory_cursor (updated_at)
  where segment_through < last_task_turn;

alter table conversation_memory_cursor enable row level security;
alter table conversation_memory_cursor force row level security;

drop policy if exists conversation_memory_cursor_owner
  on conversation_memory_cursor;
create policy conversation_memory_cursor_owner
  on conversation_memory_cursor
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

-- 调度队列：每会话只保留一行，worker 用 SKIP LOCKED 领取。
-- 不启用 RLS：只有内部 worker 访问，且领取时尚未知道 tenant。
create table if not exists conversation_memory_queue (
  conversation_id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  target_turn integer not null,
  claimed_until timestamptz,
  updated_at timestamptz not null default now()
);

create index if not exists conversation_memory_queue_pending_idx
  on conversation_memory_queue (updated_at)
  where claimed_until is null;

commit;

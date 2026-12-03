-- 统一记忆检索的 ILIKE 加速索引（pg_trgm GIN）。
--
-- 检索引擎对中文按"字/双字/三字"切片后走 `content ilike any(:patterns)`：
-- 没有 trigram 索引时每次都是全表扫描，会话越长越慢。pg_trgm 是 contrib
-- 内置扩展，便携版 PG 一般自带；若当前实例没有该扩展文件（或账号无权
-- 创建扩展），迁移**降级为不加索引**而不是失败——检索功能本身不依赖索引，
-- 只是退化为顺序扫描。
begin;

do $$
begin
  if exists (
    select 1 from pg_available_extensions where name = 'pg_trgm'
  ) then
    begin
      create extension if not exists pg_trgm;
    exception when others then
      raise notice 'pg_trgm 创建失败，跳过索引：%', sqlerrm;
    end;
  end if;
end $$;

do $$
begin
  if not exists (select 1 from pg_extension where extname = 'pg_trgm') then
    raise notice 'pg_trgm 不可用，检索将走顺序扫描';
    return;
  end if;

  if to_regclass('conversation_memory_items') is not null then
    execute 'create index if not exists idx_memory_items_content_trgm'
            ' on conversation_memory_items using gin (content gin_trgm_ops)';
  end if;

  if to_regclass('conversation_summary_segments') is not null then
    execute 'create index if not exists idx_summary_segments_text_trgm'
            ' on conversation_summary_segments using gin (summary gin_trgm_ops)';
  end if;

  if to_regclass('conversation_topic_summaries') is not null then
    execute 'create index if not exists idx_topic_summaries_text_trgm'
            ' on conversation_topic_summaries using gin (summary gin_trgm_ops)';
  end if;
end $$;

commit;

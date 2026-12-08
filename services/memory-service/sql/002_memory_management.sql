-- 记忆服务：v2 记忆管理与混合检索所需的列与索引（幂等，可反复执行）
-- 目标库：invest_agent（与 schema.sql 同一个库）
--
-- 用法：
--   psql "$MEMSVC_DATABASE_URL" -f sql/002_memory_management.sql
--
-- 只加列加索引，不改动已有行；历史数据的 source 默认 user_explicit，
-- valid_from 默认取 created_at，避免把旧记忆误判成"刚刚生效"。

ALTER TABLE memories ADD COLUMN IF NOT EXISTS tenant_id text;
ALTER TABLE memories ADD COLUMN IF NOT EXISTS dimension text;
ALTER TABLE memories ADD COLUMN IF NOT EXISTS event_time timestamptz;
ALTER TABLE memories ADD COLUMN IF NOT EXISTS valid_from timestamptz;

-- source 带默认值，避免老行为（全部当作用户观点）在迁移后被误解释
ALTER TABLE memories ADD COLUMN IF NOT EXISTS source text;
UPDATE memories SET source = 'user_explicit' WHERE source IS NULL;
ALTER TABLE memories ALTER COLUMN source SET DEFAULT 'user_explicit';

-- 历史行：生效时间回填为写入时间，不用 now()，否则所有旧记忆都会"刚刚生效"
UPDATE memories SET valid_from = created_at WHERE valid_from IS NULL;
ALTER TABLE memories ALTER COLUMN valid_from SET DEFAULT now();

COMMENT ON COLUMN memories.dimension IS '观点维度：fundamental/valuation/buy_intent/horizon/risk';
COMMENT ON COLUMN memories.source IS 'user_explicit/user_inferred/agent_generated/external_source';
COMMENT ON COLUMN memories.event_time IS '事件实际发生时间，与 created_at（写入时间）分开';

-- 冲突判定：同用户 + 同类型 + 同实体
CREATE INDEX IF NOT EXISTS idx_memories_entity
    ON memories (user_id, kind, upper(coalesce(metadata->>'ticker', metadata->>'entity',
        metadata->>'theme', metadata->>'symbol', '')))
    WHERE valid_until IS NULL;

-- 关键词召回：content ILIKE 无法走 btree，这里用 pg_trgm 的 GIN 支撑子串匹配。
-- 扩展不存在时跳过（sql/schema.sql 里不强制依赖）。
DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
    CREATE INDEX IF NOT EXISTS idx_memories_content_trgm
        ON memories USING gin (content gin_trgm_ops)
        WHERE valid_until IS NULL;
EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'skip pg_trgm index: %', SQLERRM;
END $$;

-- 租户 + 时间过滤
CREATE INDEX IF NOT EXISTS idx_memories_tenant_time
    ON memories (tenant_id, user_id, coalesce(event_time, created_at) DESC)
    WHERE valid_until IS NULL;

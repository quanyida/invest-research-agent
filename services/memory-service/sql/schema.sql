-- 记忆服务表结构
-- 依赖: pgvector (已装 pgvector 0.8.7)
-- 目标库: invest_agent

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS memories (
    id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       text        NOT NULL,
    agent_id      text,
    session_id    text,
    kind          text        NOT NULL DEFAULT 'episode',
    content       text        NOT NULL,
    embedding     vector(1024) NOT NULL,
    metadata      jsonb       NOT NULL DEFAULT '{}'::jsonb,
    importance    real        NOT NULL DEFAULT 0.5,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    valid_until   timestamptz,
    superseded_by uuid        REFERENCES memories (id) ON DELETE SET NULL
);

COMMENT ON TABLE memories IS 'Agent 长期记忆，一条记录一个原子事实';
COMMENT ON COLUMN memories.kind IS 'profile/viewpoint/fact/episode';
COMMENT ON COLUMN memories.valid_until IS '非空表示已失效，检索时过滤';

-- 向量索引：cosine 距离
CREATE INDEX IF NOT EXISTS idx_memories_embedding
    ON memories USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- 活跃记忆的常规检索
CREATE INDEX IF NOT EXISTS idx_memories_active
    ON memories (user_id, kind, created_at DESC)
    WHERE valid_until IS NULL;

-- 会话维度回溯
CREATE INDEX IF NOT EXISTS idx_memories_session
    ON memories (session_id)
    WHERE session_id IS NOT NULL;

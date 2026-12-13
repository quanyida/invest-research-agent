-- 会话块表 + 记忆溯源指针
-- 依赖: 002_memory_management.sql（memories 已存在）
-- 目标库: memory

-- ---------------------------------------------------------------
-- 1. memories 溯源指针
-- ---------------------------------------------------------------
-- 指向 api_db.messages.id。跨库，不建外键，靠写入侧保证。
-- 允许 NULL：external_source 类记忆（iFinD 导入等）不来自对话。
ALTER TABLE memories ADD COLUMN IF NOT EXISTS episode_id uuid;

-- 反向查询用：某条消息被删后，反查它派生出的记忆有哪些。
-- 检索不走这一列。
CREATE INDEX IF NOT EXISTS idx_memories_episode
    ON memories (episode_id)
    WHERE episode_id IS NOT NULL;

COMMENT ON COLUMN memories.episode_id IS
    '来源消息 id，指向 api_db.messages；NULL 表示非对话来源';

-- ---------------------------------------------------------------
-- 2. 会话块
-- ---------------------------------------------------------------
-- 一块 = 固定 N 个 request 的问答摘要，按 request 对齐而不是按轮次，
-- 因为一问一答共享 request_id，天然配对。
CREATE TABLE IF NOT EXISTS session_blocks (
    id              bigserial   PRIMARY KEY,
    tenant_id       text,
    user_id         text        NOT NULL,
    conversation_id text        NOT NULL,
    from_request    uuid        NOT NULL,
    to_request      uuid        NOT NULL,
    message_ids     uuid[]      NOT NULL,
    msg_started_at  timestamptz NOT NULL,
    summary         text        NOT NULL,
    topics          text[]      NOT NULL DEFAULT '{}',
    -- 不建 HNSW：单用户块数在千级，seq scan 几十毫秒即可，
    -- 建索引反而增加写入成本。等单用户过万再考虑。
    embedding       vector(1024),
    created_at      timestamptz NOT NULL DEFAULT now(),
    -- 同一个起点只允许一块：重复触发时 ON CONFLICT 直接跳过
    UNIQUE (conversation_id, from_request)
);

COMMENT ON TABLE session_blocks IS
    '会话块：每 N 个 request 一段摘要，用于跨块远距离召回';

COMMENT ON COLUMN session_blocks.message_ids IS
    '本块覆盖的消息 id，回读原文按此展开';

COMMENT ON COLUMN session_blocks.from_request IS
    '本块起始 request_id，与 to_request 一起标识区间';

-- 按会话 + 时间取最近若干块（会话内检索走这条）
CREATE INDEX IF NOT EXISTS idx_blocks_conv_time
    ON session_blocks (conversation_id, msg_started_at DESC);

-- 跨会话取块（scope=all 走这条）
CREATE INDEX IF NOT EXISTS idx_blocks_user_time
    ON session_blocks (user_id, msg_started_at DESC);
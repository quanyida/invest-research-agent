-- 记忆服务表结构 v2（四层：transcript 索引 / notes / 页 / 注入层由代码合成）
-- 依赖：pgvector 0.8.x、pg_trgm（均为 CREATE EXTENSION 自带）
-- 目标库：memory
--
-- 设计依据：Anthropic《The components of agent memory》(2026-11-06)
--   L1 = transcript 的检索索引，原文仍在 api_db.messages，这里只存截断副本 + 指针
--   L2 = notes，只有模型判断"不写下来就会消失"的内容才落到这里
--   L3 = 页，dreaming 跨会话整理出的当前状态，不是 wiki（不建链接图）
--   L4 = 不落表，/context 每次按预算从 L2、L3 现拼，保持小
--
-- 幂等：可重复执行。彻底重建请先跑 sql/reset.sql。

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------- L1 事件日志
-- 一行 = 一轮对话。原文的权威副本在 api_db，这里存截断副本供检索，
-- 命中后用 request_id 回 api-service 取全文（conversation_read）。
-- 不存 tickers 列：按标的过滤走 memories.topic 或 memory_pages，不在这里做语义固化。

CREATE TABLE IF NOT EXISTS mem_turns (
    request_id      uuid PRIMARY KEY,
    tenant_id       text,
    user_id         text        NOT NULL,
    conversation_id text        NOT NULL,
    turn            integer     NOT NULL DEFAULT 0,
    user_text       text        NOT NULL,
    assistant_text  text        NOT NULL DEFAULT '',
    message_ids     uuid[]      NOT NULL DEFAULT '{}',
    embedding       vector(1024),
    created_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE mem_turns IS 'L1：轮次级 transcript 索引，原文在 api_db，靠 request_id 回读';
COMMENT ON COLUMN mem_turns.user_text IS '用户原话，超长截断尾部；截断不影响回读原文';
COMMENT ON COLUMN mem_turns.assistant_text IS '回答前段截断，只用于检索，不用于引用';

CREATE INDEX IF NOT EXISTS idx_turns_user_time
    ON mem_turns (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_turns_user_conv
    ON mem_turns (user_id, conversation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_turns_user_text_trgm
    ON mem_turns USING gin (user_text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_turns_embedding
    ON mem_turns USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- ---------------------------------------------------------------- L2 notes
-- 一列 = 一件事，不再用 jsonb 装三件事。
-- topic      归一化锚点（NVDA / 光模块 / 筛选条件），空串表示没有锚点
-- dimension  观点维度，与 topic 一起构成"同一件事"的判定键
-- stance     方向：bullish/bearish/neutral，空串表示不是观点
-- reason     为什么记（判定的依据），dreaming 靠它判真伪
-- source_request 指向 mem_turns.request_id，故意不建外键：允许指针悬空

CREATE TABLE IF NOT EXISTS memories (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         text        NOT NULL,
    tenant_id       text,
    conversation_id text,
    kind            text        NOT NULL DEFAULT 'episode'
                    CHECK (kind IN ('profile', 'viewpoint', 'fact', 'episode')),
    topic           text        NOT NULL DEFAULT '',
    dimension       text        NOT NULL DEFAULT '',
    stance          text        NOT NULL DEFAULT '',
    content         text        NOT NULL,
    reason          text        NOT NULL DEFAULT '',
    source          text        NOT NULL DEFAULT 'user_explicit',
    event_time      timestamptz,
    valid_from      timestamptz NOT NULL DEFAULT now(),
    valid_until     timestamptz,
    superseded_by   uuid        REFERENCES memories (id) ON DELETE SET NULL,
    source_request  uuid,
    embedding       vector(1024) NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE memories IS 'L2：notes，原子事实/观点/偏好，每条自带主语';
COMMENT ON COLUMN memories.topic IS '归一化锚点，用于"同一件事"的合并与精确过滤';
COMMENT ON COLUMN memories.dimension IS 'viewpoint 的维度：fundamental/valuation/buy_intent/horizon/risk';
COMMENT ON COLUMN memories.reason IS '为什么记；dreaming 对照原文时用它判断这条是否还成立';
COMMENT ON COLUMN memories.valid_until IS '非空表示已被取代，检索时过滤';

CREATE INDEX IF NOT EXISTS idx_mem_active
    ON memories (user_id, kind, created_at DESC)
    WHERE valid_until IS NULL;
CREATE INDEX IF NOT EXISTS idx_mem_topic
    ON memories (user_id, kind, topic, dimension)
    WHERE valid_until IS NULL;
CREATE INDEX IF NOT EXISTS idx_mem_content_trgm
    ON memories USING gin (content gin_trgm_ops)
    WHERE valid_until IS NULL;
CREATE INDEX IF NOT EXISTS idx_mem_embedding
    ON memories USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- ---------------------------------------------------------------- L3 页
-- 一个页 = 一个主题的"当前状态"。dreaming 重写 body，不追加。
-- 不建页间链接：文章里的 wiki 在纯文本语料上会长成原文的 1.77 倍，
-- 而我们没有模型可点开的导航工具，链接只是死指针。

CREATE TABLE IF NOT EXISTS memory_pages (
    id               bigserial   PRIMARY KEY,
    user_id          text        NOT NULL,
    page_key         text        NOT NULL,
    page_type        text        NOT NULL DEFAULT 'topic'
                     CHECK (page_type IN ('stock', 'theme', 'strategy', 'profile')),
    title            text        NOT NULL,
    body             text        NOT NULL DEFAULT '',
    meta             jsonb       NOT NULL DEFAULT '{}'::jsonb,
    memory_count     integer     NOT NULL DEFAULT 0,
    version          integer     NOT NULL DEFAULT 1,
    last_dreamed_at  timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_memory_page UNIQUE (user_id, page_key)
);

COMMENT ON TABLE memory_pages IS 'L3：主题页，dreaming 维护的当前状态，注入层只引用标题与 key';
COMMENT ON COLUMN memory_pages.meta IS '轻量附加信息（stance/来源计数等），不建索引、不做过滤键';

-- 事件流：页的每次变更记一行，便于回答"什么时候改的、因为哪条记忆"
CREATE TABLE IF NOT EXISTS memory_page_events (
    id          bigserial   PRIMARY KEY,
    page_id     bigint      NOT NULL REFERENCES memory_pages (id) ON DELETE CASCADE,
    request_id  uuid,
    memory_id   uuid,
    delta       text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_page_events_page
    ON memory_page_events (page_id, created_at DESC);

-- ---------------------------------------------------------------- 作业与断点
-- 进程内 create_task 一重启就没，写入排队走这张表。

CREATE TABLE IF NOT EXISTS pending_jobs (
    id          bigserial   PRIMARY KEY,
    job_type    text        NOT NULL,
    user_id     text,
    payload     jsonb       NOT NULL DEFAULT '{}'::jsonb,
    status      text        NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'running', 'done', 'failed')),
    attempts    integer     NOT NULL DEFAULT 0,
    next_run_at timestamptz NOT NULL DEFAULT now(),
    last_error  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- 同一 request 的同类作业只能有一条在途：注意这是独立索引，
-- 表约束里不合法（payload->>'request_id' 是表达式，不是列）
CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_job
    ON pending_jobs (job_type, (payload ->> 'request_id'))
    WHERE status IN ('pending', 'running') AND payload ? 'request_id';

CREATE INDEX IF NOT EXISTS idx_pending_due
    ON pending_jobs (next_run_at)
    WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS dream_state (
    user_id        text        PRIMARY KEY,
    last_dream_at  timestamptz,
    last_turn_at   timestamptz,
    last_memory_at timestamptz,
    runs           integer     NOT NULL DEFAULT 0,
    notes          text
);

COMMENT ON TABLE dream_state IS 'dreaming 断点：按时间水位续跑，不用 id 列表';

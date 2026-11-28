-- Agent 审计表：证据、工具调用、LLM 调用。
--
-- 这三张表原本在单库的 001_schema.sql 里，并且带
--   foreign key (tenant_id, user_id)  references users      -- API 表
--   foreign key (tenant_id, message_id) references messages -- API 表
-- 拆库后这些外键必须全部去掉：Agent DB 里没有 users/messages，
-- tenant_id / user_id / message_id 只是业务关联值，完整性由写入方保证。
--
-- channel 直接建在 evidence 上（单库阶段是 007 才补的列），
-- channel 只能由工具注册信息推导，禁止从上游响应或模型输出取值。
begin;

create table if not exists evidence (
  id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  message_id uuid not null,
  seq int not null,
  tool text not null,
  server text not null,
  upstream_tool text not null,
  args jsonb not null default '{}'::jsonb,
  args_hash text not null,
  query_text text,
  period_end date,
  data_as_of timestamptz,
  as_of_label text,
  fetched_at timestamptz not null,
  payload jsonb not null,
  facts jsonb not null default '[]'::jsonb,
  raw_excerpt text,
  truncated boolean not null default false,
  parse_quality numeric(3,2) not null default 0.90 check (parse_quality between 0 and 1),
  parser_version text,
  tool_schema_hash text,
  source_title text,
  source_url text,
  source_publisher text,
  source_published_at timestamptz,
  channel text not null default 'unknown',
  unique (message_id, seq),
  unique (tenant_id, id)
);
create index if not exists evidence_message_seq_idx on evidence (message_id, seq);
create index if not exists evidence_channel_idx on evidence (channel, fetched_at desc);

create table if not exists tool_calls (
  id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  message_id uuid not null,
  conversation_id uuid not null,
  request_id uuid not null,
  parent_id uuid,
  step int not null default 1,
  tool text not null,
  server text not null,
  upstream_tool text not null,
  args jsonb not null default '{}'::jsonb,
  args_hash text not null,
  query_text text,
  status text not null,
  cached boolean not null default false,
  latency_ms int not null,
  error_code text,
  created_at timestamptz not null default now()
);
create index if not exists tool_calls_tenant_created_idx
  on tool_calls (tenant_id, created_at desc);

create table if not exists llm_calls (
  id uuid primary key,
  tenant_id uuid not null,
  user_id uuid not null,
  message_id uuid not null,
  request_id uuid not null,
  purpose text not null,
  model text not null,
  prompt_version text,
  temperature numeric(3,2),
  max_tokens int,
  prompt_tokens int not null default 0,
  completion_tokens int not null default 0,
  reasoning_tokens int not null default 0,
  finish_reason text,
  latency_ms int not null,
  status text not null,
  created_at timestamptz not null default now()
);
create index if not exists llm_calls_tenant_created_idx
  on llm_calls (tenant_id, created_at desc);

commit;
-- 用户投资画像：一张画像主表 + 一张变更事件表
-- 归属 API DB（用户域）。Agent 侧不直连，通过 /internal/v1 只读接口获取。
begin;

create table if not exists user_investment_profiles (
  user_id             uuid primary key,
  tenant_id           uuid not null,
  -- 五维度画像，JSONB；未表达的字段为 null 或空数组，缺失即"用户没说过"
  profile             jsonb not null default '{}'::jsonb,
  -- 乐观锁：每次写入 +1，PATCH 可带 expected_version 防并发覆盖
  version             integer not null default 1,
  -- 用户在页面上手改过的字段路径，自动提取不得覆盖
  user_edited_fields  text[] not null default '{}',
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now()
);

create index if not exists user_investment_profiles_tenant_idx
  on user_investment_profiles (tenant_id);

create table if not exists user_memory_events (
  id                     bigserial primary key,
  user_id                uuid not null,
  tenant_id              uuid not null,
  -- 例如 investment_basics.markets / risk_preferences.risk_tolerance
  field_path             text not null,
  old_value              jsonb,
  new_value              jsonb,
  -- user_edit | onboarding | extracted | confirmed
  source                 text not null,
  source_conversation_id uuid,
  source_message_id      uuid,
  change_reason          text,
  -- explicit（用户明说） | inferred（行为推断） | confirmed（用户确认过推断）
  confidence             text not null default 'explicit',
  created_at             timestamptz not null default now()
);

create index if not exists user_memory_events_user_idx
  on user_memory_events (tenant_id, user_id, created_at desc);

alter table user_investment_profiles enable row level security;
alter table user_investment_profiles force row level security;
alter table user_memory_events enable row level security;
alter table user_memory_events force row level security;

drop policy if exists user_investment_profiles_owner on user_investment_profiles;
create policy user_investment_profiles_owner on user_investment_profiles
  using (
    tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
    and user_id = nullif(current_setting('app.user_id', true), '')::uuid
  )
  with check (
    tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
    and user_id = nullif(current_setting('app.user_id', true), '')::uuid
  );

drop policy if exists user_memory_events_owner on user_memory_events;
create policy user_memory_events_owner on user_memory_events
  using (
    tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
    and user_id = nullif(current_setting('app.user_id', true), '')::uuid
  )
  with check (
    tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
    and user_id = nullif(current_setting('app.user_id', true), '')::uuid
  );

-- 服务账号需要对 bigserial 的序列有使用权
grant usage, select on sequence user_memory_events_id_seq to invest_api;

commit;

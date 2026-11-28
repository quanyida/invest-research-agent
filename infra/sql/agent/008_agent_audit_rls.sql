-- 审计表 RLS：evidence / tool_calls / llm_calls 都按 (tenant_id, user_id) 隔离。
-- 单库阶段这段在 002_rls.sql 里；拆库后跟随审计表迁到 Agent DB。
-- 迁移回填由 scripts/migrate_split_db.py 以表所有者身份执行，因此这里无需
-- 临时关闭 FORCE RLS。
begin;

alter table evidence enable row level security;
alter table tool_calls enable row level security;
alter table llm_calls enable row level security;

alter table evidence force row level security;
alter table tool_calls force row level security;
alter table llm_calls force row level security;

drop policy if exists evidence_owner on evidence;
create policy evidence_owner on evidence
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

drop policy if exists tool_calls_owner on tool_calls;
create policy tool_calls_owner on tool_calls
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

drop policy if exists llm_calls_owner on llm_calls;
create policy llm_calls_owner on llm_calls
  using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
     and user_id = nullif(current_setting('app.user_id', true), '')::uuid);

commit;
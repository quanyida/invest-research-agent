-- REQ-AGENT-007 v1.2: bounded failure bookkeeping, no transcript text.
begin;
create table conversation_summary_invalid (
    tenant_id uuid not null, user_id uuid not null, conversation_id uuid not null,
    source_digest text not null, model text not null,
    primary key (tenant_id, user_id, conversation_id, model, source_digest)
);
alter table conversation_summary_invalid enable row level security;
alter table conversation_summary_invalid force row level security;
create policy conversation_summary_invalid_owner on conversation_summary_invalid
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid);
commit;

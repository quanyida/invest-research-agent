-- Agent DB only. No change to API transcript or to the Outbox.
begin;
create table conversation_handoffs (
    tenant_id uuid not null, user_id uuid not null, conversation_id uuid not null,
    summary_text text not null check (btrim(summary_text) <> ''),
    covered_through_message_id uuid not null,
    covered_through_turn integer not null check (covered_through_turn > 0),
    source_digest text not null, version bigint not null check (version > 0),
    model text not null, token_count integer not null check (token_count > 0),
    updated_at timestamptz not null default now(),
    primary key (tenant_id, user_id, conversation_id)
);
alter table conversation_handoffs enable row level security;
alter table conversation_handoffs force row level security;
create policy conversation_handoffs_owner on conversation_handoffs
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid);
grant select, insert, update on conversation_handoffs to invest_agent;
drop index outbox_summary_cursor;
drop table conversation_summary_segments;
drop table conversation_summary_invalid;
drop table conversation_summary_jobs;
drop table conversation_summary_overviews_legacy;
drop function queue_conversation_summary();
-- Allow the new consumer to recompute history on the next completed Run;
-- existing summary receipts and independent Memory deliveries are untouched.
commit;

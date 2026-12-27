-- Roll back schema only. Old rows require a pre-migration backup.
begin;
drop table conversation_handoffs;
create table conversation_summary_segments (
    tenant_id uuid not null, user_id uuid not null, conversation_id uuid not null,
    segment_index integer not null check (segment_index > 0),
    version integer not null check (version > 0), source_digest text not null,
    start_turn integer not null, end_turn integer not null,
    start_message_id uuid not null, end_message_id uuid not null,
    source_message_ids uuid[] not null, source_message_count integer not null,
    summary_json jsonb not null, search_terms text[] not null,
    token_count integer not null, created_at timestamptz not null default now(),
    primary key (tenant_id, user_id, conversation_id, segment_index, version),
    unique (tenant_id, user_id, conversation_id, segment_index, source_digest),
    check (source_message_count = 20 and cardinality(source_message_ids) = source_message_count)
);
create index conversation_summary_segments_conversation on conversation_summary_segments (conversation_id);
create index conversation_summary_segments_terms on conversation_summary_segments using gin (search_terms);
create table conversation_summary_overviews (
    tenant_id uuid not null, user_id uuid not null, conversation_id uuid not null,
    version integer not null check (version > 0), source_digest text not null,
    source_segment_versions jsonb not null, summary_json jsonb not null,
    token_count integer not null, created_at timestamptz not null default now(),
    primary key (tenant_id, user_id, conversation_id, version),
    unique (tenant_id, user_id, conversation_id, source_digest)
);
create index conversation_summary_overviews_conversation on conversation_summary_overviews (conversation_id);
-- Like chat_runs dispatch, workers claim across owners. This table contains only
-- routing identifiers/lease metadata, no user text or summary payload.
create table conversation_summary_jobs (
    tenant_id uuid not null, user_id uuid not null, conversation_id uuid not null,
    target_message_id uuid, target_request_id uuid,
    revision bigint not null default 1, attempts integer not null default 0,
    available_at timestamptz not null default now(), lease_until timestamptz,
    claim_token uuid,
    primary key (tenant_id, user_id, conversation_id)
);
create index conversation_summary_jobs_due on conversation_summary_jobs (available_at) where attempts < 8;
alter table conversation_summary_segments enable row level security;
alter table conversation_summary_segments force row level security;
alter table conversation_summary_overviews enable row level security;
alter table conversation_summary_overviews force row level security;
create policy conversation_summary_segments_owner on conversation_summary_segments
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid);
create policy conversation_summary_overviews_owner on conversation_summary_overviews
    using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid)
    with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
       and user_id = nullif(current_setting('app.user_id', true), '')::uuid);
-- Publish source coordinates atomically with a successful fenced Run. API Service
-- still owns the transcript. The summary worker waits for API reconciliation.
create function queue_conversation_summary() returns trigger language plpgsql as $$
begin
    if new.status = 'done' and btrim(new.answer) <> '' and coalesce(new.turn, 0) >= 10 then
        insert into conversation_summary_jobs
            (tenant_id, user_id, conversation_id, target_message_id, target_request_id, available_at)
        values (new.tenant_id, new.user_id, new.conversation_id, new.message_id,
                (select request_id from chat_runs where id = new.run_id and tenant_id = new.tenant_id and user_id = new.user_id),
                now() + interval '1 second')
        on conflict (tenant_id, user_id, conversation_id) do update
        set target_message_id = excluded.target_message_id, target_request_id = excluded.target_request_id,
            revision = conversation_summary_jobs.revision + 1, attempts = 0,
            available_at = excluded.available_at;
    end if;
    return new;
end $$;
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
-- Keep old data for a rollback; runtime no longer reads or updates it.
alter table conversation_summary_overviews rename to conversation_summary_overviews_legacy;
revoke all on table conversation_summary_overviews_legacy from invest_agent;

alter table conversation_summary_jobs add column target_turn integer,
    add column target_finished_at timestamptz;
grant select, insert, update, delete on conversation_summary_segments,
    conversation_summary_invalid, conversation_summary_jobs to invest_agent;
create index outbox_summary_cursor on outbox_events
    (tenant_id, user_id, conversation_id, turn, completed_at, request_id)
    where event_type = 'RunCompleted';
delete from schema_migrations where filename = '017_conversation_handoffs.sql';
commit;

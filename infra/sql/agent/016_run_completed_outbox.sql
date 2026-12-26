-- REQ-AGENT-026: Agent DB only. Payloads contain routing identifiers, not transcript text.
begin;
create table outbox_events (
    event_id uuid primary key,
    event_type text not null,
    run_id uuid not null,
    tenant_id uuid not null,
    user_id uuid not null,
    conversation_id uuid not null,
    message_id uuid not null,
    request_id uuid not null,
    run_type text not null,
    turn integer,
    completed_at timestamptz not null,
    payload_version integer not null default 1,
    memory_eligible boolean not null,
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'published', 'retry', 'failed')),
    attempts integer not null default 0,
    available_at timestamptz not null default now(),
    claim_token uuid,
    lease_until timestamptz,
    last_error text,
    unique (run_id, event_type),
    check ((status = 'processing') = (claim_token is not null and lease_until is not null))
);
create index outbox_due on outbox_events (available_at, completed_at, event_id)
    where status in ('pending','retry');
create index outbox_expired on outbox_events (lease_until, event_id)
    where status = 'processing';
create index outbox_summary_cursor on outbox_events
    (tenant_id, user_id, conversation_id, turn, completed_at, request_id)
    where event_type = 'RunCompleted';
create table event_consumptions (
    consumer_name text not null,
    event_id uuid not null,
    consumed_at timestamptz not null default now(),
    primary key (consumer_name, event_id)
);
-- The old scheduling side effect came from a DB trigger, not Runtime.
drop trigger queue_conversation_summary on run_results;
alter table conversation_summary_jobs
    add column target_turn integer,
    add column target_finished_at timestamptz;
commit;

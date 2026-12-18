-- REQ-AGENT-003. Existing chat_runs already use lifecycle states.
begin;
alter table messages no force row level security;
update messages
set status = case status when 'degraded' then 'done' else 'failed' end,
    meta = meta || jsonb_build_object('legacy_status_003', status)
where status in ('degraded', 'error');
alter table messages force row level security;
commit;

-- REQ-AGENT-003. Existing chat_runs already use lifecycle states.
begin;
alter table run_results no force row level security;
update run_results
set status = case status when 'degraded' then 'done' else 'failed' end,
    meta = meta || jsonb_build_object('legacy_status_003', status)
where status in ('degraded', 'error');
alter table run_results force row level security;
commit;

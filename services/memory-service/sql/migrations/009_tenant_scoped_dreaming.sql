-- Scope Dreaming cursors and the one-active-job limit by tenant/user.
ALTER TABLE dreaming_cursors_v3 ADD COLUMN IF NOT EXISTS tenant_id text;
-- An old user-only watermark is safe to reuse only with one known owner.
WITH owners AS (
  SELECT user_id,min(tenant_id) tenant_id FROM memory_events_v3
  GROUP BY user_id HAVING count(DISTINCT tenant_id)=1 AND bool_and(nullif(trim(tenant_id),'') IS NOT NULL)
)
UPDATE dreaming_cursors_v3 c SET tenant_id=o.tenant_id
FROM owners o WHERE c.user_id=o.user_id AND c.tenant_id IS NULL;

DO $$
DECLARE null_tenant_count bigint;
BEGIN
  SELECT count(*) INTO null_tenant_count FROM memory_jobs_v3
    WHERE job_type IN ('dream_candidate','dream_reconcile') AND status IN ('pending','running')
      AND tenant_id IS NULL;
  IF null_tenant_count > 0 THEN
    RAISE EXCEPTION 'There are % active Dreaming jobs without tenant_id; resolve before migration', null_tenant_count;
  END IF;
  SELECT count(*) INTO null_tenant_count FROM dreaming_cursors_v3 WHERE tenant_id IS NULL;
  IF null_tenant_count > 0 THEN
    RAISE EXCEPTION 'There are % Dreaming cursors without tenant_id; assign ownership before migration', null_tenant_count;
  END IF;
END $$;

-- Retire legacy triggers. The scheduler re-scans all unconsumed events.
UPDATE memory_jobs_v3 SET status='done',locked_by=NULL,locked_until=NULL,updated_at=now()
WHERE job_type='dream_candidate' AND status IN ('pending','running');

DROP INDEX IF EXISTS uq_memjobs_one_dream_per_user;
CREATE UNIQUE INDEX IF NOT EXISTS uq_memjobs_one_dream_per_tenant_user
  ON memory_jobs_v3(tenant_id,user_id)
  WHERE job_type IN ('dream_candidate','dream_reconcile') AND status IN ('pending','running');

ALTER TABLE dreaming_cursors_v3 DROP CONSTRAINT IF EXISTS dreaming_cursors_v3_pkey;
ALTER TABLE dreaming_cursors_v3 ALTER COLUMN tenant_id SET NOT NULL;
ALTER TABLE dreaming_cursors_v3 ADD CONSTRAINT dreaming_cursors_v3_pkey PRIMARY KEY(tenant_id,user_id);
INSERT INTO memory_v3_schema_version(version) VALUES (9) ON CONFLICT DO NOTHING;

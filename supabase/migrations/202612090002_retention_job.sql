-- Run in the Supabase SQL Editor as the project database owner after migration 001.
-- Retention does not depend on the public GitHub builder staying enabled.
create extension if not exists pg_cron with schema pg_catalog;
grant usage on schema cron to postgres;
grant all privileges on all tables in schema cron to postgres;
select cron.schedule(
  'railchart-prune-tower-observations',
  '17 * * * *',
  'select public.prune_tower_observations();'
);
-- Verify in Integrations > Cron that this job succeeds. Paused databases cannot run jobs.

-- Run once in a new, dedicated Supabase project. No app can read raw observations.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;
create table private.tower_observations (
  id bigint generated always as identity primary key,
  contributor uuid not null references auth.users(id) on delete cascade,
  nonce uuid not null,
  radio text not null check(radio in ('GSM','UMTS','LTE','NR')),
  mcc int not null check(mcc in (404,405)), mnc int not null check(mnc between 0 and 999),
  area bigint not null check(area between 0 and 2147483646), cell bigint not null check(cell>=0),
  lat double precision not null check(lat between 6 and 38),
  lng double precision not null check(lng between 67 and 99),
  accuracy_m double precision not null check(accuracy_m>0 and accuracy_m<=30),
  observed_at timestamptz not null, received_at timestamptz not null default now(),
  consent_version int not null check(consent_version=1),
  unique(contributor,nonce,radio,mcc,mnc,area,cell,lat,lng,observed_at)
);
alter table private.tower_observations enable row level security;
revoke all on private.tower_observations from public, anon, authenticated;
create index tower_observation_age on private.tower_observations(received_at);
create index tower_contributor_age on private.tower_observations(contributor,received_at);
create unique index tower_observation_dedup on private.tower_observations(contributor,radio,mcc,mnc,area,cell,round(lat::numeric,3),round(lng::numeric,3),((observed_at at time zone 'UTC')::date));

create or replace function public.submit_tower_batch(p_rows jsonb,p_nonce uuid,p_consent_version int)
returns jsonb language plpgsql security definer set search_path=pg_catalog,private as $$
declare who uuid:=auth.uid(); r jsonb; accepted int:=0; stamp timestamptz;
begin
  if who is null then raise exception 'Authentication required'; end if;
  if p_consent_version is distinct from 1 or jsonb_typeof(p_rows) is distinct from 'array' or jsonb_array_length(p_rows)>64 or octet_length(p_rows::text)>50000 then raise exception 'Invalid contribution batch';end if;
  perform pg_advisory_xact_lock(hashtextextended(who::text,0));
  perform pg_advisory_xact_lock(712406405);
  if (select count(*) from private.tower_observations where received_at>now()-interval '1 day')+jsonb_array_length(p_rows)>10000 then raise exception 'Project contribution budget reached';end if;
  if (select count(*) from private.tower_observations where contributor=who and received_at>now()-interval '1 hour')+jsonb_array_length(p_rows)>128 then raise exception 'Contribution rate limit';end if;
  if (select count(*) from private.tower_observations where contributor=who and received_at>now()-interval '1 day')+jsonb_array_length(p_rows)>512 then raise exception 'Daily contribution limit';end if;
  for r in select value from jsonb_array_elements(p_rows) loop
    stamp=(r->>'observedAt')::timestamptz;
    if stamp<now()-interval '7 days' or stamp>now()+interval '1 minute' or coalesce((r->>'mocked')::boolean,true) or coalesce((r->>'serving')::boolean,false)=false then continue;end if;
    insert into private.tower_observations(contributor,nonce,radio,mcc,mnc,area,cell,lat,lng,accuracy_m,observed_at,consent_version)
    values(who,p_nonce,r->>'radio',(r->>'mcc')::int,(r->>'mnc')::int,(r->>'area')::bigint,(r->>'cell')::bigint,(r->>'lat')::double precision,(r->>'lng')::double precision,(r->>'accuracy')::double precision,stamp,1)
    on conflict do nothing;
    if found then accepted=accepted+1;end if;
  end loop;
  return jsonb_build_object('accepted',accepted);
end $$;
revoke all on function public.submit_tower_batch(jsonb,uuid,int) from public,anon;
grant execute on function public.submit_tower_batch(jsonb,uuid,int) to authenticated;

create or replace function public.withdraw_tower_contributions()
returns jsonb language plpgsql security definer set search_path=pg_catalog,private as $$
declare deleted int;
begin
  if auth.uid() is null then raise exception 'Authentication required';end if;
  delete from private.tower_observations where contributor=auth.uid();get diagnostics deleted=row_count;
  return jsonb_build_object('deleted',deleted);
end $$;
revoke all on function public.withdraw_tower_contributions() from public,anon;
grant execute on function public.withdraw_tower_contributions() to authenticated;

create or replace function public.export_tower_coverage(p_offset int default 0,p_limit int default 1000)
returns jsonb language sql security definer set search_path=pg_catalog,private as $$
 select coalesce(jsonb_agg(to_jsonb(q)),'[]'::jsonb) from (
  select radio,mcc,mnc,area,cell,round(lat::numeric,3)::double precision lat,round(lng::numeric,3)::double precision lng,
    150 accuracy_m,count(*)::int samples,count(distinct contributor)::int contributors,
    count(distinct (observed_at at time zone 'UTC')::date)::int days,
    max((observed_at at time zone 'UTC')::date)::text seen_day
  from private.tower_observations where observed_at>now()-interval '30 days'
  group by radio,mcc,mnc,area,cell,round(lat::numeric,3),round(lng::numeric,3)
  having count(*)>=5 and count(distinct contributor)>=3 and count(distinct (observed_at at time zone 'UTC')::date)>=2
  order by radio,mcc,mnc,area,cell,round(lat::numeric,3),round(lng::numeric,3)
  limit greatest(0,least(1000,p_limit)) offset greatest(0,p_offset)
 ) q;
$$;
revoke all on function public.export_tower_coverage(int,int) from public,anon,authenticated;
grant execute on function public.export_tower_coverage(int,int) to service_role;

-- Called by the database retention job and builder; never from an app.
create or replace function public.prune_tower_observations()
returns void language sql security definer set search_path=pg_catalog,private as $$
 delete from private.tower_observations where received_at<now()-interval '30 days';
$$;
revoke all on function public.prune_tower_observations() from public,anon,authenticated;
grant execute on function public.prune_tower_observations() to service_role;

-- Module 4, Phase 8: what keeps runs moving and spending in check (spec 6.1, 7.1, 7.3).
--
-- analysis_claims  one row per claim (start_run), for the Modal monthly cap:
--                  every claim counts (retries cost GPU time too), and with no
--                  link to the session, deleting one can't lower the count.
--                  Insert-only, so two workers claiming at once never wait on
--                  each other (a shared counter row would make them).
-- watchdog_runs    the minute task: fails runs running longer than the time
--                  limit with timeout; re-queues runs whose heartbeat stopped
--                  (attempts left) or fails them.
-- redispatch_queued_runs
--                  queued runs nobody claimed for a while (a lost spawn), with
--                  updated_at moved on so each is handed out at most once per period.
-- release_run      the local worker's Ctrl+C: the run goes back to the queue
--                  without using up an attempt.
-- All server only, like the other job functions.

create table public.analysis_claims (
  id          bigint generated always as identity primary key,
  runner      text not null check (runner in ('local', 'modal')),
  run_id      uuid not null,  -- no foreign key: the claim outlives a deleted session
  claimed_at  timestamptz not null default now()
);

create index analysis_claims_runner_time_idx on public.analysis_claims (runner, claimed_at);

comment on table public.analysis_claims is
  'One row per analysis run claimed; the Modal monthly cap counts this month''s. Server only.';

alter table public.analysis_claims enable row level security;
revoke all on public.analysis_claims from anon, authenticated;

create or replace function public.start_run(p_run public.analysis_module_runs, p_runner text)
returns public.analysis_module_runs
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_run public.analysis_module_runs;
begin
  update public.analysis_module_runs
     set status = 'running', attempts = attempts + 1, runner = p_runner,
         claimed_at = now(), started_at = now(), heartbeat_at = now(),
         finished_at = null, error_code = null
   where id = p_run.id
  returning * into v_run;

  update public.sessions
     set status = 'processing'
   where id = v_run.session_id and status = 'pending';

  insert into public.analysis_claims (runner, run_id) values (p_runner, v_run.id);

  return v_run;
end;
$$;

-- This calendar month's (UTC) claims for one runner.
create or replace function public.analysis_usage_count(p_runner text)
returns integer
language sql
stable
security definer
set search_path = ''
as $$
  select count(*)::integer from public.analysis_claims as c
   where c.runner = p_runner
     and c.claimed_at >= date_trunc('month', now() at time zone 'utc') at time zone 'utc';
$$;

create or replace function public.watchdog_runs(p_stale_s integer default 120, p_timeout_s integer default 900)
returns table (run_id uuid, action text)
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_run public.analysis_module_runs;
begin
  -- Running past the time limit: failed with timeout (no retry: it would take as long again).
  for v_run in
    select r.* from public.analysis_module_runs as r
     where r.status = 'running' and r.started_at < now() - make_interval(secs => p_timeout_s)
     order by r.started_at
     for update skip locked
  loop
    update public.analysis_module_runs
       set status = 'failed', error_code = 'timeout', finished_at = now()
     where id = v_run.id;
    perform public.finish_session_if_complete(v_run.session_id);
    run_id := v_run.id; action := 'timed_out';
    return next;
  end loop;

  -- No heartbeat: the runner is gone. Re-queue with attempts left, else fail.
  for v_run in
    select r.* from public.analysis_module_runs as r
     where r.status = 'running' and coalesce(r.heartbeat_at, r.started_at) < now() - make_interval(secs => p_stale_s)
     order by r.heartbeat_at
     for update skip locked
  loop
    if v_run.attempts < 2 then
      update public.analysis_module_runs
         set status = 'queued', runner = null, claimed_at = null, started_at = null, heartbeat_at = null
       where id = v_run.id;
      update public.sessions
         set progress = 5, progress_label = 'Waiting to start'
       where id = v_run.session_id and status = 'processing';
      run_id := v_run.id; action := 'requeued';
    else
      update public.analysis_module_runs
         set status = 'failed', error_code = 'internal_error', finished_at = now()
       where id = v_run.id;
      perform public.finish_session_if_complete(v_run.session_id);
      run_id := v_run.id; action := 'failed';
    end if;
    return next;
  end loop;
end;
$$;

create or replace function public.redispatch_queued_runs(p_older_s integer default 120, p_limit integer default 20)
returns setof uuid
language sql
security definer
set search_path = ''
as $$
  with due as (
    select r.id
      from public.analysis_module_runs as r
      join public.sessions as s on s.id = r.session_id
     where r.status = 'queued'
       and r.updated_at < now() - make_interval(secs => p_older_s)
       and s.media_status in ('audio_ready', 'ready')
     order by r.updated_at
     limit p_limit
       for update of r skip locked
  )
  update public.analysis_module_runs as r
     set updated_at = now()
    from due
   where r.id = due.id
  returning r.id;
$$;

create or replace function public.release_run(p_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_run public.analysis_module_runs;
begin
  update public.analysis_module_runs
     set status = 'queued', attempts = greatest(attempts - 1, 0), runner = null,
         claimed_at = null, started_at = null, heartbeat_at = null
   where id = p_id and status = 'running'
  returning * into v_run;
  if not found then
    return false;
  end if;
  update public.sessions
     set progress = 5, progress_label = 'Waiting to start'
   where id = v_run.session_id and status = 'processing';
  return true;
end;
$$;

revoke execute on function public.analysis_usage_count(text) from public, anon, authenticated;
revoke execute on function public.watchdog_runs(integer, integer) from public, anon, authenticated;
revoke execute on function public.redispatch_queued_runs(integer, integer) from public, anon, authenticated;
revoke execute on function public.release_run(uuid) from public, anon, authenticated;
revoke execute on function public.start_run(public.analysis_module_runs, text) from public, anon, authenticated;

grant execute on function public.analysis_usage_count(text) to service_role;
grant execute on function public.watchdog_runs(integer, integer) to service_role;
grant execute on function public.redispatch_queued_runs(integer, integer) to service_role;
grant execute on function public.release_run(uuid) to service_role;

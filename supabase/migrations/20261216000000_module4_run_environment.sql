-- Module 4: each run remembers which environment dispatched it (spec 7.3, 7.5).
--
-- One Supabase project serves the laptop (Modal dev) and the deployed app
-- (Modal main), and every backend runs a watchdog. Without this, a laptop's
-- watchdog would re-spawn a deployed upload on Modal dev (or the other way
-- round), and a laptop's local worker could take a deployed upload.
--
-- analysis_module_runs.environment  the backend's MODAL_ENVIRONMENT (dev, main)
--                                   for Modal, or 'local' for the local worker;
--                                   set when the backend queues or retries the run,
--                                   which is when it dispatches it.
-- watchdog_runs, redispatch_queued_runs   only touch runs of the caller's environment.
-- retry_session_runs                      re-stamps retried runs with the caller's environment.
-- claim_next_run('local', ...)            only takes runs queued for the local worker.

alter table public.analysis_module_runs add column environment text;
update public.analysis_module_runs set environment = 'dev' where environment is null;  -- every run so far
alter table public.analysis_module_runs
  alter column environment set not null,
  add constraint analysis_module_runs_environment_check check (environment ~ '^[a-z0-9][a-z0-9_-]{0,31}$');

comment on column public.analysis_module_runs.environment is
  'Who dispatched the run: the Modal environment (dev, main) or local. Each watchdog handles its own.';

create index analysis_module_runs_env_status_idx on public.analysis_module_runs (environment, status);

-- New signatures: the old ones go, so nothing can call them without an environment.
drop function public.watchdog_runs(integer, integer);
drop function public.redispatch_queued_runs(integer, integer);
drop function public.retry_session_runs(uuid, uuid);

create function public.watchdog_runs(p_environment text, p_stale_s integer default 120, p_timeout_s integer default 900)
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
     where r.environment = p_environment
       and r.status = 'running' and r.started_at < now() - make_interval(secs => p_timeout_s)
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
     where r.environment = p_environment
       and r.status = 'running' and coalesce(r.heartbeat_at, r.started_at) < now() - make_interval(secs => p_stale_s)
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

create function public.redispatch_queued_runs(p_environment text, p_older_s integer default 120,
                                              p_limit integer default 20)
returns setof uuid
language sql
security definer
set search_path = ''
as $$
  with due as (
    select r.id
      from public.analysis_module_runs as r
      join public.sessions as s on s.id = r.session_id
     where r.environment = p_environment
       and r.status = 'queued'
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

-- As in 20261214000000, plus the environment of the backend that retries (and dispatches) them.
create function public.retry_session_runs(p_session uuid, p_user uuid, p_environment text)
returns setof uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_session public.sessions;
  v_runs    uuid[];
begin
  select s.* into v_session
  from public.sessions as s
  where s.id = p_session and s.user_id = p_user
  for update;

  if not found
     or v_session.media_status not in ('audio_ready', 'ready')
     or v_session.status not in ('failed', 'partial_results') then
    return;
  end if;

  with retried as (
    update public.analysis_module_runs as r
       set status = 'queued', attempts = 0, runner = null, error_code = null, claimed_at = null,
           heartbeat_at = null, started_at = null, finished_at = null, metrics_ms = '{}'::jsonb,
           environment = p_environment, updated_at = now()
     where r.session_id = p_session and r.status = 'failed'
    returning r.id, r.module
  ), removed as (
    delete from public.analysis_results as a
     using retried
     where a.session_id = p_session and a.status = 'failed'
       and a.module = retried.module  -- both tables name modules alike
  )
  select coalesce(array_agg(id), '{}') into v_runs from retried;

  if cardinality(v_runs) = 0 then
    return;
  end if;

  update public.sessions
     set status = 'processing', progress = 5, progress_label = 'Waiting to start',
         report_completed_at = null, overall_score = null
   where id = p_session;

  return query select unnest(v_runs);
end;
$$;

-- As in 20261212000000; the local worker now takes only runs queued for it.
create or replace function public.claim_next_run(p_runner text, p_modules text[])
returns setof public.analysis_module_runs
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_run public.analysis_module_runs;
begin
  if p_runner not in ('local', 'modal') then
    raise exception 'invalid_runner' using errcode = '22023';
  end if;

  select r.* into v_run
  from public.analysis_module_runs as r
  join public.sessions as s on s.id = r.session_id
  where r.status = 'queued'
    and r.module = any (p_modules)
    and s.media_status in ('audio_ready', 'ready')
    and (p_runner <> 'local' or r.environment = 'local')
  order by r.created_at, r.id
  limit 1
  for update of r skip locked;

  if not found then
    return;
  end if;
  return next public.start_run(v_run, p_runner);
end;
$$;

revoke execute on function public.watchdog_runs(text, integer, integer) from public, anon, authenticated;
revoke execute on function public.redispatch_queued_runs(text, integer, integer) from public, anon, authenticated;
revoke execute on function public.retry_session_runs(uuid, uuid, text) from public, anon, authenticated;
revoke execute on function public.claim_next_run(text, text[]) from public, anon, authenticated;

grant execute on function public.watchdog_runs(text, integer, integer) to service_role;
grant execute on function public.redispatch_queued_runs(text, integer, integer) to service_role;
grant execute on function public.retry_session_runs(uuid, uuid, text) to service_role;
grant execute on function public.claim_next_run(text, text[]) to service_role;

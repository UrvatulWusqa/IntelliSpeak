-- Module 4, Phase 7: Retry from the report (spec 5.1 POST /recordings/{id}/retry, 8.3).
--
-- retry_session_runs puts a finished session's failed runs back in the queue,
-- only while its audio is still stored (media_status audio_ready or ready) and
-- the session ended as failed or partial. Each failed run starts again with
-- no attempts; its failed result row is removed so the report shows the new
-- run's outcome; the session goes back to "Waiting to start" with no overall
-- score. Returns the ids of the re-queued runs (none: nothing to retry), which
-- the backend hands to the runner. Server only, like the other job functions.

create or replace function public.retry_session_runs(p_session uuid, p_user uuid)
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
           updated_at = now()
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

revoke execute on function public.retry_session_runs(uuid, uuid) from public, anon, authenticated;
grant execute on function public.retry_session_runs(uuid, uuid) to service_role;

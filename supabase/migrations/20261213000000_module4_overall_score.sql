-- Module 4, Phase 6: the session's overall score.
--
-- finish_session_if_complete now also sets sessions.overall_score when the
-- session finishes: Module 8's 'overall' result when there is one, otherwise
-- the speech score (spec 11.2: "The overall score shows only the speech score
-- until Module 8"). The Dashboard already reads overall_score for finished
-- sessions. A failed session has no score. Everything else is unchanged.

create or replace function public.finish_session_if_complete(p_session uuid)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_session public.sessions;
  v_open    integer;
  v_done    integer;
  v_total   integer;
  v_status  text;
begin
  select s.* into v_session from public.sessions as s where s.id = p_session for update;
  if not found then
    return null;
  end if;

  select count(*) filter (where r.status in ('queued', 'running')),
         count(*) filter (where r.status = 'done'),
         count(*) filter (where r.status <> 'skipped')
    into v_open, v_done, v_total
  from public.analysis_module_runs as r
  where r.session_id = p_session;

  if v_open > 0 or v_total = 0 or v_session.status not in ('pending', 'processing') then
    return v_session.status;
  end if;

  v_status := case
    when v_done = v_total then 'report_ready'
    when v_done > 0 then 'partial_results'
    else 'failed'
  end;

  update public.sessions
     set status = v_status,
         progress = 100,
         progress_label = case v_status
           when 'report_ready' then 'Report ready'
           when 'partial_results' then 'Partial results'
           else 'Analysis failed'
         end,
         report_completed_at = case when v_status = 'failed' then null else now() end,
         -- Until Module 8 writes an 'overall' result, the overall score is
         -- the speech score (Module 4 spec 11.2).
         overall_score = case when v_status = 'failed' then null else coalesce(
           (select a.score from public.analysis_results as a
             where a.session_id = p_session and a.module = 'overall' and a.status = 'completed'),
           (select a.score from public.analysis_results as a
             where a.session_id = p_session and a.module = 'speech' and a.status = 'completed'))
         end
   where id = p_session;

  insert into public.notifications (user_id, kind, title, body, link)
  values (
    v_session.user_id,
    case when v_status = 'failed' then 'analysis_failed' else 'report_ready' end,
    case v_status
      when 'report_ready' then 'Your report is ready'
      when 'partial_results' then 'Your report is ready, with partial results'
      else 'We couldn''t analyse your recording'
    end,
    case
      when v_status = 'failed'
        then '"' || v_session.title || '" could not be analysed. You can try again while the recording is stored.'
      else '"' || v_session.title || '" has been analysed.'
    end,
    '/reports/' || p_session::text
  );

  return v_status;
end;
$$;

revoke execute on function public.finish_session_if_complete(uuid) from public, anon, authenticated;
grant execute on function public.finish_session_if_complete(uuid) to service_role;

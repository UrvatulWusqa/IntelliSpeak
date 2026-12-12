-- Module 4, Phase 1: recordings and the analysis job system (spec section 4).
--
-- Extends Module 1's tables instead of duplicating them (checked against the
-- live schema on 7 December 2026):
--
--   * sessions.session_type = 'upload' is the spec's "source".
--   * sessions.status is the spec's "analysis_status":
--       pending (created, uploads not confirmed) -> processing (queued or
--       running) -> report_ready | partial_results | failed.
--   * sessions.duration_seconds becomes numeric(7,2) (the spec's duration_s).
--   * sessions.recording_consent already exists; its time and text are added.
--   * analysis_results keeps its columns: the speech result contract (spec 6.13)
--     goes in metrics, the reason for "unavailable" in error_message, and the
--     statuses map ok -> completed, unavailable -> failed (the Dashboard reads
--     status = 'completed'). Only scoring_version is new.
--
-- New: analysis_module_runs (one row per session per analysis module, so the
-- job system is built once for Modules 4 to 7), transcripts, and the job
-- functions. Module names follow analysis_results: speech, body_language,
-- facial, content.
--
-- Every job function is security definer and callable by the service role
-- only; the runners (local worker, Modal) call them with the service key.

-- ---------------------------------------------------------------------------
-- sessions: recording media, consent and retention (spec 4.1)
-- ---------------------------------------------------------------------------

alter table public.sessions
  alter column duration_seconds type numeric(7,2);

alter table public.sessions
  add column recording_consent_at   timestamptz,
  add column recording_consent_text text
    check (recording_consent_text is null or char_length(recording_consent_text) <= 1000),
  add column audio_key              text,
  add column video_key              text,
  add column audio_bytes            bigint check (audio_bytes is null or audio_bytes >= 0),
  add column video_bytes            bigint check (video_bytes is null or video_bytes >= 0),
  add column media_status           text
    check (media_status is null or media_status in ('pending', 'audio_ready', 'ready', 'deleted')),
  add column retention_expires_at   timestamptz;

alter table public.sessions
  add constraint sessions_upload_duration_check
    check (session_type <> 'upload' or duration_seconds is null or duration_seconds <= 600),
  -- R2 keys live under {user_id}/{session_id}/, so a key can't point at another user's files.
  add constraint sessions_audio_key_check
    check (audio_key is null or starts_with(audio_key, user_id::text || '/' || id::text || '/')),
  add constraint sessions_video_key_check
    check (video_key is null or starts_with(video_key, user_id::text || '/' || id::text || '/'));

comment on column public.sessions.media_status is
  'Upload sessions: pending, audio_ready, ready or deleted (after retention). Server only.';
comment on column public.sessions.retention_expires_at is
  'When the recording is deleted from R2 (upload time + RECORDING_RETENTION_DAYS). Server only.';

-- The retention task (spec 6.14) looks for expired recordings still stored.
create index sessions_retention_idx on public.sessions (retention_expires_at)
  where retention_expires_at is not null and media_status is distinct from 'deleted';

-- Sessions are created by the backend only (POST /api/recordings, spec 4.5).
-- Module 1 let the browser insert them; nothing uses that.
drop policy if exists "sessions_insert_own" on public.sessions;
revoke insert on public.sessions from authenticated, anon;

-- ---------------------------------------------------------------------------
-- analysis_results: scoring version (spec 4.4)
-- ---------------------------------------------------------------------------

alter table public.analysis_results
  add column scoring_version text;

comment on column public.analysis_results.metrics is
  'The module''s result. Speech: the speech-result-1 contract (Module 4 spec 6.13).';
comment on column public.analysis_results.status is
  'processing, completed (spec "ok") or failed (spec "unavailable", reason in error_message).';

-- ---------------------------------------------------------------------------
-- analysis_module_runs (spec 4.2)
-- ---------------------------------------------------------------------------

create table public.analysis_module_runs (
  id            uuid primary key default gen_random_uuid(),
  session_id    uuid not null references public.sessions (id) on delete cascade,
  user_id       uuid not null references public.profiles (id) on delete cascade,
  module        text not null check (module in ('speech', 'body_language', 'facial', 'content')),
  status        text not null default 'queued'
                  check (status in ('queued', 'running', 'done', 'failed', 'skipped')),
  attempts      smallint not null default 0 check (attempts between 0 and 10),
  runner        text check (runner is null or runner in ('local', 'modal')),
  claimed_at    timestamptz,
  heartbeat_at  timestamptz,
  started_at    timestamptz,
  finished_at   timestamptz,
  error_code    text check (error_code is null or error_code in (
                  'no_speech', 'audio_too_quiet', 'transcription_failed', 'model_unavailable',
                  'timeout', 'internal_error')),
  metrics_ms    jsonb not null default '{}'::jsonb check (jsonb_typeof(metrics_ms) = 'object'),
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  unique (session_id, module)
);

comment on table public.analysis_module_runs is
  'One run per session per analysis module; claimed by a runner (local or modal). Server only.';

create index analysis_module_runs_queue_idx on public.analysis_module_runs (status, created_at);
create index analysis_module_runs_user_idx on public.analysis_module_runs (user_id, created_at desc);
-- The monthly Modal cap counts runs claimed by Modal this month (spec 6.1).
create index analysis_module_runs_claimed_idx on public.analysis_module_runs (runner, claimed_at)
  where claimed_at is not null;

create trigger analysis_module_runs_set_updated_at
  before update on public.analysis_module_runs
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- transcripts (spec 4.3)
-- ---------------------------------------------------------------------------

create table public.transcripts (
  session_id     uuid primary key references public.sessions (id) on delete cascade,
  user_id        uuid not null references public.profiles (id) on delete cascade,
  model          text not null,        -- e.g. crisperwhisper-medium
  model_version  text,                 -- e.g. 2.1.0
  language       text not null default 'en',
  duration_s     numeric(7,2) check (duration_s is null or duration_s >= 0),
  text           text not null default '',
  words          jsonb not null default '[]'::jsonb check (jsonb_typeof(words) = 'array'),
  segments       jsonb not null default '[]'::jsonb check (jsonb_typeof(segments) = 'array'),
  -- Bracketed sounds other than fillers ([laughter], [cough]): kept, but not words (spec 6.4).
  events         jsonb not null default '[]'::jsonb check (jsonb_typeof(events) = 'array'),
  created_at     timestamptz not null default now()
);

comment on column public.transcripts.words is
  '[{w, s, e, p, kind}]: word, start and end seconds, confidence, kind = word, filler, repeat or cutoff.';
comment on column public.transcripts.events is
  '[{w, s, e}]: bracketed non-filler sounds such as [laughter], with start and end seconds.';

-- ---------------------------------------------------------------------------
-- Access (spec 4.5): the owner reads; only the service role writes.
-- ---------------------------------------------------------------------------

alter table public.analysis_module_runs enable row level security;
alter table public.transcripts          enable row level security;

revoke all on public.analysis_module_runs, public.transcripts from anon, authenticated;

create policy "analysis_module_runs_select_own" on public.analysis_module_runs
  for select to authenticated using ((select auth.uid()) = user_id);
grant select on public.analysis_module_runs to authenticated;

create policy "transcripts_select_own" on public.transcripts
  for select to authenticated using ((select auth.uid()) = user_id);
grant select on public.transcripts to authenticated;

-- ---------------------------------------------------------------------------
-- Job functions (spec 4.6 and 7). A run is tried at most twice (MAX_ATTEMPTS).
-- ---------------------------------------------------------------------------

-- Ends a session once none of its runs is queued or running: every run that
-- wasn't skipped done -> report_ready; some done -> partial_results; none ->
-- failed. Sets report_completed_at and sends the notification only when the
-- session moves out of pending or processing, so calling it again changes nothing.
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
         report_completed_at = case when v_status = 'failed' then null else now() end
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

-- Marks a queued run as running for p_runner and returns it.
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

  return v_run;
end;
$$;

-- Local worker: the oldest queued run of the given modules whose audio has
-- arrived. skip locked lets several workers poll without taking the same run.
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
  order by r.created_at, r.id
  limit 1
  for update of r skip locked;

  if not found then
    return;
  end if;
  return next public.start_run(v_run, p_runner);
end;
$$;

-- Modal: the backend spawns a function for one run, which claims that run.
-- Returns nothing if it is no longer queued (claimed already, or cancelled).
create or replace function public.claim_run(p_id uuid, p_runner text)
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
  where r.id = p_id
    and r.status = 'queued'
    and s.media_status in ('audio_ready', 'ready')
  for update of r;

  if not found then
    return;
  end if;
  return next public.start_run(v_run, p_runner);
end;
$$;

-- Every 15 s while running. False tells the runner to stop: the run was
-- re-queued or failed by the watchdog, or the session was deleted.
create or replace function public.heartbeat_run(p_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.analysis_module_runs
     set heartbeat_at = now()
   where id = p_id and status = 'running';
  return found;
end;
$$;

-- Progress for the Dashboard and the report (spec 6.1). Written only while the
-- run is running, and only to that run's own session (spec 9).
create or replace function public.set_run_progress(p_id uuid, p_progress integer, p_label text)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.sessions as s
     set progress = greatest(0, least(100, p_progress)),
         progress_label = left(p_label, 120)
    from public.analysis_module_runs as r
   where r.id = p_id
     and r.status = 'running'
     and s.id = r.session_id
     and s.user_id = r.user_id;
  return found;
end;
$$;

-- Ends a run. A retryable failure with an attempt left goes back to the queue
-- (FR4.2.3); otherwise the run is done or failed and the session is finished
-- if nothing else is pending. Errors a retry can't fix (no_speech,
-- audio_too_quiet) are sent with p_retryable = false. A run that is no longer
-- running (re-queued or failed by the watchdog) is left as it is. Returns the
-- run's status afterwards.
create or replace function public.end_run(
  p_id        uuid,
  p_status    text,
  p_error     text default null,
  p_metrics   jsonb default '{}'::jsonb,
  p_retryable boolean default true
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_run    public.analysis_module_runs;
  v_status text;
  v_error  text;
begin
  if p_status not in ('done', 'failed') then
    raise exception 'invalid_status' using errcode = '22023';
  end if;

  select r.* into v_run from public.analysis_module_runs as r where r.id = p_id for update;
  if not found then
    raise exception 'not_found' using errcode = 'P0002';
  end if;
  if v_run.status <> 'running' then
    return v_run.status;
  end if;

  v_error := case
    when p_status = 'done' then null
    when p_error in ('no_speech', 'audio_too_quiet', 'transcription_failed', 'model_unavailable', 'timeout')
      then p_error
    else 'internal_error'
  end;
  v_status := case
    when p_status = 'failed' and p_retryable and v_run.attempts < 2 then 'queued'
    else p_status
  end;

  update public.analysis_module_runs
     set status = v_status,
         error_code = v_error,
         finished_at = case when v_status = 'queued' then null else now() end,
         metrics_ms = case when jsonb_typeof(p_metrics) = 'object' then p_metrics else '{}'::jsonb end
   where id = p_id;

  if v_status = 'queued' then
    update public.sessions
       set progress = 5, progress_label = 'Waiting to start'
     where id = v_run.session_id;
  else
    perform public.finish_session_if_complete(v_run.session_id);
  end if;

  return v_status;
end;
$$;

revoke execute on function public.finish_session_if_complete(uuid) from public, anon, authenticated;
revoke execute on function public.start_run(public.analysis_module_runs, text) from public, anon, authenticated;
revoke execute on function public.claim_next_run(text, text[]) from public, anon, authenticated;
revoke execute on function public.claim_run(uuid, text) from public, anon, authenticated;
revoke execute on function public.heartbeat_run(uuid) from public, anon, authenticated;
revoke execute on function public.set_run_progress(uuid, integer, text) from public, anon, authenticated;
revoke execute on function public.end_run(uuid, text, text, jsonb, boolean) from public, anon, authenticated;

grant execute on function public.finish_session_if_complete(uuid) to service_role;
grant execute on function public.claim_next_run(text, text[]) to service_role;
grant execute on function public.claim_run(uuid, text) to service_role;
grant execute on function public.heartbeat_run(uuid) to service_role;
grant execute on function public.set_run_progress(uuid, integer, text) to service_role;
grant execute on function public.end_run(uuid, text, text, jsonb, boolean) to service_role;

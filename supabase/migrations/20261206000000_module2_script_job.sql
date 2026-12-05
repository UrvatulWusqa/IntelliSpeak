-- Module 2, Phase 4: the script job (spec 6.3).
--
--   * presentations.job_usage_id: the ai_usage row the running job reserved, so
--     a job lost on a server restart can be refunded.
--   * start_script_job: lock the presentation and reserve 1 generation in one
--     transaction; a quota refusal leaves the status untouched.
--   * save_script: snapshot every slide (slide_revisions, reason generation),
--     write the scripts and mark the presentation ready, all at once.
--   * fail_script_job: generating -> failed with the error code and message.
--   * sweep_stuck_jobs: jobs still generating after N minutes become failed
--     ('interrupted') and their generation is refunded.
--
-- All four are for the backend's service role only.

alter table public.presentations
  add column job_usage_id bigint references public.ai_usage (id) on delete set null;

comment on column public.presentations.job_usage_id is
  'The ai_usage row of the running script job. Server only.';

-- The browser reads presentations with select *; job_usage_id is harmless to
-- read, and the existing column grants already keep it out of updates.

-- Returns the reserved ai_usage id. Raises not_found, job_in_progress,
-- invalid_state, or user_quota / project_quota from reserve_ai_quota (which
-- rolls the status change back with everything else).
create or replace function public.start_script_job(
  p_presentation  uuid,
  p_user          uuid,
  p_kind          text,
  p_user_limit    integer,
  p_project_limit integer,
  p_window_start  timestamptz
)
returns bigint
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_status text;
  v_usage  bigint;
begin
  select p.status into v_status
  from public.presentations as p
  where p.id = p_presentation and p.user_id = p_user
  for update;

  if not found then
    raise exception 'not_found' using errcode = 'P0002';
  end if;
  if v_status = 'generating' then
    raise exception 'job_in_progress' using errcode = 'P0001';
  end if;
  if v_status not in ('outline', 'failed', 'needs_script') then
    raise exception 'invalid_state' using errcode = 'P0001';
  end if;

  v_usage := public.reserve_ai_quota(p_user, p_kind, 'generation', p_user_limit, p_project_limit, p_window_start);

  update public.presentations
     set status = 'generating', job_progress = 5, job_label = 'Planning timing per slide',
         job_error = null, job_started_at = now(), job_usage_id = v_usage
   where id = p_presentation;

  return v_usage;
end;
$$;

-- p_slides: [{id, bullets, script, talking_points, layout, layout_data}], one per
-- slide of the presentation. Raises invalid_state unless the presentation is
-- still generating (a swept job can't overwrite), and slides_changed if the
-- slide set no longer matches.
create or replace function public.save_script(p_presentation uuid, p_user uuid, p_slides jsonb)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform 1
  from public.presentations as p
  where p.id = p_presentation and p.user_id = p_user and p.status = 'generating'
  for update;
  if not found then
    raise exception 'invalid_state' using errcode = 'P0001';
  end if;

  if jsonb_typeof(p_slides) is distinct from 'array'
     or (select count(*) from public.presentation_slides as s where s.presentation_id = p_presentation)
        <> jsonb_array_length(p_slides)
     or exists (
          select 1
          from jsonb_array_elements(p_slides) as e (item)
          where not exists (
            select 1 from public.presentation_slides as s
            where s.id = (e.item ->> 'id')::uuid and s.presentation_id = p_presentation
          )
        ) then
    raise exception 'slides_changed' using errcode = 'P0001';
  end if;

  insert into public.slide_revisions (slide_id, user_id, snapshot, reason)
  select s.id, s.user_id,
         jsonb_build_object(
           'title', s.title, 'bullets', to_jsonb(s.bullets), 'script', s.script,
           'talking_points', to_jsonb(s.talking_points), 'layout', s.layout, 'layout_data', s.layout_data
         ),
         'generation'
  from public.presentation_slides as s
  where s.presentation_id = p_presentation;

  update public.presentation_slides as s
     set bullets        = array(select jsonb_array_elements_text(e.item -> 'bullets')),
         script         = e.item ->> 'script',
         talking_points = array(select jsonb_array_elements_text(e.item -> 'talking_points')),
         points_stale   = false,
         layout         = e.item ->> 'layout',
         layout_data    = e.item -> 'layout_data'
    from jsonb_array_elements(p_slides) as e (item)
   where s.id = (e.item ->> 'id')::uuid
     and s.presentation_id = p_presentation;

  -- Version history keeps the newest 20 per slide (spec 6.5).
  delete from public.slide_revisions as r
  using (
    select v.id, row_number() over (partition by v.slide_id order by v.created_at desc, v.id) as rn
    from public.slide_revisions as v
    join public.presentation_slides as s on s.id = v.slide_id
    where s.presentation_id = p_presentation
  ) as old
  where r.id = old.id and old.rn > 20;

  update public.presentations
     set status = 'ready', job_progress = 100, job_label = null, job_error = null, job_usage_id = null
   where id = p_presentation;
end;
$$;

-- Returns false when the job was no longer generating (for example, swept).
create or replace function public.fail_script_job(p_presentation uuid, p_user uuid, p_error text, p_label text)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.presentations
     set status = 'failed', job_error = p_error, job_label = p_label, job_usage_id = null
   where id = p_presentation and user_id = p_user and status = 'generating';
  return found;
end;
$$;

-- Fails jobs that have been generating for longer than p_minutes and refunds
-- their reservation. Returns the swept presentations, for notifications.
create or replace function public.sweep_stuck_jobs(p_minutes integer, p_label text)
returns table (id uuid, user_id uuid, title text)
language plpgsql
security definer
set search_path = ''
as $$
begin
  return query
  with stuck as (
    select p.id, p.job_usage_id
    from public.presentations as p
    where p.status = 'generating'
      and p.job_started_at < now() - make_interval(mins => p_minutes)
    for update skip locked     -- a job saving right now is left alone
  ), swept as (
    update public.presentations as p
       set status = 'failed', job_error = 'interrupted', job_label = p_label, job_usage_id = null
      from stuck
     where p.id = stuck.id
    returning p.id, p.user_id, p.title, stuck.job_usage_id as usage_id
  ), refunded as (
    update public.ai_usage as u
       set counted = false, status = 'error'
      from swept
     where u.id = swept.usage_id and u.status = 'reserved'
  )
  select swept.id, swept.user_id, swept.title from swept;
end;
$$;

revoke execute on function public.start_script_job(uuid, uuid, text, integer, integer, timestamptz) from public, anon, authenticated;
revoke execute on function public.save_script(uuid, uuid, jsonb) from public, anon, authenticated;
revoke execute on function public.fail_script_job(uuid, uuid, text, text) from public, anon, authenticated;
revoke execute on function public.sweep_stuck_jobs(integer, text) from public, anon, authenticated;
grant execute on function public.start_script_job(uuid, uuid, text, integer, integer, timestamptz) to service_role;
grant execute on function public.save_script(uuid, uuid, jsonb) to service_role;
grant execute on function public.fail_script_job(uuid, uuid, text, text) to service_role;
grant execute on function public.sweep_stuck_jobs(integer, text) to service_role;

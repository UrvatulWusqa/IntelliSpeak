-- Module 2, Phase 7: PPTX import (spec 6.7, FR2.5).
--
--   * commit_import: turns an analyzed upload into a presentation in one
--     transaction: the presentation, one slide per extracted slide, the
--     script mode's status, and for "Write it with AI" the generation
--     reservation and the job lock. A quota refusal leaves nothing behind.
--   * save_slide_images: stores the rendered slide images' paths and marks
--     rendering done, unless the deck was deleted or the render superseded.
--   * Imported decks keep the original's slides: the browser can no longer add
--     or delete slides on them, so slide images and the exported file's notes
--     stay matched by position.
--
-- Both functions are for the backend's service role only.

-- p_slides: [{position, title, bullets, notes}], from the extracted text.
-- p_mode: ai, notes or none. Returns the reserved ai_usage id for ai, else null.
-- Raises not_found (missing or someone else's), invalid_state (already
-- committed, rejected or abandoned), or user_quota / project_quota.
create or replace function public.commit_import(
  p_import        uuid,
  p_user          uuid,
  p_presentation  uuid,
  p_title         text,
  p_mode          text,
  p_duration      integer,
  p_original_path text,
  p_render_status text,
  p_slides        jsonb,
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
  v_status    text;
  v_usage     bigint;
  v_has_notes boolean;
begin
  select i.status into v_status
  from public.presentation_imports as i
  where i.id = p_import and i.user_id = p_user
  for update;

  if not found then
    raise exception 'not_found' using errcode = 'P0002';
  end if;
  if v_status <> 'analyzed' or p_mode not in ('ai', 'notes', 'none')
     or jsonb_typeof(p_slides) is distinct from 'array' or jsonb_array_length(p_slides) = 0 then
    raise exception 'invalid_state' using errcode = 'P0001';
  end if;

  if p_mode = 'ai' then
    v_usage := public.reserve_ai_quota(
      p_user, 'import_script', 'generation', p_user_limit, p_project_limit, p_window_start
    );
  end if;

  v_has_notes := exists (
    select 1 from jsonb_array_elements(p_slides) as e (item)
    where coalesce(btrim(e.item ->> 'notes'), '') <> ''
  );

  insert into public.presentations (
    id, user_id, title, source, duration_min, status, original_path, render_status,
    job_progress, job_label, job_started_at, job_usage_id
  )
  values (
    p_presentation, p_user, p_title, 'import', p_duration,
    case
      when p_mode = 'ai' then 'generating'
      when p_mode = 'notes' and v_has_notes then 'ready'
      else 'needs_script'
    end,
    p_original_path, p_render_status,
    case when p_mode = 'ai' then 5 else 0 end,
    case when p_mode = 'ai' then 'Planning timing per slide' end,
    case when p_mode = 'ai' then now() end,
    v_usage
  );

  insert into public.presentation_slides (presentation_id, user_id, position, title, bullets, speaker_notes, script)
  select p_presentation, p_user, (e.item ->> 'position')::smallint,
         coalesce(e.item ->> 'title', ''),
         coalesce(array(select jsonb_array_elements_text(e.item -> 'bullets')), '{}'),
         nullif(e.item ->> 'notes', ''),
         case when p_mode = 'notes' then coalesce(e.item ->> 'notes', '') else '' end
  from jsonb_array_elements(p_slides) as e (item);

  update public.presentation_imports
     set status = 'committed', presentation_id = p_presentation
   where id = p_import;

  return v_usage;
end;
$$;

-- p_images: [{position, path}] for the slides that got an image (hidden
-- slides get none). Returns false, changing nothing, unless the deck is the
-- user's and still rendering.
create or replace function public.save_slide_images(p_presentation uuid, p_user uuid, p_images jsonb)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform 1
  from public.presentations as p
  where p.id = p_presentation and p.user_id = p_user and p.render_status = 'rendering'
  for update;
  if not found then
    return false;
  end if;

  update public.presentation_slides as s
     set image_path = (
       select e.item ->> 'path'
       from jsonb_array_elements(p_images) as e (item)
       where (e.item ->> 'position')::integer = s.position
       limit 1
     )
   where s.presentation_id = p_presentation;

  update public.presentations set render_status = 'done' where id = p_presentation;
  return true;
end;
$$;

revoke execute on function public.commit_import(uuid, uuid, uuid, text, text, integer, text, text, jsonb, integer, integer, timestamptz)
  from public, anon, authenticated;
revoke execute on function public.save_slide_images(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.commit_import(uuid, uuid, uuid, text, text, integer, text, text, jsonb, integer, integer, timestamptz)
  to service_role;
grant execute on function public.save_slide_images(uuid, uuid, jsonb) to service_role;

-- Imported decks keep the original's slides (see the header).
drop policy "presentation_slides_insert_own" on public.presentation_slides;
create policy "presentation_slides_insert_own" on public.presentation_slides
  for insert to authenticated
  with check (
    (select auth.uid()) = user_id
    and exists (
      select 1 from public.presentations as p
      where p.id = presentation_id and p.user_id = (select auth.uid()) and p.source = 'ai'
    )
  );

drop policy "presentation_slides_delete_own" on public.presentation_slides;
create policy "presentation_slides_delete_own" on public.presentation_slides
  for delete to authenticated
  using (
    (select auth.uid()) = user_id
    and exists (
      select 1 from public.presentations as p
      where p.id = presentation_id and p.source = 'ai'
    )
  );

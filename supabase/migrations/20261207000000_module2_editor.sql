-- Module 2, Phase 5: the editor (spec 6.5, 6.13, FR2.3.6, FR2.9.3).
--
--   * slide_revisions keeps the newest 20 per slide, whoever writes them.
--   * change_slide_layout: the browser switches a slide's layout; the slide is
--     snapshotted first (reason layout_change), in the same transaction. The
--     browser can't write slide_revisions itself, so this is the one way in.
--   * restore_slide_revision: the backend restores a revision, saving the
--     current state as a new revision first, so a restore can be undone.

-- Newest 20 per slide (spec 6.5). Ties on created_at (one transaction) are
-- broken by id, so the cut is stable.
create or replace function public.trim_slide_revisions()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  delete from public.slide_revisions as r
  where r.slide_id = new.slide_id
    and r.id not in (
      select v.id from public.slide_revisions as v
      where v.slide_id = new.slide_id
      order by v.created_at desc, v.id desc
      limit 20
    );
  return null;
end;
$$;

revoke execute on function public.trim_slide_revisions() from public, anon, authenticated;

create trigger slide_revisions_keep_20
  after insert on public.slide_revisions
  for each row execute function public.trim_slide_revisions();

-- The current content of a slide, as stored in a revision.
create or replace function public.slide_snapshot(p_slide public.presentation_slides)
returns jsonb
language sql
immutable
set search_path = ''
as $$
  select jsonb_build_object(
    'title', p_slide.title, 'bullets', to_jsonb(p_slide.bullets), 'script', p_slide.script,
    'talking_points', to_jsonb(p_slide.talking_points), 'layout', p_slide.layout, 'layout_data', p_slide.layout_data
  );
$$;

-- Called by the browser (RPC) for its own slides. Only AI decks have layouts
-- (FR2.9.6), and not while the script job is writing. Returns the revision id.
create or replace function public.change_slide_layout(p_slide uuid, p_layout text, p_layout_data jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_slide    public.presentation_slides;
  v_revision uuid;
begin
  select s.* into v_slide
  from public.presentation_slides as s
  join public.presentations as p on p.id = s.presentation_id
  where s.id = p_slide
    and s.user_id = (select auth.uid())
    and p.source = 'ai'
    and p.status <> 'generating'
  for update of s;

  if not found then
    raise exception 'invalid_state' using errcode = 'P0001',
      hint = 'Not your slide, an imported slide, or the script is being written.';
  end if;

  insert into public.slide_revisions (slide_id, user_id, snapshot, reason)
  values (v_slide.id, v_slide.user_id, public.slide_snapshot(v_slide), 'layout_change')
  returning id into v_revision;

  update public.presentation_slides
     set layout = p_layout, layout_data = coalesce(p_layout_data, '{}'::jsonb)
   where id = v_slide.id;

  return v_revision;
end;
$$;

revoke execute on function public.change_slide_layout(uuid, text, jsonb) from public, anon;
grant execute on function public.change_slide_layout(uuid, text, jsonb) to authenticated;

-- Backend only (POST /slides/{id}/revisions/{revision_id}/restore). Raises
-- not_found unless the slide is the user's and the revision is that slide's,
-- and invalid_state while the script job is writing. Returns the new revision
-- (the state before the restore).
create or replace function public.restore_slide_revision(p_slide uuid, p_revision uuid, p_user uuid)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_slide    public.presentation_slides;
  v_status   text;
  v_snapshot jsonb;
  v_revision uuid;
begin
  select s.* into v_slide
  from public.presentation_slides as s
  where s.id = p_slide and s.user_id = p_user
  for update;

  if not found then
    raise exception 'not_found' using errcode = 'P0002';
  end if;

  select p.status into v_status from public.presentations as p where p.id = v_slide.presentation_id;
  if v_status = 'generating' then
    raise exception 'invalid_state' using errcode = 'P0001';
  end if;

  select r.snapshot into v_snapshot
  from public.slide_revisions as r
  where r.id = p_revision and r.slide_id = p_slide;
  if v_snapshot is null then
    raise exception 'not_found' using errcode = 'P0002';
  end if;

  insert into public.slide_revisions (slide_id, user_id, snapshot, reason)
  values (v_slide.id, v_slide.user_id, public.slide_snapshot(v_slide), 'restore')
  returning id into v_revision;

  update public.presentation_slides
     set title          = coalesce(v_snapshot ->> 'title', ''),
         bullets        = coalesce(array(select jsonb_array_elements_text(v_snapshot -> 'bullets')), '{}'),
         script         = coalesce(v_snapshot ->> 'script', ''),
         talking_points = coalesce(array(select jsonb_array_elements_text(v_snapshot -> 'talking_points')), '{}'),
         layout         = v_snapshot ->> 'layout',
         layout_data    = case when jsonb_typeof(v_snapshot -> 'layout_data') = 'object'
                               then v_snapshot -> 'layout_data' end,
         points_stale   = false
   where id = v_slide.id;

  return v_revision;
end;
$$;

revoke execute on function public.restore_slide_revision(uuid, uuid, uuid) from public, anon, authenticated;
grant execute on function public.restore_slide_revision(uuid, uuid, uuid) to service_role;

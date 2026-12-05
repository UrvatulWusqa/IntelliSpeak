-- Module 2, Phase 3: save an outline in one transaction (spec 6.2).
--
--   * create_ai_presentation: a new AI presentation (status outline) and its
--     outline slides.
--   * replace_outline: "Try a different outline". Swaps every slide, only while
--     the presentation is in status outline or failed.
--
-- Both are reachable only by the backend's service role. The backend checks the
-- brief and the outline first; the table constraints check them again.

-- Inserts outline slides: one per item of p_slides, [{title, points}], in order.
-- Internal helper: no API role may call it.
create or replace function public.insert_outline_slides(p_presentation uuid, p_user uuid, p_slides jsonb)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if jsonb_typeof(p_slides) is distinct from 'array' or jsonb_array_length(p_slides) not between 3 and 25 then
    raise exception 'invalid_outline' using errcode = '22023', hint = 'An outline has 3 to 25 slides.';
  end if;

  insert into public.presentation_slides (presentation_id, user_id, position, title, bullets)
  select p_presentation,
         p_user,
         s.ord,
         s.item ->> 'title',
         case when coalesce(s.item ->> 'points', '') = '' then '{}'::text[] else array[s.item ->> 'points'] end
  from jsonb_array_elements(p_slides) with ordinality as s (item, ord);
end;
$$;

-- p_brief: {topic, audience, notes, duration_min, goal, tone, theme}. The title
-- starts as the topic. Returns the new presentation's id.
create or replace function public.create_ai_presentation(p_user uuid, p_brief jsonb, p_slides jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_id uuid;
begin
  insert into public.presentations (
    user_id, title, topic, audience, notes, duration_min, goal, tone, theme, source, status
  )
  values (
    p_user,
    p_brief ->> 'topic',
    p_brief ->> 'topic',
    p_brief ->> 'audience',
    nullif(p_brief ->> 'notes', ''),
    (p_brief ->> 'duration_min')::smallint,
    p_brief ->> 'goal',
    p_brief ->> 'tone',
    coalesce(p_brief ->> 'theme', 'indigo'),
    'ai',
    'outline'
  )
  returning id into v_id;

  perform public.insert_outline_slides(v_id, p_user, p_slides);
  return v_id;
end;
$$;

-- Replaces every slide of the user's presentation. Raises 'invalid_state' when
-- the presentation isn't the user's or isn't in status outline or failed, so a
-- running script job can never lose its slides. A failed presentation goes back
-- to outline.
create or replace function public.replace_outline(p_presentation uuid, p_user uuid, p_slides jsonb)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  -- Locks the row: a script job starting at the same moment waits for us.
  update public.presentations
     set status = 'outline', job_progress = 0, job_label = null, job_error = null, job_started_at = null
   where id = p_presentation and user_id = p_user and status in ('outline', 'failed');

  if not found then
    raise exception 'invalid_state' using errcode = 'P0001',
      hint = 'Only an outline or a failed presentation can get a new outline.';
  end if;

  delete from public.presentation_slides where presentation_id = p_presentation;
  perform public.insert_outline_slides(p_presentation, p_user, p_slides);
end;
$$;

revoke execute on function public.insert_outline_slides(uuid, uuid, jsonb) from public, anon, authenticated, service_role;
revoke execute on function public.create_ai_presentation(uuid, jsonb, jsonb) from public, anon, authenticated;
revoke execute on function public.replace_outline(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.create_ai_presentation(uuid, jsonb, jsonb) to service_role;
grant execute on function public.replace_outline(uuid, uuid, jsonb) to service_role;

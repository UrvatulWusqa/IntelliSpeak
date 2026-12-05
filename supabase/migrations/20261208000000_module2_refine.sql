-- Module 2, Phase 6: AI chat refinement and points refresh (spec 6.4, 6.6).
--
--   * save_refine_exchange: saves the user's message and the AI reply together.
--     When the reply proposes a change, older pending proposals on the slide
--     are closed (discarded), so only the newest one can be applied (agreed in
--     Phase 6).
--   * apply_refine_proposal: checks the "before" text is still there, then
--     saves a revision, replaces the text and marks the message applied, in
--     one transaction. A stale proposal is marked stale and reported, not
--     raised, so the mark is kept.
--   * save_points: stores refreshed teleprompter points, saving a revision first
--     (agreed in Phase 6), so hand-edited points can be restored.
--
-- All three are for the backend (service role) only.

-- Where `p_needle` occurs in `p_text`, if it occurs exactly once (overlaps
-- count as more than once); otherwise null. Mirrors refine.unique_span() in
-- the backend.
create or replace function public.unique_position(p_text text, p_needle text)
returns integer
language sql
immutable
set search_path = ''
as $$
  select case
    when p_needle is null or p_needle = '' or strpos(p_text, p_needle) = 0 then null
    when strpos(p_text, p_needle)
         = char_length(p_text) - strpos(reverse(p_text), reverse(p_needle)) - char_length(p_needle) + 2
      then strpos(p_text, p_needle)
    else null
  end;
$$;

-- p_user_msg:      {content, selection?}
-- p_assistant_msg: {content, proposal?}
-- p_sent_at: when the user's message arrived; the reply is stamped now, so the
-- chat order is stable. Returns both rows as a JSON array, user first.
create or replace function public.save_refine_exchange(
  p_slide uuid, p_user uuid, p_user_msg jsonb, p_assistant_msg jsonb, p_sent_at timestamptz
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_proposal  jsonb := nullif(p_assistant_msg -> 'proposal', 'null'::jsonb);
  v_user_row  public.refine_messages;
  v_reply_row public.refine_messages;
begin
  perform 1 from public.presentation_slides as s where s.id = p_slide and s.user_id = p_user for update;
  if not found then
    raise exception 'not_found' using errcode = 'P0002';
  end if;

  if v_proposal is not null then
    update public.refine_messages
       set proposal_state = 'discarded'
     where slide_id = p_slide and proposal_state = 'pending';
  end if;

  insert into public.refine_messages (slide_id, user_id, role, content, selection, created_at)
  values (p_slide, p_user, 'user', p_user_msg ->> 'content',
          nullif(p_user_msg -> 'selection', 'null'::jsonb), p_sent_at)
  returning * into v_user_row;

  insert into public.refine_messages (slide_id, user_id, role, content, proposal, proposal_state, created_at)
  values (p_slide, p_user, 'assistant', p_assistant_msg ->> 'content', v_proposal,
          case when v_proposal is null then null else 'pending' end,
          greatest(clock_timestamp(), p_sent_at + interval '1 millisecond'))
  returning * into v_reply_row;

  return jsonb_build_array(to_jsonb(v_user_row), to_jsonb(v_reply_row));
end;
$$;

-- Returns {result, slide_id?, revision_id?}: result is applied, stale, not_found or
-- invalid_state (already applied, discarded or stale; or the script job is
-- writing).
create or replace function public.apply_refine_proposal(p_message uuid, p_user uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_msg      public.refine_messages;
  v_slide    public.presentation_slides;
  v_status   text;
  v_field    text;
  v_before   text;
  v_after    text;
  v_pos      integer;
  v_revision uuid;
begin
  select m.* into v_msg
  from public.refine_messages as m
  where m.id = p_message and m.user_id = p_user and m.role = 'assistant'
  for update;
  if not found or v_msg.proposal is null then
    return jsonb_build_object('result', 'not_found');
  end if;
  if v_msg.proposal_state <> 'pending' then
    return jsonb_build_object('result', 'invalid_state');
  end if;

  select s.* into v_slide from public.presentation_slides as s where s.id = v_msg.slide_id for update;
  select p.status into v_status from public.presentations as p where p.id = v_slide.presentation_id;
  if v_status = 'generating' then
    return jsonb_build_object('result', 'invalid_state');
  end if;

  v_field  := v_msg.proposal ->> 'field';
  v_before := v_msg.proposal ->> 'before';
  v_after  := v_msg.proposal ->> 'after';

  if (v_field = 'title' and v_slide.title is distinct from v_before)
     or (v_field = 'bullets' and array_to_string(v_slide.bullets, E'\n') is distinct from v_before)
     or (v_field = 'script' and public.unique_position(v_slide.script, v_before) is null)
     or v_field not in ('title', 'bullets', 'script') then
    update public.refine_messages set proposal_state = 'stale' where id = v_msg.id;
    return jsonb_build_object('result', 'stale');
  end if;

  insert into public.slide_revisions (slide_id, user_id, snapshot, reason)
  values (v_slide.id, v_slide.user_id, public.slide_snapshot(v_slide), 'ai_apply')
  returning id into v_revision;

  if v_field = 'title' then
    update public.presentation_slides set title = v_after where id = v_slide.id;
  elsif v_field = 'bullets' then
    update public.presentation_slides
       set bullets = coalesce(array(
             select btrim(line) from unnest(string_to_array(v_after, E'\n')) with ordinality as t (line, n)
             where btrim(line) <> '' order by n), '{}')
     where id = v_slide.id;
  else
    v_pos := public.unique_position(v_slide.script, v_before);
    update public.presentation_slides
       set script = overlay(v_slide.script placing v_after from v_pos for char_length(v_before)),
           points_stale = cardinality(v_slide.talking_points) > 0
     where id = v_slide.id;
  end if;

  update public.refine_messages set proposal_state = 'applied' where id = v_msg.id;
  return jsonb_build_object('result', 'applied', 'slide_id', v_slide.id, 'revision_id', v_revision);
end;
$$;

-- Saves refreshed points made from p_script. If the script changed while the
-- AI was writing, the points are saved but stay marked out of date. Raises
-- not_found, or invalid_state while the script job is writing. Returns the
-- revision id.
create or replace function public.save_points(p_slide uuid, p_user uuid, p_points text[], p_script text)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_slide    public.presentation_slides;
  v_status   text;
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

  insert into public.slide_revisions (slide_id, user_id, snapshot, reason)
  values (v_slide.id, v_slide.user_id, public.slide_snapshot(v_slide), 'ai_apply')
  returning id into v_revision;

  update public.presentation_slides
     set talking_points = p_points,
         points_stale   = v_slide.script is distinct from p_script
   where id = v_slide.id;

  return v_revision;
end;
$$;

revoke execute on function public.save_refine_exchange(uuid, uuid, jsonb, jsonb, timestamptz) from public, anon, authenticated;
revoke execute on function public.apply_refine_proposal(uuid, uuid) from public, anon, authenticated;
revoke execute on function public.save_points(uuid, uuid, text[], text) from public, anon, authenticated;
grant execute on function public.save_refine_exchange(uuid, uuid, jsonb, jsonb, timestamptz) to service_role;
grant execute on function public.apply_refine_proposal(uuid, uuid) to service_role;
grant execute on function public.save_points(uuid, uuid, text[], text) to service_role;

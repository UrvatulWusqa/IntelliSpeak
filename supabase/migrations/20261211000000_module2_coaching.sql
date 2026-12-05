-- Module 2, Phase 8: coaching (spec 6.9, FR2.6).
--
--   * save_focus_areas: replaces the user's ranked focus areas (up to 3) and,
--     for any of them with no exercises yet, assigns the first 3 active
--     catalogue exercises for the user's skill level. One transaction, so the
--     ranks and the assignments never disagree. Exercises of areas that drop
--     out of the top 3 are kept (hidden by the API), ticks included.
--   * assign_more_exercises: "Get 3 more" (FR2.6.5). Only for a current focus
--     area whose assigned exercises are all done; assigns the next 3 unassigned
--     ones in catalogue order.
--
-- Both take a per-user advisory lock, so two tabs (or a double click) can't
-- assign the same set twice. Service role only: the backend computes the areas.

create or replace function public.save_focus_areas(
  p_user   uuid,
  p_areas  text[],
  p_source text,
  p_hash   text,
  p_level  text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_area text;
  v_rank smallint := 0;
begin
  if coalesce(cardinality(p_areas), 0) > 3 or p_source not in ('profile', 'analysis')
     or p_level not in ('beginner', 'intermediate', 'advanced') then
    raise exception 'invalid_state' using errcode = 'P0001';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('coaching:' || p_user::text, 0));

  delete from public.user_focus_areas where user_id = p_user;
  foreach v_area in array coalesce(p_areas, array[]::text[]) loop
    v_rank := v_rank + 1;
    insert into public.user_focus_areas (user_id, area, rank, source, input_hash, updated_at)
    values (p_user, v_area, v_rank, p_source, p_hash, now());

    if not exists (
      select 1 from public.user_exercises as e where e.user_id = p_user and e.focus_area = v_area
    ) then
      insert into public.user_exercises (user_id, exercise_id, focus_area)
      select p_user, c.id, c.focus_area
      from public.exercise_catalog as c
      where c.focus_area = v_area and c.active and p_level = any (c.skill_levels)
      order by c.sort_order
      limit 3;
    end if;
  end loop;
end;
$$;

-- Returns how many were assigned. Raises not_found (not a current focus area),
-- invalid_state (some assigned exercises aren't done yet) or no_more_exercises.
create or replace function public.assign_more_exercises(
  p_user  uuid,
  p_area  text,
  p_level text,
  p_count integer default 3
)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_added integer;
begin
  perform pg_advisory_xact_lock(hashtextextended('coaching:' || p_user::text, 0));

  if not exists (select 1 from public.user_focus_areas as f where f.user_id = p_user and f.area = p_area) then
    raise exception 'not_found' using errcode = 'P0002';
  end if;
  if exists (
    select 1 from public.user_exercises as e
    where e.user_id = p_user and e.focus_area = p_area and e.completed_at is null
  ) then
    raise exception 'invalid_state' using errcode = 'P0001';
  end if;

  insert into public.user_exercises (user_id, exercise_id, focus_area)
  select p_user, c.id, c.focus_area
  from public.exercise_catalog as c
  where c.focus_area = p_area and c.active and p_level = any (c.skill_levels)
    and not exists (select 1 from public.user_exercises as e where e.user_id = p_user and e.exercise_id = c.id)
  order by c.sort_order
  limit greatest(1, least(p_count, 6));
  get diagnostics v_added = row_count;

  if v_added = 0 then
    raise exception 'no_more_exercises' using errcode = 'P0001';
  end if;
  return v_added;
end;
$$;

revoke execute on function public.save_focus_areas(uuid, text[], text, text, text) from public, anon, authenticated;
revoke execute on function public.assign_more_exercises(uuid, text, text, integer) from public, anon, authenticated;
grant execute on function public.save_focus_areas(uuid, text[], text, text, text) to service_role;
grant execute on function public.assign_more_exercises(uuid, text, text, integer) to service_role;

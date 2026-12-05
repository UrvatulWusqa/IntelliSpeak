-- Module 2: content generation, editor, import/export and coaching
-- (docs/module-2/MODULE2_SPEC.md, section 4)
--
--   * Presentations and slides, with slide design (theme, layout, layout_data)
--     and imported-deck columns (original_path, render_status, image_path).
--   * Slide revisions, saved AI chat, PPTX imports.
--   * ai_usage and the daily-limit functions (reserve_ai_quota, refund_ai_quota,
--     get_ai_usage), reachable only by the backend's service role.
--   * Coaching: exercise catalogue (seeded at the end), assigned exercises,
--     focus areas.
--   * sessions.presentation_id for Module 3.
--   * Storage buckets presentation-uploads and slide-images.
--   * Realtime on presentations (script job progress).
--
-- Access is tighter than spec 4.2 (agreed with the team): the browser cannot
-- create presentations (the backend does), can change only their title and
-- theme, and cannot write slide image_path or word_count.

-- ---------------------------------------------------------------------------
-- 1. Notifications: allow the content job's notifications
-- ---------------------------------------------------------------------------

alter table public.notifications drop constraint if exists notifications_kind_check;
alter table public.notifications add constraint notifications_kind_check
  check (kind in ('info', 'report_ready', 'analysis_failed', 'security', 'cooldown',
                  'content_ready', 'content_failed'));

-- ---------------------------------------------------------------------------
-- 2. Check helpers
-- ---------------------------------------------------------------------------

-- True when an array has at most p_max_items items, none null or longer than
-- p_max_len characters. Used by check constraints, so the browser's role must
-- keep EXECUTE on it (Postgres default).
create or replace function public.text_items_ok(p_items text[], p_max_items integer, p_max_len integer)
returns boolean
language sql
immutable
set search_path = ''
as $$
  select p_items is null or (
    coalesce(array_ndims(p_items), 1) = 1
    and cardinality(p_items) <= p_max_items
    and not exists (
      select 1 from unnest(p_items) as t (item)
      where item is null or char_length(item) > p_max_len
    )
  );
$$;

-- Checks a slide's layout_data against the limits in spec 6.13. Every field is
-- optional (the backend fills defaults and cuts text to fit), but fields that
-- don't belong to the layout, wrong types and over-long text are rejected.
-- Layouts with no fields of their own (section, points, imported slides with
-- no layout) accept only null or {}.
create or replace function public.slide_layout_data_ok(p_layout text, p_data jsonb)
returns boolean
language plpgsql
immutable
set search_path = ''
as $$
declare
  v_allowed text[];
  v_side text;
  v_col jsonb;
begin
  if p_data is null or p_data = '{}'::jsonb then
    return true;
  end if;
  if jsonb_typeof(p_data) <> 'object' then
    return false;
  end if;

  v_allowed := case p_layout
    when 'title'      then array['subtitle']
    when 'two_column' then array['left', 'right']
    when 'statement'  then array['quote', 'label']
    when 'closing'    then array['cta', 'sign_off']
    else array[]::text[]
  end;

  if exists (select 1 from jsonb_object_keys(p_data) as k (key) where not (k.key = any (v_allowed))) then
    return false;
  end if;

  -- Text fields: a string (or null) within its limit.
  if exists (
    select 1
    from (values ('subtitle', 80), ('quote', 120), ('label', 40), ('cta', 60), ('sign_off', 40)) as f (key, max_len)
    where p_data ? f.key
      and (jsonb_typeof(p_data -> f.key) not in ('string', 'null')
           or char_length(p_data ->> f.key) > f.max_len)
  ) then
    return false;
  end if;

  -- two_column cards: {heading up to 30, items: up to 3 of up to 70}. Headings
  -- may be empty and items may be missing right after a layout switch.
  foreach v_side in array array['left', 'right'] loop
    v_col := p_data -> v_side;
    continue when v_col is null or jsonb_typeof(v_col) = 'null';
    if jsonb_typeof(v_col) <> 'object' then
      return false;
    end if;
    if exists (select 1 from jsonb_object_keys(v_col) as k (key) where k.key not in ('heading', 'items')) then
      return false;
    end if;
    if v_col ? 'heading'
       and (jsonb_typeof(v_col -> 'heading') <> 'string' or char_length(v_col ->> 'heading') > 30) then
      return false;
    end if;
    if v_col ? 'items' then
      if jsonb_typeof(v_col -> 'items') <> 'array' or jsonb_array_length(v_col -> 'items') > 3 then
        return false;
      end if;
      if exists (
        select 1 from jsonb_array_elements(v_col -> 'items') as e (item)
        where jsonb_typeof(e.item) <> 'string' or char_length(e.item #>> '{}') > 70
      ) then
        return false;
      end if;
    end if;
  end loop;

  return true;
end;
$$;

-- ---------------------------------------------------------------------------
-- 3. presentations
-- ---------------------------------------------------------------------------

create table public.presentations (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references public.profiles (id) on delete cascade,
  title           text not null check (char_length(title) between 1 and 200),
  -- The brief. Null for imports.
  topic           text check (topic is null or char_length(topic) between 5 and 200),
  audience        text check (audience is null or char_length(audience) <= 100),
  notes           text check (notes is null or char_length(notes) <= 1000),
  duration_min    smallint check (duration_min is null or duration_min between 2 and 30),
  goal            text check (goal is null or goal in ('inform', 'persuade', 'teach', 'pitch')),
  tone            text check (tone is null or tone in ('conversational', 'formal', 'inspiring')),
  source          text not null check (source in ('ai', 'import')),
  theme           text not null default 'indigo'
                    check (theme in ('indigo', 'ocean', 'sunrise', 'graphite')),
  -- Job state (server only).
  status          text not null default 'outline'
                    check (status in ('outline', 'generating', 'ready', 'needs_script', 'failed')),
  job_progress    smallint not null default 0 check (job_progress between 0 and 100),
  job_label       text,
  job_error       text,
  job_started_at  timestamptz,
  -- Imported decks (server only).
  original_path   text,
  render_status   text check (render_status is null
                              or render_status in ('pending', 'rendering', 'done', 'failed', 'unavailable')),
  -- Kept up to date by slides_after_change().
  slide_count     integer not null default 0 check (slide_count >= 0),
  est_seconds     integer not null default 0 check (est_seconds >= 0),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),

  -- Lets child tables check, with a foreign key, that they share the owner.
  constraint presentations_id_user_key unique (id, user_id),
  -- An AI deck always has a complete brief.
  constraint presentations_ai_brief_check check (
    source = 'import'
    or (topic is not null and audience is not null and duration_min is not null
        and goal is not null and tone is not null)
  ),
  constraint presentations_original_path_check check (
    original_path is null or starts_with(original_path, user_id::text || '/')
  )
);

comment on table public.presentations is
  'One row per deck (Module 2). Created by the backend; the owner can rename it, change its theme and delete it.';
comment on column public.presentations.status is 'outline, generating, ready, needs_script or failed. Server only (spec 6.12).';
comment on column public.presentations.original_path is
  'Imports only: {user_id}/{presentation_id}/original.pptx in presentation-uploads. Server only.';
comment on column public.presentations.est_seconds is
  'Speaking time at 140 words per minute, from the slides'' word counts. Kept up to date by trigger.';

create index presentations_user_updated_idx on public.presentations (user_id, updated_at desc);

create trigger presentations_set_updated_at
  before update on public.presentations
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- 4. presentation_slides
-- ---------------------------------------------------------------------------

create table public.presentation_slides (
  id               uuid primary key default gen_random_uuid(),
  presentation_id  uuid not null,
  user_id          uuid not null,     -- copy of the owner, so RLS needs no join
  -- 1-based. AI decks have 3 to 25 slides, imports up to 60.
  position         smallint not null check (position between 1 and 60),
  title            text not null default '' check (char_length(title) <= 150),
  -- The outline's key points until the script is written; a plain summary after.
  bullets          text[] not null default '{}' check (public.text_items_ok(bullets, 5, 160)),
  script           text not null default '' check (char_length(script) <= 4000),
  talking_points   text[] not null default '{}' check (
                     cardinality(talking_points) = 0
                     or (cardinality(talking_points) between 3 and 5
                         and public.text_items_ok(talking_points, 5, 60))
                   ),
  points_stale     boolean not null default false,
  speaker_notes    text check (speaker_notes is null or char_length(speaker_notes) <= 4000),
  -- Slide design (spec 6.13). Null layout for imported slides.
  layout           text check (layout is null
                               or layout in ('title', 'section', 'points', 'two_column', 'statement', 'closing')),
  layout_data      jsonb,
  -- Imports only: {user_id}/{presentation_id}/{position}.png in slide-images. Server only.
  image_path       text,
  word_count       integer not null default 0,   -- set by trigger from script
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),

  -- The slide's owner is always the presentation's owner.
  constraint presentation_slides_presentation_fkey foreign key (presentation_id, user_id)
    references public.presentations (id, user_id) on delete cascade,
  -- Deferrable, so a reorder that swaps positions is checked once at the end
  -- of the statement rather than row by row.
  constraint presentation_slides_position_key unique (presentation_id, position)
    deferrable initially immediate,
  constraint presentation_slides_id_user_key unique (id, user_id),
  constraint presentation_slides_layout_data_check check (public.slide_layout_data_ok(layout, layout_data)),
  constraint presentation_slides_image_path_check check (
    image_path is null or starts_with(image_path, user_id::text || '/')
  )
);

comment on table public.presentation_slides is 'One row per slide. The owner edits content directly (autosave).';

create index presentation_slides_user_idx on public.presentation_slides (user_id);

create trigger presentation_slides_set_updated_at
  before update on public.presentation_slides
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- 5. Revisions, chat, imports, AI usage
-- ---------------------------------------------------------------------------

create table public.slide_revisions (
  id          uuid primary key default gen_random_uuid(),
  slide_id    uuid not null,
  user_id     uuid not null,
  -- {title, bullets, script, talking_points, layout, layout_data} before the change.
  snapshot    jsonb not null check (jsonb_typeof(snapshot) = 'object'),
  reason      text not null check (reason in ('generation', 'ai_apply', 'restore', 'layout_change')),
  created_at  timestamptz not null default now(),
  constraint slide_revisions_slide_fkey foreign key (slide_id, user_id)
    references public.presentation_slides (id, user_id) on delete cascade
);

comment on table public.slide_revisions is
  'Version history. Written by the backend, which keeps the newest 20 per slide.';

create index slide_revisions_slide_created_idx on public.slide_revisions (slide_id, created_at desc);

create table public.refine_messages (
  id              uuid primary key default gen_random_uuid(),
  slide_id        uuid not null,
  user_id         uuid not null,
  role            text not null check (role in ('user', 'assistant')),
  content         text not null check (char_length(content) between 1 and 2000),
  selection       jsonb,    -- user messages: {start, end, text} of the selected script text
  proposal        jsonb,    -- assistant messages: {field, before, after}
  proposal_state  text check (proposal_state is null
                              or proposal_state in ('pending', 'applied', 'discarded', 'stale')),
  created_at      timestamptz not null default now(),
  constraint refine_messages_slide_fkey foreign key (slide_id, user_id)
    references public.presentation_slides (id, user_id) on delete cascade,
  constraint refine_messages_selection_check check (selection is null or role = 'user'),
  constraint refine_messages_proposal_check check (proposal is null or role = 'assistant'),
  constraint refine_messages_proposal_pair_check check ((proposal is null) = (proposal_state is null))
);

comment on table public.refine_messages is 'Saved AI chat per slide. Written by the backend; the owner can clear it.';

create index refine_messages_slide_created_idx on public.refine_messages (slide_id, created_at);

create table public.presentation_imports (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references public.profiles (id) on delete cascade,
  storage_path     text not null,
  original_name    text not null check (char_length(original_name) between 1 and 255),
  size_bytes       integer check (size_bytes is null or size_bytes >= 0),
  status           text not null default 'analyzed'
                     check (status in ('analyzed', 'rejected', 'committed', 'abandoned')),
  error_code       text,
  extracted        jsonb,   -- [{position, title, body, notes}]
  slide_count      smallint check (slide_count is null or slide_count >= 0),
  notes_count      smallint check (notes_count is null or notes_count >= 0),
  presentation_id  uuid references public.presentations (id) on delete set null,
  created_at       timestamptz not null default now(),
  constraint presentation_imports_storage_path_check check (
    starts_with(storage_path, user_id::text || '/')
    and storage_path !~ '(^|/)\.\.(/|$)'
  )
);

comment on table public.presentation_imports is
  'One row per uploaded .pptx. Uncommitted rows older than 24 hours are cleaned up by the backend.';

create index presentation_imports_user_created_idx on public.presentation_imports (user_id, created_at desc);
create index presentation_imports_cleanup_idx on public.presentation_imports (created_at)
  where status in ('analyzed', 'rejected');

create table public.ai_usage (
  id               bigint generated always as identity primary key,
  user_id          uuid not null references public.profiles (id) on delete cascade,
  kind             text not null check (kind in ('outline', 'script', 'import_script', 'refine', 'points')),
  bucket           text not null check (bucket in ('generation', 'refine')),
  counted          boolean not null default true,     -- false once refunded
  status           text not null default 'reserved'
                     check (status in ('reserved', 'ok', 'error', 'blocked', 'busy')),
  model            text,
  input_tokens     integer check (input_tokens is null or input_tokens >= 0),
  output_tokens    integer check (output_tokens is null or output_tokens >= 0),
  latency_ms       integer check (latency_ms is null or latency_ms >= 0),
  -- Requests actually sent to Gemini, retries included. Summed for the project
  -- limit, refunded or not. A reservation counts as 1 until it is settled.
  gemini_requests  smallint not null default 1 check (gemini_requests between 0 and 10),
  created_at       timestamptz not null default now(),
  constraint ai_usage_kind_bucket_check check (
    (kind in ('outline', 'script', 'import_script')) = (bucket = 'generation')
  )
);

comment on table public.ai_usage is
  'Every Gemini call, for the daily limits (spec 6.10) and debugging. Backend (service role) only.';

create index ai_usage_user_bucket_created_idx on public.ai_usage (user_id, bucket, created_at);
create index ai_usage_created_idx on public.ai_usage (created_at);

-- ---------------------------------------------------------------------------
-- 6. Coaching
-- ---------------------------------------------------------------------------

create table public.exercise_catalog (
  id            text primary key check (id ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
  focus_area    text not null check (focus_area in (
                  'steady_pace', 'filler_words', 'pausing', 'vocal_variety', 'confident_openings',
                  'eye_contact', 'gestures', 'posture', 'content_structure', 'audience_engagement')),
  category      text not null check (category in ('voice', 'body', 'content', 'engagement')),
  title         text not null check (char_length(title) between 1 and 80),
  instructions  text not null check (char_length(instructions) between 1 and 300),
  skill_levels  text[] not null check (
                  cardinality(skill_levels) >= 1
                  and skill_levels <@ array['beginner', 'intermediate', 'advanced']::text[]),
  sort_order    integer not null,
  active        boolean not null default true,
  constraint exercise_catalog_area_order_key unique (focus_area, sort_order)
);

comment on table public.exercise_catalog is
  'Fixed, team-reviewed exercises (spec 6.9). Seeded by migrations; no AI involved.';

create table public.user_exercises (
  user_id       uuid not null references public.profiles (id) on delete cascade,
  exercise_id   text not null references public.exercise_catalog (id) on delete cascade,
  focus_area    text not null,
  assigned_at   timestamptz not null default now(),
  completed_at  timestamptz,    -- null = not done
  primary key (user_id, exercise_id)
);

create table public.user_focus_areas (
  user_id     uuid not null references public.profiles (id) on delete cascade,
  area        text not null check (area in (
                'steady_pace', 'filler_words', 'pausing', 'vocal_variety', 'confident_openings',
                'eye_contact', 'gestures', 'posture', 'content_structure', 'audience_engagement')),
  rank        smallint not null check (rank between 1 and 3),
  source      text not null check (source in ('profile', 'analysis')),
  -- Hash of the inputs this ranking came from (spec 6.9), so GET /coaching
  -- recomputes only when they change.
  input_hash  text,
  updated_at  timestamptz not null default now(),
  primary key (user_id, area),
  constraint user_focus_areas_rank_key unique (user_id, rank) deferrable initially immediate
);

-- ---------------------------------------------------------------------------
-- 7. sessions: link a practice session to a presentation (Module 3)
-- ---------------------------------------------------------------------------

alter table public.sessions
  add column if not exists presentation_id uuid references public.presentations (id) on delete set null;

create index if not exists sessions_presentation_idx on public.sessions (presentation_id)
  where presentation_id is not null;

-- ---------------------------------------------------------------------------
-- 8. Slide triggers: word count and presentation totals
-- ---------------------------------------------------------------------------

-- Words are runs of non-whitespace, the same rule as timing.py and timing.js.
create or replace function public.slide_before_write()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.word_count := regexp_count(coalesce(new.script, ''), '\S+');
  return new;
end;
$$;

create trigger presentation_slides_before_write
  before insert or update on public.presentation_slides
  for each row execute function public.slide_before_write();

-- Recomputes slide_count, est_seconds and updated_at on the affected
-- presentations, once per statement. est_seconds = round half up of
-- words / 140 x 60, the same integer rule as timing.py (SPEAKING_WPM does not
-- change stored estimates). Security definer because the browser's role has no
-- grant on these columns.
create or replace function public.slides_after_change()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ids uuid[];
begin
  if tg_op = 'INSERT' then
    select array_agg(distinct presentation_id) into v_ids from new_rows;
  elsif tg_op = 'UPDATE' then
    select array_agg(distinct presentation_id) into v_ids
    from (select presentation_id from new_rows union select presentation_id from old_rows) as changed;
  else
    select array_agg(distinct presentation_id) into v_ids from old_rows;
  end if;

  update public.presentations as p
     set slide_count = totals.slides,
         est_seconds = (totals.words * 120 + 140) / 280,
         updated_at  = now()
    from (
      select p2.id,
             count(s.id)::integer as slides,
             coalesce(sum(s.word_count), 0)::bigint as words
      from public.presentations as p2
      left join public.presentation_slides as s on s.presentation_id = p2.id
      where p2.id = any (v_ids)
      group by p2.id
    ) as totals
   where p.id = totals.id;

  return null;
end;
$$;

-- Transition tables allow one event per trigger, hence three triggers.
create trigger presentation_slides_after_insert
  after insert on public.presentation_slides
  referencing new table as new_rows
  for each statement execute function public.slides_after_change();

create trigger presentation_slides_after_update
  after update on public.presentation_slides
  referencing old table as old_rows new table as new_rows
  for each statement execute function public.slides_after_change();

create trigger presentation_slides_after_delete
  after delete on public.presentation_slides
  referencing old table as old_rows
  for each statement execute function public.slides_after_change();

revoke execute on function public.slide_before_write() from public, anon, authenticated;
revoke execute on function public.slides_after_change() from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- 9. Functions
-- ---------------------------------------------------------------------------

-- Reserves one AI call for a user (spec 6.10). Returns the new ai_usage id, or
-- raises 'user_quota' or 'project_quota'. The caller works out the window start
-- (midnight America/Los_Angeles) and the limits from config.
--
-- One project-wide transaction lock serialises every reservation. That covers
-- the per-user case too (two tabs taking a user's last slot) and also stops two
-- different users from both taking the project's last slot. Reservations are a
-- couple of indexed counts, so the lock is held for milliseconds.
create or replace function public.reserve_ai_quota(
  p_user uuid,
  p_kind text,
  p_bucket text,
  p_user_limit integer,
  p_project_limit integer,
  p_window_start timestamptz
)
returns bigint
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_used integer;
  v_project bigint;
  v_id bigint;
begin
  perform pg_advisory_xact_lock(hashtext('intellispeak.reserve_ai_quota'));

  -- Each statement below takes a fresh snapshot, so it sees rows committed by
  -- whoever held the lock before us.
  select count(*) into v_used
  from public.ai_usage
  where user_id = p_user and bucket = p_bucket and counted and created_at >= p_window_start;

  if v_used >= p_user_limit then
    raise exception 'user_quota' using errcode = 'P0001', hint = 'The user''s daily limit for this bucket is used up.';
  end if;

  -- Every Gemini request counts against the project, refunded or not.
  select coalesce(sum(gemini_requests), 0) into v_project
  from public.ai_usage
  where created_at >= p_window_start;

  if v_project >= p_project_limit then
    raise exception 'project_quota' using errcode = 'P0001', hint = 'The project''s daily request limit is used up.';
  end if;

  insert into public.ai_usage (user_id, kind, bucket)
  values (p_user, p_kind, p_bucket)
  returning id into v_id;

  return v_id;
end;
$$;

-- Gives a failed call's slot back to the user. The backend normally settles a
-- call (tokens, status, counted) with one update; this is for SQL-side
-- clean-up, such as stuck jobs.
create or replace function public.refund_ai_quota(p_id bigint, p_status text)
returns void
language sql
security definer
set search_path = ''
as $$
  update public.ai_usage set counted = false, status = p_status where id = p_id;
$$;

-- Counted calls per bucket since the window start, for GET /api/content/usage.
create or replace function public.get_ai_usage(p_user uuid, p_window_start timestamptz)
returns table (bucket text, used integer)
language sql
stable
security definer
set search_path = ''
as $$
  select u.bucket, count(*)::integer
  from public.ai_usage as u
  where u.user_id = p_user and u.counted and u.created_at >= p_window_start
  group by u.bucket;
$$;

revoke execute on function public.reserve_ai_quota(uuid, text, text, integer, integer, timestamptz)
  from public, anon, authenticated;
revoke execute on function public.refund_ai_quota(bigint, text) from public, anon, authenticated;
revoke execute on function public.get_ai_usage(uuid, timestamptz) from public, anon, authenticated;
grant execute on function public.reserve_ai_quota(uuid, text, text, integer, integer, timestamptz) to service_role;
grant execute on function public.refund_ai_quota(bigint, text) to service_role;
grant execute on function public.get_ai_usage(uuid, timestamptz) to service_role;

-- Sets every slide's position in one statement (spec 6.5). p_ordered must list
-- exactly the deck's current slides. Security invoker: RLS applies, so another
-- user's deck looks empty and gives 'not_found'.
create or replace function public.reorder_slides(p_presentation uuid, p_ordered uuid[])
returns void
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_current uuid[];
begin
  select array_agg(s.id order by s.id) into v_current
  from public.presentation_slides as s
  where s.presentation_id = p_presentation;

  if v_current is null then
    raise exception 'not_found' using errcode = 'P0002';
  end if;

  if p_ordered is null
     or cardinality(p_ordered) <> cardinality(v_current)
     or (select array_agg(x order by x) from unnest(p_ordered) as t (x)) is distinct from v_current then
    raise exception 'invalid_order' using errcode = '22023',
      hint = 'p_ordered must contain each slide of the presentation exactly once.';
  end if;

  update public.presentation_slides as s
     set position = o.ord
    from unnest(p_ordered) with ordinality as o (id, ord)
   where s.id = o.id
     and s.presentation_id = p_presentation
     and s.position <> o.ord;
end;
$$;

revoke execute on function public.reorder_slides(uuid, uuid[]) from public, anon;
grant execute on function public.reorder_slides(uuid, uuid[]) to authenticated, service_role;

-- ---------------------------------------------------------------------------
-- 10. Row-Level Security and column grants
-- ---------------------------------------------------------------------------
-- Every table: RLS on, anon gets nothing, authenticated gets only what the
-- browser needs. The backend uses the service role, which bypasses RLS.

alter table public.presentations        enable row level security;
alter table public.presentation_slides  enable row level security;
alter table public.slide_revisions      enable row level security;
alter table public.refine_messages      enable row level security;
alter table public.presentation_imports enable row level security;
alter table public.ai_usage             enable row level security;
alter table public.exercise_catalog     enable row level security;
alter table public.user_exercises       enable row level security;
alter table public.user_focus_areas     enable row level security;

revoke all on public.presentations, public.presentation_slides, public.slide_revisions,
              public.refine_messages, public.presentation_imports, public.ai_usage,
              public.exercise_catalog, public.user_exercises, public.user_focus_areas
  from anon, authenticated;
revoke all on public.ai_usage from public;
revoke all on sequence public.ai_usage_id_seq from public, anon, authenticated;

-- presentations: list, rename, change theme, delete. Created by the backend.
create policy "presentations_select_own" on public.presentations
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "presentations_update_own" on public.presentations
  for update to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

create policy "presentations_delete_own" on public.presentations
  for delete to authenticated using ((select auth.uid()) = user_id);

grant select, delete on public.presentations to authenticated;
grant update (title, theme) on public.presentations to authenticated;

-- presentation_slides: full editing of content on own decks. image_path,
-- speaker_notes and word_count are server or trigger owned.
create policy "presentation_slides_select_own" on public.presentation_slides
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "presentation_slides_insert_own" on public.presentation_slides
  for insert to authenticated
  with check (
    (select auth.uid()) = user_id
    and exists (
      select 1 from public.presentations as p
      where p.id = presentation_id and p.user_id = (select auth.uid())
    )
  );

create policy "presentation_slides_update_own" on public.presentation_slides
  for update to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

create policy "presentation_slides_delete_own" on public.presentation_slides
  for delete to authenticated using ((select auth.uid()) = user_id);

grant select, delete on public.presentation_slides to authenticated;
grant insert (presentation_id, user_id, position, title, bullets, script, talking_points,
              points_stale, layout, layout_data)
  on public.presentation_slides to authenticated;
grant update (position, title, bullets, script, talking_points, points_stale, layout, layout_data)
  on public.presentation_slides to authenticated;

-- slide_revisions: read own. Written by the backend.
create policy "slide_revisions_select_own" on public.slide_revisions
  for select to authenticated using ((select auth.uid()) = user_id);
grant select on public.slide_revisions to authenticated;

-- refine_messages: read own, delete own (Clear chat). Written by the backend.
create policy "refine_messages_select_own" on public.refine_messages
  for select to authenticated using ((select auth.uid()) = user_id);
create policy "refine_messages_delete_own" on public.refine_messages
  for delete to authenticated using ((select auth.uid()) = user_id);
grant select, delete on public.refine_messages to authenticated;

-- presentation_imports: read own. Written by the backend.
create policy "presentation_imports_select_own" on public.presentation_imports
  for select to authenticated using ((select auth.uid()) = user_id);
grant select on public.presentation_imports to authenticated;

-- ai_usage: no policies and no grants; backend only.

-- exercise_catalog: signed-in users read active exercises.
create policy "exercise_catalog_select_active" on public.exercise_catalog
  for select to authenticated using (active);
grant select on public.exercise_catalog to authenticated;

-- user_exercises: read own, tick and untick own. Assigned by the backend.
create policy "user_exercises_select_own" on public.user_exercises
  for select to authenticated using ((select auth.uid()) = user_id);
create policy "user_exercises_update_own" on public.user_exercises
  for update to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);
grant select on public.user_exercises to authenticated;
grant update (completed_at) on public.user_exercises to authenticated;

-- user_focus_areas: read own. Written by the backend.
create policy "user_focus_areas_select_own" on public.user_focus_areas
  for select to authenticated using ((select auth.uid()) = user_id);
grant select on public.user_focus_areas to authenticated;

-- ---------------------------------------------------------------------------
-- 11. Storage
-- ---------------------------------------------------------------------------

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  ('presentation-uploads', 'presentation-uploads', false, 26214400,     -- 25 MB
   array['application/vnd.openxmlformats-officedocument.presentationml.presentation',
         'application/vnd.ms-powerpoint']),
  ('slide-images', 'slide-images', false, 5242880,                      -- 5 MB
   array['image/png'])
on conflict (id) do update
  set public = excluded.public,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

-- presentation-uploads: the browser uploads to {user_id}/... and may delete its
-- own files there. Reads happen only through the backend.
create policy "presentation_uploads_insert_own" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'presentation-uploads'
              and (storage.foldername(name))[1] = (select auth.uid())::text);

create policy "presentation_uploads_delete_own" on storage.objects
  for delete to authenticated
  using (bucket_id = 'presentation-uploads'
         and (storage.foldername(name))[1] = (select auth.uid())::text);

-- slide-images: the owner reads (through signed URLs); only the backend writes.
create policy "slide_images_select_own" on storage.objects
  for select to authenticated
  using (bucket_id = 'slide-images'
         and (storage.foldername(name))[1] = (select auth.uid())::text);

-- ---------------------------------------------------------------------------
-- 12. Realtime: script job progress. RLS applies, so users get only their rows.
-- ---------------------------------------------------------------------------

do $$
begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime') then
    alter publication supabase_realtime add table public.presentations;
  end if;
end;
$$;

-- ---------------------------------------------------------------------------
-- 13. Exercise catalogue (spec 6.9)
-- ---------------------------------------------------------------------------
-- 6 exercises per focus area. Levels: sort_order 1-2 beginner and
-- intermediate, 3-4 every level, 5-6 intermediate and advanced, so every level
-- has at least 4 per area. The M2-6 mockup's 9 exercises are sort_order 1-3 of
-- their areas, word for word.
-- Eye-contact exercises target the webcam lens (Module 6 measures camera-facing
-- time) and movement exercises keep the user inside the camera frame (Module 5
-- flags unnecessary position changes). Exercises that could be assigned
-- together across areas are kept distinct.
-- TO REVIEW: every text below must be checked by the team before release.

insert into public.exercise_catalog (id, focus_area, category, title, instructions, skill_levels, sort_order)
values
  -- Keeping a steady pace
  ('pace-ladder', 'steady_pace', 'voice', 'Pace ladder',
   'Read one paragraph slowly, then at normal speed, then quickly. Settle on the pace that felt most natural.',
   array['beginner', 'intermediate'], 1),
  ('mark-your-pauses', 'steady_pace', 'voice', 'Mark your pauses',
   'Add a slash in your script after each key point, then read it aloud and stop at every slash.',
   array['beginner', 'intermediate'], 2),
  ('one-minute-word-count', 'steady_pace', 'voice', 'One-minute word count',
   'Record yourself talking about your topic for a minute and count the words. Aim for 130 to 150.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('metronome-read', 'steady_pace', 'voice', 'Metronome read',
   'Set a metronome to 140 beats per minute and read one slide at about one word per beat. Then read it without the metronome, keeping the same steady pace rather than a robotic one.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('slow-down-for-numbers', 'steady_pace', 'voice', 'Slow down for numbers',
   'Underline every number, name and key term in your script. Rehearse so each one is said a little slower than the words around it.',
   array['intermediate', 'advanced'], 5),
  ('trim-dont-rush', 'steady_pace', 'content', 'Trim, don’t rush',
   'Rehearse with a timer set one minute shorter than your slot. If you run over, cut a sentence rather than speaking faster.',
   array['intermediate', 'advanced'], 6),

  -- Replacing filler words
  ('pause-instead-of-um', 'filler_words', 'voice', 'Pause instead of “um”',
   'Speak for one minute. Each time a filler word is coming, close your mouth and pause instead.',
   array['beginner', 'intermediate'], 1),
  ('filler-free-minute', 'filler_words', 'voice', 'Filler-free minute',
   'Speak about a random topic. Start again every time you say “um”, “like” or “you know”.',
   array['beginner', 'intermediate'], 2),
  ('slow-first-sentence', 'filler_words', 'voice', 'Slow first sentence',
   'Say the first sentence of each slide slowly and deliberately. Fillers often start when we rush.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('filler-tally', 'filler_words', 'voice', 'Filler tally',
   'Record a two-minute run of your talk and tally every filler word you hear. Do it again the next day and try to halve the count.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('know-your-transitions', 'filler_words', 'content', 'Know your transitions',
   'Write the one sentence that links each slide to the next and learn them by heart. Fillers often appear at these joins.',
   array['intermediate', 'advanced'], 5),
  ('start-without-so', 'filler_words', 'voice', 'Start without “so”',
   'Record yourself answering three practice questions about your topic. Listen for “so”, “right” and “basically” at the start of sentences and practise starting without them.',
   array['intermediate', 'advanced'], 6),

  -- Using pauses
  ('pause-after-a-question', 'pausing', 'voice', 'Pause after a question',
   'Ask a question from your talk, then count silently to three before you carry on.',
   array['beginner', 'intermediate'], 1),
  ('the-power-pause', 'pausing', 'voice', 'The power pause',
   'Pick the most important sentence in your talk. Pause for two seconds before and after you say it.',
   array['beginner', 'intermediate'], 2),
  ('breathe-at-full-stops', 'pausing', 'voice', 'Breathe at full stops',
   'Read a slide’s script aloud and take a small breath at every full stop. Keep going until it feels normal rather than slow.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('silent-slide-change', 'pausing', 'voice', 'Silent slide change',
   'Practise moving to the next slide and waiting a moment before you speak, so the audience can take in what they see.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('comfortable-silence', 'pausing', 'voice', 'Comfortable silence',
   'Record yourself pausing for three seconds in the middle of your talk. Play it back: it usually sounds shorter than it felt.',
   array['intermediate', 'advanced'], 5),
  ('pause-for-emphasis', 'pausing', 'voice', 'Pause for emphasis',
   'Choose three key words in your talk and pause just before each one. Notice how the pause makes the word stand out.',
   array['intermediate', 'advanced'], 6),

  -- Varying your voice
  ('one-sentence-three-ways', 'vocal_variety', 'voice', 'One sentence, three ways',
   'Say one sentence from your talk as if you were excited, serious and surprised. Keep the version that fits your message best.',
   array['beginner', 'intermediate'], 1),
  ('stress-the-key-word', 'vocal_variety', 'voice', 'Stress the key word',
   'Underline one word in each sentence of a slide and say it with more emphasis. Listen to how the meaning sharpens.',
   array['beginner', 'intermediate'], 2),
  ('storyteller-voice', 'vocal_variety', 'voice', 'Storyteller voice',
   'Read a short story aloud as if to a child, exaggerating the highs and lows. Then read your opening with half that much variety.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('volume-steps', 'vocal_variety', 'voice', 'Volume steps',
   'Read one paragraph quietly, then at normal volume, then as if to the back of a large room. Use the loudest level that still sounds natural.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('end-statements-low', 'vocal_variety', 'voice', 'End statements low',
   'Practise ending key statements with a falling pitch and yes/no questions with a rising one. A falling ending makes a point sound certain.',
   array['intermediate', 'advanced'], 5),
  ('find-the-flat-parts', 'vocal_variety', 'voice', 'Find the flat parts',
   'Record two minutes of your talk and note every place your voice sounded flat. Rehearse just those parts until they carry some feeling.',
   array['intermediate', 'advanced'], 6),

  -- Confident openings
  ('write-three-openings', 'confident_openings', 'content', 'Write three openings',
   'A question, a short story and a surprising fact. Say each out loud and keep the strongest one.',
   array['beginner', 'intermediate'], 1),
  ('eyes-on-the-camera', 'confident_openings', 'body', 'Eyes on the camera',
   'Deliver your opening line while looking at the camera the whole time, without reading.',
   array['beginner', 'intermediate'], 2),
  ('breathe-before-you-begin', 'confident_openings', 'voice', 'Breathe before you begin',
   'Breathe in for four counts, hold for four, breathe out for four. Repeat three times, then start speaking.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('learn-the-first-30-seconds', 'confident_openings', 'content', 'Learn the first 30 seconds',
   'Learn the first 30 seconds of your talk word for word. Knowing exactly how you start helps with early nerves.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('still-start', 'confident_openings', 'body', 'Start from stillness',
   'Get into position, look at the camera and wait two seconds before your first word. Starting from stillness looks calm and in control.',
   array['intermediate', 'advanced'], 5),
  ('no-apologies', 'confident_openings', 'content', 'No apologies',
   'Rehearse your opening without “sorry”, “I’ll try” or “this might be boring”. Start with your first real point instead.',
   array['intermediate', 'advanced'], 6),

  -- Making eye contact
  ('lens-notes-lens', 'eye_contact', 'body', 'Lens, notes, lens',
   'Look at the lens for one full sentence, glance at your notes during the pause, then return to the lens for the next sentence.',
   array['beginner', 'intermediate'], 1),
  ('talk-to-a-photo', 'eye_contact', 'body', 'Talk to a photo',
   'Put a small photo of a friend right next to your webcam, at lens height, and present one slide to them. It makes the lens feel like a person.',
   array['beginner', 'intermediate'], 2),
  ('glance-then-speak', 'eye_contact', 'body', 'Glance, then speak',
   'Look down at your notes, read a phrase silently, then look up before you say it. Never speak while looking at the page.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('lens-at-eye-level', 'eye_contact', 'body', 'Lens at eye level',
   'Raise your laptop or camera so the lens is level with your eyes, then rehearse one slide. Looking up or down at the camera reads as looking away.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('count-the-look-aways', 'eye_contact', 'body', 'Count the look-aways',
   'Record a two-minute run and count how many times your eyes leave the camera. Repeat and aim for fewer each time.',
   array['intermediate', 'advanced'], 5),
  ('hold-through-the-pause', 'eye_contact', 'body', 'Hold through the pause',
   'When you pause, keep looking at your audience instead of at your slides. It shows confidence and keeps people with you.',
   array['intermediate', 'advanced'], 6),

  -- Using gestures
  ('gesture-box', 'gestures', 'body', 'Gesture box',
   'Keep your hand movements between your waist and shoulders, in front of your body. Practise one slide with every gesture inside that box.',
   array['beginner', 'intermediate'], 1),
  ('count-with-your-hands', 'gestures', 'body', 'Count with your hands',
   'When your script lists two or three things, show the number with your fingers as you say each one.',
   array['beginner', 'intermediate'], 2),
  ('open-palms', 'gestures', 'body', 'Open palms',
   'Rehearse a slide with your palms turned up or towards the audience as you make each point. Notice how much more inviting it feels than pointing.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('find-a-resting-position', 'gestures', 'body', 'Find a resting position',
   'Choose a relaxed place for your hands, such as loosely together at waist height. Return to it between gestures instead of fidgeting.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('match-the-words', 'gestures', 'body', 'Match the words',
   'Pick three words in your talk, such as “growth”, “small” or “together”, and plan a gesture that shows each. Practise until they feel natural.',
   array['intermediate', 'advanced'], 5),
  ('sound-off-check', 'gestures', 'body', 'Sound-off check',
   'Watch a recording of one minute of your talk with the sound off. Drop any gesture that repeats without adding meaning.',
   array['intermediate', 'advanced'], 6),

  -- Standing with good posture
  ('wall-stand', 'posture', 'body', 'Wall stand',
   'Stand with your heels, shoulders and the back of your head against a wall for 30 seconds. Step away and keep that height while you read a slide aloud.',
   array['beginner', 'intermediate'], 1),
  ('grounded-feet', 'posture', 'body', 'Grounded feet',
   'Stand with your weight evenly on both feet, hip-width apart, centred in the camera frame. Deliver one slide without rocking or shifting.',
   array['beginner', 'intermediate'], 2),
  ('shoulder-roll', 'posture', 'body', 'Shoulder roll',
   'Before you practise, roll your shoulders back three times and let them drop. Halfway through, check that they haven’t crept up.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('sitting-tall', 'posture', 'body', 'Sitting tall',
   'If you present sitting down, sit near the front of the chair with both feet flat. Lean slightly towards the camera.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('move-with-purpose', 'posture', 'body', 'Move with purpose',
   'Take a small step only when you move to a new point, staying inside the camera frame, then stand still while you make it. Practise this across three slides.',
   array['intermediate', 'advanced'], 5),
  ('posture-replay', 'posture', 'body', 'Posture replay',
   'Record a full run of your talk and note where you slouched or leaned. Rehearse those sections again, standing tall.',
   array['intermediate', 'advanced'], 6),

  -- Structuring your content
  ('one-sentence-summary', 'content_structure', 'content', 'One-sentence summary',
   'Write your whole talk as one sentence. If you can’t, your message needs narrowing.',
   array['beginner', 'intermediate'], 1),
  ('rule-of-three', 'content_structure', 'content', 'Rule of three',
   'Group your main ideas into three points. Tell the audience the three at the start and remind them at the end.',
   array['beginner', 'intermediate'], 2),
  ('signpost-sentences', 'content_structure', 'content', 'Signpost sentences',
   'Add a short line at the start of each section, such as “Next, the cost”. Read the talk aloud and check every change of topic is clear.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('an-example-for-every-point', 'content_structure', 'content', 'An example for every point',
   'Check that each main point has one concrete example, number or story. Add one wherever a point is only an idea.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('cut-one-slide', 'content_structure', 'content', 'Cut one slide',
   'Find the slide that adds least to your main message and remove or merge it. Run the talk again and see whether anything was lost.',
   array['intermediate', 'advanced'], 5),
  ('close-with-an-ask', 'content_structure', 'content', 'Close with an ask',
   'End with one clear thing the audience should think or do. Rehearse the last line until you can say it without notes.',
   array['intermediate', 'advanced'], 6),

  -- Engaging your audience
  ('ask-the-room', 'audience_engagement', 'engagement', 'Ask the room',
   'Add one question to your opening that the audience can answer with a show of hands or a quick thought.',
   array['beginner', 'intermediate'], 1),
  ('say-you-more', 'audience_engagement', 'engagement', 'Say “you” more',
   'Find three sentences in your script that start with “I” and rewrite them so they speak about the audience instead.',
   array['beginner', 'intermediate'], 2),
  ('tell-a-short-story', 'audience_engagement', 'engagement', 'Tell a short story',
   'Add a 30-second story or real example to your talk. Practise it until you can tell it without reading.',
   array['beginner', 'intermediate', 'advanced'], 3),
  ('explain-it-to-a-friend', 'audience_engagement', 'engagement', 'Explain it to a friend',
   'Explain your topic to a friend in two minutes, then ask what they remember. Make the parts they forgot clearer.',
   array['beginner', 'intermediate', 'advanced'], 4),
  ('plan-a-check-in', 'audience_engagement', 'engagement', 'Plan a check-in',
   'Plan one moment in the middle of your talk to check in with the audience, such as “Does that match what you’ve seen?”',
   array['intermediate', 'advanced'], 5),
  ('save-a-surprise', 'audience_engagement', 'engagement', 'Save a surprise',
   'Find one fact or number about your topic that would surprise your audience and decide where it lands best. Practise building up to it.',
   array['intermediate', 'advanced'], 6)
on conflict (id) do nothing;

-- Module 1 completion
--   * Cooldown is fixed at 12 hours: drop the per-user setting.
--   * Sign-in lockout (FR1.7, E14): login_attempts table + atomic helper functions,
--     reachable only by the backend's service role.
--   * In-app notifications (FR2.4, E22).
--   * Dashboard fields for sessions: analysis progress and report completion time
--     (FR2.11, FR2.13).
--   * server_time() so the browser can show the cooldown from the server clock (E10).
--   * Realtime for notifications and sessions so the dashboard updates live.

-- ---------------------------------------------------------------------------
-- Fixed 12-hour cooldown
-- ---------------------------------------------------------------------------

alter table public.profiles drop column if exists cooldown_minutes;

comment on column public.profiles.cooldown_until is
  'When the current post-session cooldown ends (always 12 h after a session). Written by the backend only.';

-- ---------------------------------------------------------------------------
-- Sessions: fields the dashboard needs, written by the backend
-- ---------------------------------------------------------------------------

alter table public.sessions
  add column if not exists progress smallint not null default 0
    check (progress between 0 and 100),
  add column if not exists progress_label text,
  add column if not exists report_completed_at timestamptz;

comment on column public.sessions.progress is 'Analysis job progress, 0 to 100 (FR2.11).';
comment on column public.sessions.progress_label is 'Current analysis step shown to the user, e.g. "Analysing speech".';
comment on column public.sessions.report_completed_at is 'When the report became ready (FR2.13).';

-- ---------------------------------------------------------------------------
-- Server clock
-- ---------------------------------------------------------------------------

create or replace function public.server_time()
returns timestamptz
language sql
stable
as $$ select now() $$;

revoke execute on function public.server_time() from public, anon;
grant execute on function public.server_time() to authenticated;

-- ---------------------------------------------------------------------------
-- Sign-in lockout (backend only)
-- ---------------------------------------------------------------------------

create table public.login_attempts (
  email          text primary key,                 -- lower-cased
  failed_count   integer not null default 0 check (failed_count >= 0),
  locked_until   timestamptz,
  last_ip        text,
  last_failed_at timestamptz,
  updated_at     timestamptz not null default now()
);

comment on table public.login_attempts is
  'Consecutive failed password sign-ins per email (FR1.7). Backend (service role) only.';

-- RLS on with no policies: anon and authenticated users can never read or write it.
alter table public.login_attempts enable row level security;
revoke all on public.login_attempts from public, anon, authenticated;

-- Returns the lock end time if the email is locked right now, otherwise null.
create or replace function public.login_lock_status(p_email text)
returns timestamptz
language sql
stable
security definer
set search_path = ''
as $$
  select locked_until
  from public.login_attempts
  where email = lower(p_email) and locked_until > now();
$$;

-- Records one failed sign-in atomically. After p_max consecutive failures the
-- email is locked for p_lock_minutes and the counter starts again.
-- Returns the new state so the backend can tell whether this failure caused a lock.
create or replace function public.record_login_failure(
  p_email text,
  p_ip text,
  p_max integer default 5,
  p_lock_minutes integer default 15
)
returns table (failed_count integer, locked_until timestamptz, just_locked boolean)
language plpgsql
security definer
set search_path = ''
as $$
#variable_conflict use_column
declare
  v_count integer;
  v_locked timestamptz;
begin
  insert into public.login_attempts as la (email, failed_count, last_ip, last_failed_at)
  values (lower(p_email), 1, p_ip, now())
  on conflict (email) do update
    set failed_count = case
          -- An expired lock starts a fresh count.
          when la.locked_until is not null and la.locked_until <= now() then 1
          else la.failed_count + 1
        end,
        locked_until = case
          when la.locked_until is not null and la.locked_until <= now() then null
          else la.locked_until
        end,
        last_ip = excluded.last_ip,
        last_failed_at = now(),
        updated_at = now()
  returning la.failed_count, la.locked_until into v_count, v_locked;

  if v_count >= p_max and (v_locked is null or v_locked <= now()) then
    update public.login_attempts la
      set locked_until = now() + make_interval(mins => p_lock_minutes),
          failed_count = 0,
          updated_at = now()
      where la.email = lower(p_email)
      returning la.locked_until into v_locked;
    return query select 0, v_locked, true;
  else
    return query select v_count, v_locked, false;
  end if;
end;
$$;

-- Clears the counter after a successful sign-in.
create or replace function public.reset_login_attempts(p_email text)
returns void
language sql
security definer
set search_path = ''
as $$
  delete from public.login_attempts where email = lower(p_email);
$$;

revoke execute on function public.login_lock_status(text) from public, anon, authenticated;
revoke execute on function public.record_login_failure(text, text, integer, integer) from public, anon, authenticated;
revoke execute on function public.reset_login_attempts(text) from public, anon, authenticated;
grant execute on function public.login_lock_status(text) to service_role;
grant execute on function public.record_login_failure(text, text, integer, integer) to service_role;
grant execute on function public.reset_login_attempts(text) to service_role;

-- ---------------------------------------------------------------------------
-- Notifications (FR2.4, E22). Created by the backend, read by the owner.
-- ---------------------------------------------------------------------------

create table public.notifications (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references public.profiles (id) on delete cascade,
  kind        text not null default 'info'
                check (kind in ('info', 'report_ready', 'analysis_failed', 'security', 'cooldown')),
  title       text not null,
  body        text,
  link        text,                -- in-app path, e.g. /analysis/<session id>
  read_at     timestamptz,
  created_at  timestamptz not null default now()
);

create index notifications_user_created_idx on public.notifications (user_id, created_at desc);
create index notifications_user_unread_idx on public.notifications (user_id) where read_at is null;

alter table public.notifications enable row level security;

create policy "notifications_select_own" on public.notifications
  for select to authenticated using ((select auth.uid()) = user_id);

create policy "notifications_update_own" on public.notifications
  for update to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

-- Users may only mark their notifications as read.
revoke insert, update, delete on public.notifications from authenticated, anon;
grant update (read_at) on public.notifications to authenticated;

-- ---------------------------------------------------------------------------
-- Realtime: RLS still applies, so users only receive their own rows.
-- ---------------------------------------------------------------------------

do $$
begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime') then
    alter publication supabase_realtime add table public.notifications;
    alter publication supabase_realtime add table public.sessions;
  end if;
end;
$$;
